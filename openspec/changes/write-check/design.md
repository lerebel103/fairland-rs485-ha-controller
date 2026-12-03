## Context

The read-only probe (`app/modbus/probe.py`, `app/modbus/readonly_link.py`, `app/modbus/probe_report.py`) reads every block and has confirmed the AXCR21V serves the `mwh298` map. Its structure fits here too: a pure run function driven through a link protocol, a command line with a typed confirmation, and a report and transcript. The controller's `ModbusClient.write` cannot be reused. It refuses unverified profiles through `codec.encode`, and that gate must stay in place.

## Goals / Non-Goals

**Goals:** evidence, per candidate register and value, that a write is accepted, read back, kept and restored; the pump left as found; testable with no hardware.

**Non-Goals:** marking a profile verified; widening an allowlist; changing the controller's write path; display comparison (the maintainer reads the display).

## Decisions

- **Own program and sender, not the controller client.** The exception to rule 2 stays in one module that the controller never imports. `WriteCheckLink` follows the pattern of `ReadOnlyLink`: an allowed set of read blocks (the profile's `poll_blocks`) and an allowed set of `(table, address)` write targets (the candidates), with spacing, quiet time and failure classification from `readonly_link`. It calls only the four read methods, `write_coil` and `write_register`.
- **Candidate set is a constant, not the profile's allowlist.** `CANDIDATES = ("power", "operating_mode", "power_mode", "target_temp_auto", "target_temp_heating", "target_temp_cooling")`. On `mwh366` four of these are intentionally not app-writable, and testing them is the point. They must still be `device_writable` with a raw range, which is checked before connecting.
- **`codec.to_raw` split from `codec.encode`.** The conversion and range checks move into `to_raw(register, value) -> int`, and `encode` keeps the `may_write` check and calls `to_raw`. That keeps behaviour identical for the controller and lets the program validate test values without a permission bypass. `tests/unit/test_ha_no_write.py` already forbids `encode` in `app/ha/`; add `to_raw` to that list.
- **Read back through the covering poll block, twice.** Immediately, then after `--settle` (default 5 s). A value the controller accepts then overwrites shows as a mismatch on the second read. The whole block is kept so side effects on neighbours (for example, a mode change moving a setpoint) are visible.
- **Restore is a stack.** Each confirmed or unknown-outcome test write pushes `(key, original_raw)` if not already pushed. After each candidate, and on any abort, the stack is unwound in reverse. A restore is sent once; failure becomes a manual action, never a loop.
- **Unexpected errors still restore (review, 2026-12-03).** `begin`, `sweep` and `finish` catch any exception the link does not classify: testing stops (`RunEnd.ABORTED_ERROR`), the changed register and power are restored, and the error goes in the report. An error that escapes the run after connecting exits 3 with a warning. A restore read-back that differs is read once more after the settle time; the restore is never written twice. The link holds the allowed raw set per target, and a reconnect closes the old client first.
- **Interrupt handling copies the probe.** The signal handler sets a flag. An in-flight request finishes, no new test write starts, and the restore runs. A second interrupt during the restore is ignored, and the report says so.
- **Confirmation word `write`, no `--yes`.** Unlike the probe, this program can change the pump, so the confirmation cannot be scripted.
- **The pump runs during the check (maintainer, 2026-12-03).** Writes only take while the pump is on. With `power` in the run, an off pump is switched on first (power's test write), the others are swept and restored while it runs, and restoring power switches it off last. A running pump has power tested last. `_Runner` splits a candidate into `begin`, `sweep` and `finish` so power can bracket the others.
- **Reading the power-mode result (maintainer, 2026-12-03).** Turbo is not taken without water flow (seen from the vendor app). When verifying, all four power-mode values are treated as valid if smart (0) and silence (1) are confirmed. This is a rule for judging the output; the program reports each value as it is.
- **Full-range sweeps (maintainer decision 2026-12-03).** Modes and setpoints are written at every raw value in range, ascending, then restored. Power goes to the opposite of the original value, either direction, with no extra prompt (no water flow, so the compressor cannot start). The prompt states the write count and estimated duration.

## Files

The implementer reads only these.

| Path | Action |
|---|---|
| `app/modbus/codec.py` | modify: extract `to_raw(register, value) -> int`; `encode` calls it after the permission check |
| `app/modbus/write_check_link.py` | create: `WriteCheckLink` |
| `app/modbus/write_check.py` | create: `CANDIDATES`, `values_to_test`, `run_write_check`, command line |
| `app/modbus/write_check_report.py` | create: `render_report`, `build_transcript` |
| `tests/unit/fakes_write_check.py` | create: `FakePump` (a register image that answers reads and writes; scripted refusals, timeouts, overwrites, side effects, connection loss) |
| `tests/unit/test_codec.py` | modify: `to_raw` cases; `encode` still refuses unverified |
| `tests/unit/test_write_check_link.py`, `tests/unit/test_write_check.py`, `tests/unit/test_write_check_report.py` | create |
| `tests/unit/test_ha_no_write.py` | modify: forbid `to_raw` and `app.modbus.write_check*` in `app/ha/` |
| `AGENTS.md`, `.claude/skills/live-probe/SKILL.md`, `docs/modbus-map.md`, `docs/roadmap.md`, `docs/design-decisions.md`, `README.md` | modify |

Read-only references: `app/modbus/probe.py`, `app/modbus/readonly_link.py`, `app/modbus/probe_report.py`, `app/modbus/model.py`, `app/modbus/boards/mwh366.py`, `tests/unit/test_probe.py` (test style).

## Interfaces

```python
# app/modbus/write_check_link.py
@dataclass(frozen=True, slots=True)
class WriteOutcome:
    target: tuple[Table, int]
    raw: int
    outcome: Outcome                   # OK, REFUSED or FAILED (from readonly_link)
    reason: FailReason | None = None
    exception_code: int | None = None

class WriteCheckLink:
    def __init__(self, client: WriteClient, *, unit_id: int, read_blocks: frozenset[BlockSpec],
                 write_targets: frozenset[tuple[Table, int]], min_gap_s: float,
                 sleep=..., monotonic=..., order_matched: bool = False) -> None: ...
    async def read_block(self, spec: BlockSpec) -> BlockResult: ...
    async def write(self, table: Table, address: int, raw: int) -> WriteOutcome: ...  # COIL -> 05, HOLDING -> 06

# app/modbus/write_check.py
CANDIDATES: tuple[str, ...]
def values_to_test(register: Register, original_raw: int) -> tuple[int, ...]: ...   # W3.2
class ValueResult(StrEnum): CONFIRMED, MISMATCH, REFUSED, FAILED
@dataclass(frozen=True, slots=True)
class ValueCheck:  raw: int; result: ValueResult; read_now: int | None; read_settled: int | None
                   side_effects: tuple[tuple[str, int, int], ...]; exception_code: int | None
@dataclass(frozen=True, slots=True)
class CandidateCheck: key: str; original_raw: int | None; values: tuple[ValueCheck, ...]
                      restore_confirmed: bool | None; skipped_reason: str | None
@dataclass(frozen=True, slots=True)
class WriteCheckRun: board: str; started_utc: datetime; settle_s: float; candidates: tuple[CandidateCheck, ...]
                     requests: tuple[dict, ...]; end: RunEnd; manual_actions: tuple[tuple[str, int, int | None], ...]
async def run_write_check(link, *, profile, keys, settle_s, should_stop, now=..., sleep=...) -> WriteCheckRun: ...
def main(argv=None, *, stdin, stdout, stderr, open=open_client, install_interrupt=...) -> int: ...
```

Command line: `python -m app.modbus.write_check HOST [--port 4196] [--board mwh366] [--unit-id N] [--framing tcp|rtu] [--timeout 3] [--keys k1,k2] [--settle 5] [--output PATH] [--overwrite]`. Exit statuses per W8.

## Risks

- **This writes to unverified hardware.** Mitigations: a fixed candidate set, an allowed-target sender, single writes only (no 15 or 16), one at a time, a typed confirmation with no bypass, restore on every exit path, and `safety-reviewer` before the PR.
- **Power cycling** could start the compressor if there were water flow; the maintainer runs it with none.
- **RTU order matching after a timeout.** A late reply can be taken as the read-back. As in the probe (R3.11), any read after a timeout is marked unconfirmed and cannot produce `confirmed`.
- **A setpoint write could be clamped by the controller** into a different value. The second read-back records this as a mismatch with both values.
