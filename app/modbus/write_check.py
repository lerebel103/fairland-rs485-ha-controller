"""Write check of the heat pump's candidate registers (change `write-check`).

Run with `python -m app.modbus.write_check HOST`. For each candidate register the program reads
the original value, writes every test value, reads it back straight away and again after a
settle time, then writes the original value back and confirms it. It writes only the fixed
`CANDIDATES`, one value at a time with function 05 or 06, through `WriteCheckLink`.

This is the one scoped exception to the rule that nothing writes to a pump whose profile is
unverified (AGENTS.md rule 2). The controller's write gate (`BoardProfile.may_write`,
`codec.encode`) is not used and not changed.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from enum import StrEnum
from pathlib import Path
from typing import Any, TextIO, cast

from app.modbus.boards import DEFAULT_BOARD, PROFILES
from app.modbus.codec import decode, to_raw
from app.modbus.model import BoardProfile, Register, Table
from app.modbus.probe import DEFAULT_PORT, InstallInterrupt, install_signal_handlers
from app.modbus.probe import _output_path_error as output_path_error
from app.modbus.readonly_link import BlockResult, BlockSpec, FailReason, Framing, Outcome, open_client
from app.modbus.write_check_link import WriteAbortedError, WriteCheckLink, WriteClient, WriteOutcome
from app.version import __version__

# The only registers this program may write. Pinned by tests/unit/test_write_check.py.
CANDIDATES: tuple[str, ...] = (
    "power",
    "operating_mode",
    "power_mode",
    "target_temp_auto",
    "target_temp_heating",
    "target_temp_cooling",
)
POWER = "power"
WRITABLE_TABLES = (Table.COIL, Table.HOLDING)
MAX_CONSECUTIVE_FAILURES = 2
DEFAULT_SETTLE_S = 5.0
PER_VALUE_OVERHEAD_S = 0.4  # three requests at the board gap plus reply time, for the estimate only


class RunEnd(StrEnum):
    COMPLETE = "complete"
    ABORTED_FAILURES = "aborted_consecutive_failures"
    ABORTED_CONNECTION = "aborted_connection_lost"
    ABORTED_RESTORE = "aborted_restore_not_confirmed"
    ABORTED_ERROR = "aborted_unexpected_error"
    INTERRUPTED = "interrupted"


class ValueResult(StrEnum):
    CONFIRMED = "confirmed"
    MISMATCH = "mismatch"
    REFUSED = "refused"
    FAILED = "failed"


@dataclass(frozen=True, slots=True)
class SideEffect:
    name: str  # register key, or "<table> <address>" for an unmapped address
    address: int
    before: int
    after: int


@dataclass(frozen=True, slots=True)
class ValueCheck:
    raw: int
    result: ValueResult
    read_now: int | None = None
    read_settled: int | None = None
    side_effects: tuple[SideEffect, ...] = ()
    exception_code: int | None = None
    reason: str | None = None


@dataclass(frozen=True, slots=True)
class RestoreCheck:
    confirmed: bool
    read_back: int | None
    left_changed: tuple[SideEffect, ...] = ()
    reason: str | None = None


@dataclass(frozen=True, slots=True)
class CandidateCheck:
    key: str
    table: Table
    address: int
    original_raw: int | None
    values: tuple[ValueCheck, ...] = ()
    restore: RestoreCheck | None = None  # None: nothing was changed, so nothing to restore
    skipped_reason: str | None = None

    @property
    def summary(self) -> str:
        if self.skipped_reason is not None and not self.values:
            return "skipped"
        confirmed = sum(v.result is ValueResult.CONFIRMED for v in self.values)
        if self.values and confirmed == len(self.values) and self.skipped_reason is None:
            return "all confirmed"
        return "partly confirmed" if confirmed else "not confirmed"


@dataclass(frozen=True, slots=True)
class ManualAction:
    name: str
    table: Table
    address: int
    original_raw: int
    last_read: int | None


@dataclass(frozen=True, slots=True)
class WriteCheckRun:
    board: str
    started_utc: datetime
    settle_s: float
    candidates: tuple[CandidateCheck, ...]
    requests: tuple[dict[str, Any], ...]
    end: RunEnd
    manual_actions: tuple[ManualAction, ...]
    reconnected: bool = False
    errors: tuple[str, ...] = ()  # unexpected exceptions, already handled


# ---------------------------------------------------------------------------
# Candidates and test values
# ---------------------------------------------------------------------------


def full_range(register: Register) -> tuple[int, ...]:
    """Every raw value the map allows for this register, ascending."""
    if register.table is Table.COIL:
        return (0, 1)
    assert register.raw_min is not None and register.raw_max is not None
    return tuple(range(register.raw_min, register.raw_max + 1, register.raw_step))


def values_to_test(register: Register, original_raw: int) -> tuple[int, ...]:
    """W3.2: the opposite for a coil; every other value in range, ascending, for a register."""
    if register.table is Table.COIL:
        return (0 if original_raw else 1,)
    return tuple(raw for raw in full_range(register) if raw != original_raw)


def candidate_error(profile: BoardProfile, key: str) -> str | None:
    """Why `key` cannot be write-checked on `profile`, or None (W1.2, W1.3)."""
    if key not in CANDIDATES:
        return f"{key} is not a write-check candidate (candidates: {', '.join(CANDIDATES)})"
    if not profile.has(key):
        return f"{key}: board {profile.key} does not define it"
    register = profile.register(key)
    if not register.device_writable or register.table not in WRITABLE_TABLES:
        return f"{key}: board {profile.key} does not mark it device-writable"
    if register.table is Table.HOLDING and (register.raw_min is None or register.raw_max is None):
        return f"{key}: board {profile.key} gives it no raw range"
    if profile.poll_block_for(register) is None:
        return f"{key}: no poll-plan block covers it, so it cannot be read back"
    for raw in full_range(register):
        try:
            if to_raw(register, decode(register, raw)) != raw:
                return f"{key}: raw {raw} does not round-trip through the codec"
        except ValueError as exc:
            return f"{key}: raw {raw} is not a valid value ({exc})"
    return None


def planned_writes(profile: BoardProfile, keys: Sequence[str]) -> int:
    """Test writes for a run, assuming each original is in range (the prompt's estimate)."""
    return sum(len(full_range(profile.register(k))) - 1 for k in keys)


def estimate_s(profile: BoardProfile, keys: Sequence[str], settle_s: float) -> float:
    return planned_writes(profile, keys) * (settle_s + PER_VALUE_OVERHEAD_S) + len(keys) * 2 * PER_VALUE_OVERHEAD_S


def write_targets(profile: BoardProfile, keys: Sequence[str]) -> dict[tuple[Table, int], frozenset[int]]:
    """Each candidate's address and the only raw values the link may send to it."""
    return {
        (profile.register(k).table, profile.register(k).address): frozenset(full_range(profile.register(k)))
        for k in keys
    }


def block_spec(profile: BoardProfile, register: Register) -> BlockSpec:
    block = profile.poll_block_for(register)
    assert block is not None  # checked by candidate_error
    return BlockSpec(block.table, block.start, block.count)


# ---------------------------------------------------------------------------
# The run
# ---------------------------------------------------------------------------

Reopen = Callable[[], Awaitable[WriteCheckLink]]


@dataclass
class _Pending:
    """A register whose original has been read and which may have been changed."""

    register: Register
    spec: BlockSpec
    offset: int
    original: int
    baseline: tuple[int, ...]
    base: CandidateCheck
    values: list[ValueCheck] = field(default_factory=list)
    changed: bool = False


@dataclass
class _Runner:
    link: WriteCheckLink
    profile: BoardProfile
    settle_s: float
    should_stop: Callable[[], bool]
    reopen: Reopen | None
    sleep: Callable[[float], Awaitable[None]]
    links: list[WriteCheckLink] = field(default_factory=list)
    end: RunEnd | None = None
    failures: int = 0
    reconnected: bool = False
    manual: list[ManualAction] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)

    def _count(self, outcome: Outcome, reason: FailReason | None) -> None:
        if reason is FailReason.CONNECTION_LOST:
            self.end = self.end or RunEnd.ABORTED_CONNECTION
            return
        self.failures = self.failures + 1 if outcome is Outcome.FAILED else 0
        if self.failures >= MAX_CONSECUTIVE_FAILURES:
            self.end = self.end or RunEnd.ABORTED_FAILURES

    async def _read(self, spec: BlockSpec) -> BlockResult:
        result = await self.link.read_block(spec)
        self._count(result.outcome, result.reason)
        return result

    async def _write(self, table: Table, address: int, raw: int, *, restore: bool = False) -> WriteOutcome:
        # A test write rechecks the stop flag after the bus gap; a restore write always goes out (W4.2).
        outcome = await self.link.write(table, address, raw, abort_if=None if restore else self._stopping)
        self._count(outcome.outcome, outcome.reason)
        return outcome

    def _stopping(self) -> bool:
        if self.end is None and self.should_stop():
            self.end = RunEnd.INTERRUPTED
        return self.end is not None

    def _name(self, table: Table, address: int) -> str:
        register = self.profile.at(table, address)
        return register.key if register is not None else f"{table.value} {address}"

    def _changes(
        self, spec: BlockSpec, before: tuple[int, ...], after: tuple[int, ...], skip: int
    ) -> tuple[SideEffect, ...]:
        return tuple(
            SideEffect(self._name(spec.table, spec.start + i), spec.start + i, b, a)
            for i, (b, a) in enumerate(zip(before, after, strict=True))
            if i != skip and b != a
        )

    async def candidate(self, key: str) -> CandidateCheck:
        """Read, sweep and restore one register (W3, W4.1)."""
        started = await self.begin(key)
        if isinstance(started, CandidateCheck):
            return started
        await self.sweep(started)
        return await self.finish(started)

    def _error(self, exc: Exception) -> str:
        """An exception the link did not classify: stop testing, keep restoring (review finding)."""
        self.end = self.end or RunEnd.ABORTED_ERROR
        text = _error_text(exc)
        self.errors.append(text)
        return text

    async def begin(self, key: str) -> _Pending | CandidateCheck:
        """Read the original value; a CandidateCheck back means the register is skipped. Nothing is written."""
        register = self.profile.register(key)
        try:
            return await self._begin(register)
        except Exception as exc:  # noqa: BLE001 - nothing was written yet; record and stop testing
            text = self._error(exc)
            return CandidateCheck(
                key, register.table, register.address, None, skipped_reason=f"unexpected error ({text})"
            )

    async def _begin(self, register: Register) -> _Pending | CandidateCheck:
        key = register.key
        spec = block_spec(self.profile, register)
        offset = register.address - spec.start
        base = CandidateCheck(key, register.table, register.address, None)
        if self._stopping():
            return _replace(base, skipped_reason=f"not attempted: run {self.end.value if self.end else ''}")
        first = await self._read(spec)
        if first.outcome is not Outcome.OK or first.unconfirmed or first.values is None:
            why = "unconfirmed" if first.unconfirmed else (first.reason.value if first.reason else first.outcome.value)
            return _replace(base, skipped_reason=f"first read failed ({why}); nothing written")
        original = first.values[offset]
        base = _replace(base, original_raw=original)
        if original not in full_range(register):
            return _replace(base, skipped_reason=f"original raw {original} is outside the map's range; nothing written")
        return _Pending(register, spec, offset, original, first.values, base)

    async def sweep(self, pending: _Pending) -> None:
        try:
            await self._sweep(pending)
        except Exception as exc:  # noqa: BLE001 - a write may have been sent: restore follows in finish()
            pending.changed = True
            text = self._error(exc)
            pending.base = _replace(pending.base, skipped_reason=f"stopped early: unexpected error ({text})")

    async def _sweep(self, pending: _Pending) -> None:
        register = pending.register
        for raw in values_to_test(register, pending.original):
            if self._stopping():
                pending.base = _replace(
                    pending.base, skipped_reason=f"stopped early: run {self.end.value if self.end else ''}"
                )
                break
            try:
                w = await self._write(register.table, register.address, raw)
            except WriteAbortedError:
                pending.base = _replace(
                    pending.base, skipped_reason=f"stopped early: run {self.end.value if self.end else ''}"
                )
                break
            if w.outcome is Outcome.REFUSED:
                pending.values.append(ValueCheck(raw, ValueResult.REFUSED, exception_code=w.exception_code))
                continue
            pending.changed = True  # acknowledged, or failed with an unknown outcome: it may have been applied
            if w.outcome is Outcome.FAILED:
                pending.values.append(
                    ValueCheck(raw, ValueResult.FAILED, exception_code=w.exception_code, reason=_why(w))
                )
                continue
            pending.values.append(
                await self._verify(pending.spec, pending.offset, raw, pending.baseline, stale_ack=w.unconfirmed)
            )

    async def finish(self, pending: _Pending) -> CandidateCheck:
        restore = None
        if pending.changed:
            try:
                restore = await self._restore(
                    pending.register, pending.spec, pending.offset, pending.original, pending.baseline
                )
            except Exception as exc:  # noqa: BLE001 - never leave a changed register unreported
                text = self._error(exc)
                restore = self._manual(pending.register, pending.original, None, f"unexpected error ({text})")
        return _replace(pending.base, values=tuple(pending.values), restore=restore)

    async def _verify(
        self, spec: BlockSpec, offset: int, raw: int, baseline: tuple[int, ...], *, stale_ack: bool
    ) -> ValueCheck:
        now = await self._read(spec)
        if now.outcome is not Outcome.OK or now.values is None:
            return ValueCheck(raw, ValueResult.FAILED, reason=f"read-back failed ({_why(now)})")
        await self.sleep(self.settle_s)
        settled = await self._read(spec)
        if settled.outcome is not Outcome.OK or settled.values is None:
            return ValueCheck(
                raw, ValueResult.FAILED, read_now=now.values[offset], reason=f"settled read failed ({_why(settled)})"
            )
        effects = self._changes(spec, baseline, now.values, offset) + self._changes(
            spec, now.values, settled.values, offset
        )
        read_now, read_settled = now.values[offset], settled.values[offset]
        if stale_ack or now.unconfirmed or settled.unconfirmed:
            return ValueCheck(
                raw, ValueResult.FAILED, read_now, read_settled, effects, reason="unconfirmed after an earlier timeout"
            )
        result = ValueResult.CONFIRMED if read_now == raw and read_settled == raw else ValueResult.MISMATCH
        return ValueCheck(raw, result, read_now, read_settled, effects)

    async def _restore(
        self, register: Register, spec: BlockSpec, offset: int, original: int, baseline: tuple[int, ...]
    ) -> RestoreCheck:
        """W4: write the original once and confirm it. Never retried; a failure becomes a manual action."""
        if not self.link.connected and not await self._reconnect():
            return self._manual(register, original, None, self._reconnect_failure)
        w = await self.link.write(register.table, register.address, original)
        back = await self.link.read_block(spec)
        if (
            self.link.connection_lost
            and FailReason.CONNECTION_LOST in (w.reason, back.reason)
            and w.outcome is not Outcome.REFUSED
        ):
            # The connection dropped during the restore. Reconnect once and only re-read: the restore is
            # written at most once (W4.1, W4.4), so a value other than the original is a manual action.
            if not await self._reconnect():
                return self._manual(register, original, None, self._reconnect_failure)
            await self.sleep(self.settle_s)  # the write may still be applied late; give it the settle time
            back = await self.link.read_block(spec)
            return self._after_reconnect_read(register, spec, offset, original, baseline, w, back)
        last = back.values[offset] if back.outcome is Outcome.OK and back.values is not None else None
        if w.outcome is Outcome.OK and not w.unconfirmed and last is not None and last != original:
            # The pump may apply a value late: read once more after the settle time. Never a second write.
            await self.sleep(self.settle_s)
            back = await self.link.read_block(spec)
            last = back.values[offset] if back.outcome is Outcome.OK and back.values is not None else None
        if w.outcome is not Outcome.OK or last is None or back.unconfirmed or w.unconfirmed or last != original:
            why = (
                _why(w) if w.outcome is not Outcome.OK else ("unconfirmed" if back.unconfirmed else "read-back differs")
            )
            if last is None and w.outcome is Outcome.OK:
                why = f"read-back failed ({_why(back)})"
            trusted = back.outcome is Outcome.OK and back.values is not None and not back.unconfirmed
            left = self._changes(spec, baseline, back.values, offset) if trusted and back.values else ()
            return self._manual(register, original, last, why, left)
        assert back.values is not None
        left = self._changes(spec, baseline, back.values, offset)
        self._record_left(spec, left)
        return RestoreCheck(True, last, left)

    def _after_reconnect_read(
        self,
        register: Register,
        spec: BlockSpec,
        offset: int,
        original: int,
        baseline: tuple[int, ...],
        w: WriteOutcome,
        back: BlockResult,
    ) -> RestoreCheck:
        """Judge a restore from the one re-read after a reconnect. The first write's outcome stays in the report."""
        first = f"restore write {_why(w)}" if w.outcome is not Outcome.OK else "restore write acknowledged"
        trusted = back.outcome is Outcome.OK and back.values is not None and not back.unconfirmed
        last = back.values[offset] if trusted and back.values is not None else None
        if last != original:
            why = f"connection lost during the restore ({first}); re-read after reconnecting " + (
                f"shows {last}" if last is not None else f"failed ({_why(back)})"
            )
            left = self._changes(spec, baseline, back.values, offset) if trusted and back.values else ()
            return self._manual(register, original, last, why, left)
        assert back.values is not None
        left = self._changes(spec, baseline, back.values, offset)
        self._record_left(spec, left)
        return RestoreCheck(True, last, left, reason=f"confirmed by a re-read after reconnecting ({first})")

    _reconnect_failure = "connection lost"

    async def _reconnect(self) -> bool:
        """W4.4: the one reconnect of the run. False (with the reason in `_reconnect_failure`) if it cannot be used."""
        if self.reopen is None or self.reconnected:
            self._reconnect_failure = "connection lost"
            return False
        self.reconnected = True
        self.link.close()  # one connection at a time
        try:
            self.link = await self.reopen()
        except OSError:
            self._reconnect_failure = "connection lost; reconnecting failed"
            return False
        self.links.append(self.link)
        await self.sleep(self.profile.read_rules.min_gap_s)  # the new link does not know the old one's timing
        return True

    def _record_left(self, spec: BlockSpec, left: tuple[SideEffect, ...]) -> None:
        for effect in left:
            self.manual.append(ManualAction(effect.name, spec.table, effect.address, effect.before, effect.after))
        if left:
            self.end = self.end or RunEnd.ABORTED_RESTORE

    def _manual(
        self,
        register: Register,
        original: int,
        last: int | None,
        reason: str,
        left: tuple[SideEffect, ...] = (),
    ) -> RestoreCheck:
        self.manual.append(ManualAction(register.key, register.table, register.address, original, last))
        self.end = self.end or RunEnd.ABORTED_RESTORE
        for effect in left:
            self.manual.append(ManualAction(effect.name, register.table, effect.address, effect.before, effect.after))
        return RestoreCheck(False, last, left, reason=reason)


def _why(result: BlockResult | WriteOutcome) -> str:
    if result.outcome is Outcome.REFUSED:
        return f"refused, exception {result.exception_code}"
    if result.reason is None:
        return result.outcome.value
    if result.exception_code is not None:
        return f"{result.reason.value} {result.exception_code}"
    return result.reason.value


def _replace(check: CandidateCheck, **changes: Any) -> CandidateCheck:
    return replace(check, **changes)


def _error_text(exc: BaseException) -> str:
    text = f"{type(exc).__name__}: {exc}"
    return "".join(c if c.isprintable() else "?" for c in text)[:120]


async def run_write_check(
    link: WriteCheckLink,
    *,
    profile: BoardProfile,
    keys: Sequence[str],
    settle_s: float,
    should_stop: Callable[[], bool] = lambda: False,
    reopen: Reopen | None = None,
    now: Callable[[], datetime] = lambda: datetime.now(UTC),
    sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
) -> WriteCheckRun:
    """Test each key in turn and restore it before the next (W3, W4, W5)."""
    for key in keys:
        if (message := candidate_error(profile, key)) is not None:
            raise ValueError(message)
    started = now()
    runner = _Runner(link, profile, settle_s, should_stop, reopen, sleep, links=[link])
    results: dict[str, CandidateCheck] = {}
    others = [k for k in keys if k != POWER]
    if POWER in keys and others:
        # Writes only take with the pump running (maintainer, 2026-12-03). If it is off, switching it
        # on is power's test write; the others are tested while it runs; restoring it switches it off
        # again, after the others are restored (W3.7). If it is already on, power is tested last.
        power = await runner.begin(POWER)
        if isinstance(power, _Pending) and power.original == 0:
            await runner.sweep(power)
            switched_on = bool(power.values) and power.values[0].result is ValueResult.CONFIRMED
            for key in others:
                if switched_on:
                    results[key] = await runner.candidate(key)
                else:
                    register = profile.register(key)
                    results[key] = CandidateCheck(
                        key, register.table, register.address, None,
                        skipped_reason="not attempted: the pump could not be confirmed switched on",
                    )  # fmt: skip
            results[POWER] = await runner.finish(power)
        else:
            if isinstance(power, CandidateCheck) and power.skipped_reason:
                results[POWER] = power
            for key in others:
                results[key] = await runner.candidate(key)
            if POWER not in results:
                results[POWER] = await runner.candidate(POWER)
    else:
        for key in keys:
            results[key] = await runner.candidate(key)
    requests = tuple(r for lk in runner.links for r in lk.requests)
    return WriteCheckRun(
        profile.key,
        started,
        settle_s,
        tuple(results[k] for k in keys),
        requests,
        runner.end or RunEnd.COMPLETE,
        tuple(runner.manual),
        runner.reconnected,
        tuple(runner.errors),
    )


# ---------------------------------------------------------------------------
# Exit status
# ---------------------------------------------------------------------------

EXIT_OK, EXIT_INCOMPLETE, EXIT_NOT_STARTED, EXIT_NOT_RESTORED, EXIT_INTERRUPTED = 0, 1, 2, 3, 130


def exit_status(run: WriteCheckRun) -> int:
    """W8: 3 beats 130 beats 1."""
    if run.manual_actions or any(c.restore is not None and not c.restore.confirmed for c in run.candidates):
        return EXIT_NOT_RESTORED
    if run.end is RunEnd.INTERRUPTED:
        return EXIT_INTERRUPTED
    if run.end is RunEnd.COMPLETE and all(c.summary == "all confirmed" for c in run.candidates):
        return EXIT_OK
    return EXIT_INCOMPLETE


# ---------------------------------------------------------------------------
# Command line
# ---------------------------------------------------------------------------

OpenClient = Callable[..., Awaitable[Any]]

_EPILOG = """\
Candidates (--keys, default all): {candidates}

Each candidate is set to every value in its range in turn, read back straight away and
after --settle seconds, then set back to its original value and confirmed. Nothing
else is written. The prompt cannot be skipped.

Exit status:
  0    every value confirmed and every register restored
  1    every register restored, but some value was not confirmed or a candidate was skipped
  2    nothing was sent: invalid arguments, declined confirmation, existing output path, failed connection
  3    a register could not be confirmed as restored: see the manual actions in the report
  130  interrupted (Ctrl-C or SIGTERM) and every register restored
"""

_PRECONDITIONS = """\
This program WRITES to the heat pump. Before it sends anything, confirm that:
  - the stock WiFi module is unplugged
  - the controller container is stopped
  - no other client is connected to the gateway
  - there is no water flow, so the compressor cannot start"""


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m app.modbus.write_check",
        description="Write check of a Fairland heat pump's candidate registers through an RS485 gateway.",
        epilog=_EPILOG.format(candidates=", ".join(CANDIDATES)),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("host", help="gateway host name or address")
    parser.add_argument("--port", type=int, default=DEFAULT_PORT, help="gateway TCP port (default %(default)s)")
    parser.add_argument("--board", default=DEFAULT_BOARD, help="board family (default %(default)s)")
    parser.add_argument("--unit-id", type=int, default=None, help="Modbus unit id (default: the board's default, 1)")
    parser.add_argument(
        "--framing",
        choices=[f.value for f in Framing],
        default=Framing.TCP.value,
        help="tcp: Modbus TCP; rtu: RTU frames over TCP (default %(default)s)",
    )
    parser.add_argument("--timeout", type=float, default=3.0, help="reply timeout in seconds (default %(default)s)")
    parser.add_argument("--keys", default=",".join(CANDIDATES), help="comma-separated candidates to test")
    parser.add_argument(
        "--settle",
        type=float,
        default=DEFAULT_SETTLE_S,
        help="seconds between the two read-backs (default %(default)s)",
    )
    parser.add_argument("--output", metavar="PATH", help="write a JSON transcript to PATH")
    parser.add_argument("--overwrite", action="store_true", help="allow --output to replace an existing file")
    return parser


def _invalid(args: argparse.Namespace, profile: BoardProfile, keys: list[str]) -> str | None:
    if not 1 <= args.port <= 65535:
        return "--port must be between 1 and 65535"
    low, high = profile.unit_id_range
    if not low <= args.unit_id <= high:
        return f"--unit-id must be between {low} and {high} for board {profile.key}"
    if not 0.5 <= args.timeout <= 30:
        return "--timeout must be between 0.5 and 30 seconds"
    if not 0 <= args.settle <= 60:
        return "--settle must be between 0 and 60 seconds"
    if not keys:
        return "--keys names no candidate"
    if len(set(keys)) != len(keys):
        return "--keys names a candidate twice"
    for key in keys:
        if (message := candidate_error(profile, key)) is not None:
            return message
    return None


def _plan_text(profile: BoardProfile, keys: Sequence[str], settle_s: float) -> str:
    lines = [
        f"Board {profile.key} ({profile.name}), profile {profile.verification.value}."
        f" Checked in the field: {', '.join(profile.example_models) or 'none'}.",
        "It will write, one at a time:",
    ]
    for key in keys:
        register = profile.register(key)
        span = full_range(register)
        lines.append(
            f"  {key:<20} {register.table.value} {register.address}: every raw value {span[0]}..{span[-1]}"
            f" except the original ({len(span) - 1} writes), then the original"
        )
    if POWER in keys and len(keys) > 1:
        lines.append("If the pump is off it is switched on first and off again last; if on, power is tested last.")
    elif POWER not in keys:
        lines.append("Power is not in this run: writes only take while the pump is running, so switch it on first.")
    minutes = estimate_s(profile, keys, settle_s) / 60
    lines.append(
        f"{planned_writes(profile, keys)} test writes, {settle_s:g} s settle each: about {minutes:.0f} minutes."
    )
    return "\n".join(lines)


async def _run(
    args: argparse.Namespace,
    profile: BoardProfile,
    keys: list[str],
    open: OpenClient,  # noqa: A002
    should_stop: Callable[[], bool],
    on_connected: Callable[[], None],
) -> WriteCheckRun:
    framing = Framing(args.framing)
    read_blocks = frozenset(block_spec(profile, profile.register(k)) for k in keys)
    targets = write_targets(profile, keys)

    async def connect() -> WriteCheckLink:
        client = cast(WriteClient, await open(args.host, args.port, args.timeout, framing))
        clients.append(client)
        return WriteCheckLink(
            client,
            unit_id=args.unit_id,
            read_blocks=read_blocks,
            write_targets=targets,
            min_gap_s=profile.read_rules.min_gap_s,
            order_matched=framing is Framing.RTU,
        )

    clients: list[WriteClient] = []
    try:
        link = await connect()
        on_connected()
        return await run_write_check(
            link, profile=profile, keys=keys, settle_s=args.settle, should_stop=should_stop, reopen=connect
        )
    finally:
        for client in clients:
            client.close()


def main(
    argv: Sequence[str] | None = None,
    *,
    stdin: TextIO = sys.stdin,
    stdout: TextIO = sys.stdout,
    stderr: TextIO = sys.stderr,
    open: OpenClient = open_client,  # noqa: A002
    install_interrupt: InstallInterrupt = install_signal_handlers,
) -> int:
    from app.modbus.write_check_report import build_transcript, render_report

    args = _parser().parse_args(argv)

    def fail(message: str) -> int:
        print(f"error: {message}", file=stderr)
        return EXIT_NOT_STARTED

    profile = PROFILES.get(args.board)
    if profile is None:
        return fail(f"unknown board '{args.board}'; known boards: {', '.join(PROFILES)}")
    if args.unit_id is None:
        args.unit_id = profile.default_unit_id
    keys = [k.strip() for k in args.keys.split(",") if k.strip()]
    if (message := _invalid(args, profile, keys)) is not None:
        return fail(message)
    if args.output and (message := output_path_error(args.output, args.overwrite)):
        return fail(message)
    if not stdin.isatty():
        return fail("standard input is not interactive; this program cannot run unattended")

    state = {"interrupted": False, "phase": "waiting"}

    def on_interrupt() -> None:
        state["interrupted"] = True
        if state["phase"] == "waiting":
            raise KeyboardInterrupt

    def on_connected() -> None:
        state["phase"] = "running"

    install_interrupt(on_interrupt)
    try:
        print(_PRECONDITIONS, file=stdout)
        print(_plan_text(profile, keys, args.settle), file=stdout)
        print('Type "write" to continue: ', end="", file=stdout, flush=True)
        if stdin.readline().rstrip("\r\n") != "write":
            return fail("confirmation declined; nothing was sent")
        run = asyncio.run(_run(args, profile, keys, open, lambda: state["interrupted"], on_connected))
    except KeyboardInterrupt:
        return EXIT_INTERRUPTED
    except Exception as exc:  # noqa: BLE001
        if state["phase"] == "waiting":
            if isinstance(exc, OSError):
                return fail(f"could not connect to {args.host}:{args.port}")
            raise
        # The run handles its own errors; this is a last resort after writes may have been sent.
        print(
            f"error: the run stopped unexpectedly after connecting ({_error_text(exc)}). Writes may have"
            " been sent and not restored: check power, operating mode, power mode and the setpoints"
            " on the pump's display against a probe taken before this run.",
            file=stderr,
        )
        return EXIT_NOT_RESTORED

    status = exit_status(run)
    try:
        print(render_report(run, profile), file=stdout)
    except Exception as exc:  # noqa: BLE001 - the manual actions must never be lost
        print(f"error: the report could not be rendered ({_error_text(exc)})", file=stderr)
        for action in run.manual_actions:
            print(
                f"MANUAL ACTION: {action.name} ({action.table.value} {action.address}): set to {action.original_raw}",
                file=stdout,
            )
        status = max(status, EXIT_INCOMPLETE) if status != EXIT_INTERRUPTED else status
    if args.output:
        transcript = build_transcript(
            run,
            port=args.port,
            unit_id=args.unit_id,
            framing=args.framing,
            timeout_s=args.timeout,
            version=__version__,
        )
        try:
            with Path(args.output).open("w" if args.overwrite else "x") as handle:
                handle.write(json.dumps(transcript, indent=2) + "\n")
        except OSError as exc:
            print(f"error: could not write the transcript: {exc}", file=stderr)
            if status == EXIT_OK:
                status = EXIT_INCOMPLETE
    return status


if __name__ == "__main__":
    raise SystemExit(main())
