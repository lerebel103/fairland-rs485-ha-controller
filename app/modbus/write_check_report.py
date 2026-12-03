"""Report and JSON transcript of a write-check run (write-check W7)."""

from __future__ import annotations

from typing import Any

from app.modbus.codec import decode
from app.modbus.model import BoardProfile
from app.modbus.write_check import CandidateCheck, ValueCheck, WriteCheckRun

TRANSCRIPT_FORMAT = 1


def _shown(profile: BoardProfile, key: str, raw: int | None) -> str:
    if raw is None:
        return "—"
    register = profile.register(key)
    value = decode(register, raw)
    name = profile.value_names.get(key, {}).get(raw)
    if name is not None:
        return f"{raw} ({name})"
    if isinstance(value, bool):
        return f"{raw} ({'on' if value else 'off'})"
    unit = f" {register.unit}" if register.unit else ""
    return f"{raw} ({value:g}{unit})" if value != raw or unit else str(raw)


def _value_line(profile: BoardProfile, key: str, check: ValueCheck) -> str:
    line = f"    {_shown(profile, key, check.raw):<22} {check.result.value:<10}"
    if check.read_now is not None or check.read_settled is not None:
        line += f" read {check.read_now if check.read_now is not None else '—'}"
        line += f", after settle {check.read_settled if check.read_settled is not None else '—'}"
    if check.exception_code is not None:
        line += f" exception {check.exception_code}"
    if check.reason:
        line += f" ({check.reason})"
    for effect in check.side_effects:
        line += f"\n      side effect: {effect.name} {effect.before} -> {effect.after}"
    return line


def _candidate(profile: BoardProfile, c: CandidateCheck) -> list[str]:
    lines = [
        f"{c.key}  ({c.table.value} {c.address})  original {_shown(profile, c.key, c.original_raw)}  -> {c.summary}"
    ]
    if c.skipped_reason:
        lines.append(f"  {c.skipped_reason}")
    lines += [_value_line(profile, c.key, v) for v in c.values]
    if c.restore is None:
        if c.values:
            lines.append("  restore: not needed (every value was refused)")
    elif c.restore.confirmed:
        why = f" ({c.restore.reason})" if c.restore.reason else ""
        lines.append(f"  restore: confirmed at {_shown(profile, c.key, c.restore.read_back)}{why}")
        for effect in c.restore.left_changed:
            lines.append(f"  NOT RESTORED neighbour: {effect.name} was {effect.before}, now {effect.after}")
    else:
        lines.append(f"  restore: NOT CONFIRMED ({c.restore.reason}); last read {c.restore.read_back}")
    return lines


def render_report(run: WriteCheckRun, profile: BoardProfile) -> str:
    lines: list[str] = []
    if run.manual_actions:
        lines.append("MANUAL ACTION NEEDED: set these back on the pump (raw values; see docs/boards):")
        for action in run.manual_actions:
            lines.append(
                f"  {action.name} ({action.table.value} {action.address}): set to {action.original_raw},"
                f" last read {action.last_read if action.last_read is not None else 'unknown'}"
            )
        lines.append("")
    for error in run.errors:
        lines.append(f"Unexpected error, handled: {error}")
    if run.errors:
        lines.append("")
    lines.append(
        f"Write check, board {run.board}, started {run.started_utc.isoformat()}, settle {run.settle_s:g} s,"
        f" run {run.end.value}{', reconnected once' if run.reconnected else ''}"
    )
    lines.append("")
    for candidate in run.candidates:
        lines += _candidate(profile, candidate)
        lines.append("")
    lines.append("Summary:")
    for candidate in run.candidates:
        lines.append(f"  {candidate.key:<20} {candidate.summary}")
    return "\n".join(lines)


def _effect(e: Any) -> dict[str, Any]:
    return {"name": e.name, "address": e.address, "before": e.before, "after": e.after}


def build_transcript(
    run: WriteCheckRun, *, port: int, unit_id: int, framing: str, timeout_s: float, version: str
) -> dict[str, Any]:
    """Everything needed to judge the run without rerunning it. Holds no host name (W7.2)."""
    return {
        "format": TRANSCRIPT_FORMAT,
        "program": "write_check",
        "version": version,
        "board": run.board,
        "port": port,
        "unit_id": unit_id,
        "framing": framing,
        "timeout_s": timeout_s,
        "settle_s": run.settle_s,
        "started_utc": run.started_utc.isoformat(),
        "end": run.end.value,
        "reconnected": run.reconnected,
        "errors": list(run.errors),
        "manual_actions": [
            {
                "name": a.name,
                "table": a.table.value,
                "address": a.address,
                "original_raw": a.original_raw,
                "last_read": a.last_read,
            }
            for a in run.manual_actions
        ],
        "candidates": [
            {
                "key": c.key,
                "table": c.table.value,
                "address": c.address,
                "original_raw": c.original_raw,
                "summary": c.summary,
                "skipped_reason": c.skipped_reason,
                "values": [
                    {
                        "raw": v.raw,
                        "result": v.result.value,
                        "read_now": v.read_now,
                        "read_settled": v.read_settled,
                        "exception_code": v.exception_code,
                        "reason": v.reason,
                        "side_effects": [_effect(e) for e in v.side_effects],
                    }
                    for v in c.values
                ],
                "restore": None
                if c.restore is None
                else {
                    "confirmed": c.restore.confirmed,
                    "read_back": c.restore.read_back,
                    "reason": c.restore.reason,
                    "left_changed": [_effect(e) for e in c.restore.left_changed],
                },
            }
            for c in run.candidates
        ],
        "requests": list(run.requests),
    }
