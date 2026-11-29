"""Read-only probe of the heat pump through the RS485 gateway (spec 001).

Run with `python -m app.modbus.probe HOST`. The probe only ever issues Modbus read
function codes, one request at a time, and never writes to the pump.
"""

from __future__ import annotations

import argparse
import asyncio
import dataclasses
import json
import os
import signal
import sys
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from enum import StrEnum
from pathlib import Path
from typing import Protocol, TextIO

from app.modbus.boards import DEFAULT_BOARD, PROFILES
from app.modbus.model import BoardProfile
from app.modbus.readonly_link import (
    BlockResult,
    BlockSpec,
    FailReason,
    Framing,
    Outcome,
    ReadClient,
    ReadOnlyLink,
    open_client,
)
from app.modbus.rtu_repair import UnitIdRestorer
from app.version import __version__

MAX_CONSECUTIVE_FAILURES = 2


class RunEnd(StrEnum):
    COMPLETE = "complete"
    ABORTED_FAILURES = "aborted_consecutive_failures"
    ABORTED_CONNECTION = "aborted_connection_lost"
    INTERRUPTED = "interrupted"


@dataclass(frozen=True, slots=True)
class ProbeRun:
    results: tuple[BlockResult, ...]  # one per block in the run, in plan order
    extended: bool
    end: RunEnd
    started_utc: datetime
    board: str  # the profile key


def standard_plan(profile: BoardProfile) -> tuple[BlockSpec, ...]:
    return tuple(BlockSpec(b.table, b.start, b.count) for b in profile.probe_blocks)


def extended_plan(profile: BoardProfile) -> tuple[BlockSpec, ...]:
    return tuple(BlockSpec(b.table, b.start, b.count, extended=True) for b in profile.probe_extended_blocks)


class BlockReader(Protocol):
    async def read_block(self, spec: BlockSpec) -> BlockResult: ...


def _not_attempted(specs: tuple[BlockSpec, ...]) -> list[BlockResult]:
    return [BlockResult(spec, Outcome.NOT_ATTEMPTED) for spec in specs]


async def run_probe(
    link: BlockReader,
    *,
    profile: BoardProfile,
    extended: bool,
    keep_going: bool = False,
    should_stop: Callable[[], bool] = lambda: False,
    now: Callable[[], datetime] = lambda: datetime.now(UTC),
) -> ProbeRun:
    started = now()
    plan = standard_plan(profile) + (extended_plan(profile) if extended else ())
    first_extended = len(standard_plan(profile))
    results: list[BlockResult] = []
    failures = 0
    end = RunEnd.COMPLETE

    for index, spec in enumerate(plan):
        if should_stop():
            end = RunEnd.INTERRUPTED
            break
        if extended and index == first_extended:
            failures = 0
        result = await link.read_block(spec)
        results.append(result)
        if result.reason is FailReason.CONNECTION_LOST:
            end = RunEnd.ABORTED_CONNECTION
            break
        failures = failures + 1 if result.outcome is Outcome.FAILED else 0
        if failures >= MAX_CONSECUTIVE_FAILURES and not keep_going:
            end = RunEnd.ABORTED_FAILURES
            break

    results.extend(_not_attempted(plan[len(results) :]))
    return ProbeRun(tuple(results), extended, end, started, profile.key)


# ---------------------------------------------------------------------------
# Command line
# ---------------------------------------------------------------------------

DEFAULT_PORT = 4196
EXIT_OK, EXIT_INCOMPLETE, EXIT_NOT_STARTED, EXIT_INTERRUPTED = 0, 1, 2, 130

_EPILOG = """\
Boards (--board):
{boards}

Preconditions (confirm before the probe sends anything):
  - the stock WiFi module is unplugged
  - the controller container is stopped
  - no other client is connected to the gateway

The probe only reads. It never writes to the pump.

Exit status:
  0    every standard block was read ok
  1    a standard block was refused, failed or not attempted, or the transcript could not be written
  2    the run could not start: invalid arguments, declined confirmation, existing output path, failed connection
  130  interrupted (Ctrl-C or SIGTERM)
"""

InstallInterrupt = Callable[[Callable[[], None]], None]
OpenClient = Callable[..., Awaitable[ReadClient]]


def install_signal_handlers(on_interrupt: Callable[[], None]) -> None:
    def handler(signum: int, frame: object) -> None:
        on_interrupt()

    signal.signal(signal.SIGINT, handler)
    signal.signal(signal.SIGTERM, handler)


def _parser() -> argparse.ArgumentParser:
    boards = "\n".join(
        f"  {key:<8} {p.name}" + (" (default)" if key == DEFAULT_BOARD else "") for key, p in PROFILES.items()
    )
    parser = argparse.ArgumentParser(
        prog="python -m app.modbus.probe",
        description="Read-only probe of a Fairland heat pump through an RS485 Modbus TCP gateway.",
        epilog=_EPILOG.format(boards=boards),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("host", help="gateway host name or address")
    parser.add_argument("--port", type=int, default=DEFAULT_PORT, help="gateway TCP port (default %(default)s)")
    parser.add_argument("--board", default=DEFAULT_BOARD, help="board family to probe (default %(default)s)")
    parser.add_argument("--unit-id", type=int, default=None, help="Modbus unit id (default: the board's default, 1)")
    parser.add_argument(
        "--framing",
        choices=[f.value for f in Framing],
        default=Framing.TCP.value,
        help="tcp: Modbus TCP, for a gateway that converts to RTU; "
        "rtu: RTU frames over TCP, for a transparent gateway (default %(default)s)",
    )
    parser.add_argument(
        "--restore-unit-id",
        action="store_true",
        help="with --framing rtu: accept a reply whose lost first byte (the unit id) is restored, "
        "only if the restored frame matches the request and its CRC; such blocks are marked repaired",
    )
    parser.add_argument("--timeout", type=float, default=3.0, help="reply timeout in seconds (default %(default)s)")
    parser.add_argument("--extended", action="store_true", help="also read the unverified extended blocks")
    parser.add_argument(
        "--keep-going",
        action="store_true",
        help="do not stop after consecutive failed blocks (a lost connection still ends the run)",
    )
    parser.add_argument("--yes", action="store_true", help="skip the confirmation prompt")
    parser.add_argument("--output", metavar="PATH", help="write a JSON transcript to PATH")
    parser.add_argument("--overwrite", action="store_true", help="allow --output to replace an existing file")
    return parser


def _invalid(args: argparse.Namespace, profile: BoardProfile) -> str | None:
    if not 1 <= args.port <= 65535:
        return "--port must be between 1 and 65535"
    low, high = profile.unit_id_range
    if not low <= args.unit_id <= high:
        return f"--unit-id must be between {low} and {high} for board {profile.key}"
    if not 0.5 <= args.timeout <= 30:
        return "--timeout must be between 0.5 and 30 seconds"
    if args.restore_unit_id and args.framing != Framing.RTU.value:
        return "--restore-unit-id needs --framing rtu"
    if args.extended and not profile.probe_extended_blocks:
        return f"board {profile.key} has no extended blocks"
    return None


def _output_path_error(path: str, overwrite: bool) -> str | None:
    target = Path(path)
    if target.is_dir():
        return f"--output: {path} is a directory"
    if target.exists() and not overwrite:
        return f"--output: {path} already exists (use --overwrite to replace it)"
    parent = target.parent if str(target.parent) else Path(".")
    if not parent.is_dir():
        return f"--output: directory {parent} does not exist"
    if not os.access(parent, os.W_OK):
        return f"--output: directory {parent} is not writable"
    return None


async def _run(
    args: argparse.Namespace,
    profile: BoardProfile,
    open: OpenClient,  # noqa: A002
    should_stop: Callable[[], bool],
    on_connected: Callable[[], None],
) -> ProbeRun:
    restorer = UnitIdRestorer() if args.restore_unit_id else None
    if restorer is None:
        client = await open(args.host, args.port, args.timeout, Framing(args.framing))
    else:
        client = await open(args.host, args.port, args.timeout, Framing(args.framing), trace_packet=restorer)
    try:
        on_connected()
        plan = standard_plan(profile) + (extended_plan(profile) if args.extended else ())
        link = ReadOnlyLink(
            client,
            unit_id=args.unit_id,
            allowed=frozenset(plan),
            min_gap_s=profile.read_rules.min_gap_s,
            should_stop=should_stop,
            repaired_count=(lambda: restorer.restored) if restorer is not None else (lambda: 0),
            order_matched=Framing(args.framing) is Framing.RTU,
        )
        return await run_probe(
            link, profile=profile, extended=args.extended, keep_going=args.keep_going, should_stop=should_stop
        )
    finally:
        client.close()


def _write_transcript(
    args: argparse.Namespace,
    final_run: Callable[[], ProbeRun],
    interrupted: Callable[[], bool],
    stderr: TextIO,
) -> bool:
    """Write the transcript so its run end agrees with the exit status; True on success.

    An interrupt that arrives while the transcript is being produced is picked up by
    writing it again, so the saved file never says less than the exit status does.
    """
    from app.modbus.probe_report import build_transcript

    mode = "w" if args.overwrite else "x"
    try:
        while True:
            seen = interrupted()
            transcript = build_transcript(
                final_run(), port=args.port, unit_id=args.unit_id, timeout_s=args.timeout, probe_version=__version__
            )
            with Path(args.output).open(mode) as handle:
                handle.write(json.dumps(transcript, indent=2) + "\n")
            if interrupted() == seen:
                return True
            mode = "w"
    except OSError as exc:
        print(f"error: could not write the transcript: {exc}", file=stderr)
        return False


def main(
    argv: Sequence[str] | None = None,
    *,
    stdin: TextIO = sys.stdin,
    stdout: TextIO = sys.stdout,
    stderr: TextIO = sys.stderr,
    open: OpenClient = open_client,  # noqa: A002
    install_interrupt: InstallInterrupt = install_signal_handlers,
) -> int:
    from app.modbus.probe_report import render_report

    args = _parser().parse_args(argv)

    def fail(message: str) -> int:
        print(f"error: {message}", file=stderr)
        return EXIT_NOT_STARTED

    profile = PROFILES.get(args.board)
    if profile is None:
        return fail(f"unknown board '{args.board}'; known boards: {', '.join(PROFILES)}")
    if args.unit_id is None:
        args.unit_id = profile.default_unit_id
    if (message := _invalid(args, profile)) is not None:
        return fail(message)
    if args.output and (message := _output_path_error(args.output, args.overwrite)):
        return fail(message)
    if not args.yes and not stdin.isatty():
        return fail("standard input is not interactive; pass --yes to confirm the preconditions")

    state = {"interrupted": False, "phase": "waiting"}

    def on_interrupt() -> None:
        state["interrupted"] = True
        if state["phase"] == "waiting":
            raise KeyboardInterrupt

    def on_connected() -> None:
        state["phase"] = "running"

    install_interrupt(on_interrupt)

    try:
        if not args.yes:
            print(_PRECONDITIONS, file=stdout)
            print('Type "yes" to continue: ', end="", file=stdout, flush=True)
            if stdin.readline().rstrip("\r\n") != "yes":
                return fail("confirmation declined; nothing was sent")
        run = asyncio.run(_run(args, profile, open, lambda: state["interrupted"], on_connected))
    except KeyboardInterrupt:
        return EXIT_INTERRUPTED
    except OSError:
        return fail(f"could not connect to {args.host}:{args.port}")

    def final_run() -> ProbeRun:
        return dataclasses.replace(run, end=RunEnd.INTERRUPTED) if state["interrupted"] else run

    print(render_report(final_run(), profile), file=stdout)

    transcript_failed = False
    if args.output:
        transcript_failed = not _write_transcript(args, final_run, lambda: state["interrupted"], stderr)

    if state["interrupted"]:
        return EXIT_INTERRUPTED
    standard_ok = all(r.outcome is Outcome.OK and not r.unconfirmed for r in run.results if not r.spec.extended)
    return EXIT_OK if standard_ok and not transcript_failed else EXIT_INCOMPLETE


_PRECONDITIONS = """\
Before the probe sends anything, confirm that:
  - the stock WiFi module is unplugged
  - the controller container is stopped
  - no other client is connected to the gateway"""


if __name__ == "__main__":
    raise SystemExit(main())
