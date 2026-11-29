"""Report and transcript for the read-only probe (spec 001). Both are pure functions."""

from __future__ import annotations

from datetime import UTC
from typing import Any

from app.modbus.codec import decode
from app.modbus.faults import decode_faults
from app.modbus.model import BIT_TABLES, BoardProfile, Codec, Register, Table, TextField
from app.modbus.probe import ProbeRun, RunEnd
from app.modbus.readonly_link import BlockResult, FailReason, Outcome

TRANSCRIPT_FORMAT_VERSION = 2

_RUN_END_TEXT = {
    RunEnd.COMPLETE: "complete",
    RunEnd.ABORTED_FAILURES: "aborted after consecutive failures",
    RunEnd.ABORTED_CONNECTION: "aborted on connection loss",
    RunEnd.INTERRUPTED: "interrupted",
}
_TEMP_CODECS = (Codec.TEMP_TYPE1, Codec.TEMP_TYPE2)
_UNCONFIRMED_MARK = "  (unconfirmed: read after a timeout)"
_EXTENDED_HEADING = "== Extended blocks (outside the vendor's allowed first addresses; unverified) =="
_ESTIMATE_NOTE = " (estimated: current x PFC voltage)"


class _Raw:
    """Raw values by (table, address); a block that is not ok contributes nothing."""

    def __init__(self, run: ProbeRun) -> None:
        self._values: dict[tuple[Table, int], int] = {}
        self._unconfirmed: set[tuple[Table, int]] = set()
        self.blocks: dict[tuple[Table, int], BlockResult] = {}
        for result in run.results:
            self.blocks[(result.spec.table, result.spec.start)] = result
            if result.outcome is Outcome.OK and result.values is not None:
                for offset, value in enumerate(result.values):
                    self._values[(result.spec.table, result.spec.start + offset)] = value
                    if result.unconfirmed:
                        self._unconfirmed.add((result.spec.table, result.spec.start + offset))

    def get(self, table: Table, address: int) -> int | None:
        return self._values.get((table, address))

    def unconfirmed(self, table: Table, address: int) -> bool:
        return (table, address) in self._unconfirmed


def _mode_name(profile: BoardProfile, register: Register, raw: int) -> str | None:
    names = profile.value_names.get(register.key)
    if names is None:
        return None
    return names.get(raw, "unknown")


def _decoded_text(profile: BoardProfile, register: Register, raw: int) -> str:
    name = _mode_name(profile, register, raw)
    if name is not None:
        return name
    value = decode(register, raw)
    match register.codec:
        case Codec.BOOL:
            return "on" if value else "off"
        case Codec.TEMP_TYPE1 | Codec.TEMP_TYPE2:
            return f"{value:.1f} °C"
        case Codec.DECI:
            return f"{value:.1f} {register.unit}".rstrip()
        case _:
            return f"{raw} {register.unit}" if register.unit else ""


def _suspect_reason(register: Register, raw: int) -> str | None:
    if register.zero_means_unsupported and raw == 0:
        return "0 means unsupported"
    if register.raw_min is not None and register.raw_max is not None:
        if not register.raw_min <= raw <= register.raw_max:
            return "outside raw range"
        if (raw - register.raw_min) % register.raw_step:
            return "off raw step"
    if register.codec in _TEMP_CODECS and not -40 <= decode(register, raw) <= 120:
        return "implausible temperature"
    return None


def _value_text(profile: BoardProfile, register: Register, raw: int) -> str:
    """`raw N  decoded` with a SUSPECT suffix when it applies."""
    text = f"raw {raw}"
    decoded = _decoded_text(profile, register, raw)
    if decoded:
        text += f"  {decoded}"
    reason = _suspect_reason(register, raw)
    if reason:
        text += f" SUSPECT ({reason})"
    return text


def _block_label(result: BlockResult) -> str:
    spec = result.spec
    where = f"{spec.table.value} {spec.start}-{spec.start + spec.count - 1}"
    match result.outcome:
        case Outcome.OK:
            marks = [
                m
                for m, on in (
                    ("repaired: unit id byte restored", result.repaired),
                    ("unconfirmed: follows a timeout", result.unconfirmed),
                )
                if on
            ]
            return f"[ok, {', '.join(marks)}] {where}" if marks else f"[ok] {where}"
        case Outcome.REFUSED:
            return f"[refused: exception 0x{result.exception_code:02X}] {where}"
        case Outcome.FAILED:
            reason = result.reason.value.replace("_", " ") if result.reason else "unknown"
            if result.reason is FailReason.GATEWAY_EXCEPTION and result.exception_code is not None:
                reason += f" (exception 0x{result.exception_code:02X})"
            return f"[failed: {reason}] {where}"
        case _:
            return f"[not attempted] {where}"


def _block_lines(result: BlockResult, profile: BoardProfile) -> list[str]:
    lines = [_block_label(result)]
    if result.outcome is not Outcome.OK or result.values is None:
        return lines
    spec = result.spec
    if spec.table in BIT_TABLES:
        groups = ["".join(str(v) for v in result.values[i : i + 8]) for i in range(0, len(result.values), 8)]
        lines.append("  raw bits: " + " ".join(groups))
        if spec.table is Table.DISCRETE_INPUT and spec.start == profile.fault_block_start:
            lines.append("  see Active faults")
            return lines
        other: list[int] = []
        for offset, value in enumerate(result.values):
            address = spec.start + offset
            register = profile.at(spec.table, address)
            if register is not None:
                lines.append(_register_line(profile, register, value))
            elif value:
                other.append(address)
        lines.append("  other bits set: " + (", ".join(str(a) for a in other) if other else "none"))
        return lines
    for offset, value in enumerate(result.values):
        address = spec.start + offset
        register = profile.at(spec.table, address)
        lines.append(_register_line(profile, register, value) if register else f"  {address}  -  raw {value}")
    return lines


def _register_line(profile: BoardProfile, register: Register, raw: int) -> str:
    line = f"  {register.address}  {register.key}  {register.name}  {_value_text(profile, register, raw)}"
    if register.notes:
        line += f"  ({register.notes})"
    return line


def _summary(profile: BoardProfile, raw: _Raw) -> list[str]:
    def line(key: str, label: str | None = None) -> str:
        register = profile.register(key)
        value = raw.get(register.table, register.address)
        if value is None:
            return f"{label or key}  unavailable"
        mark = _UNCONFIRMED_MARK if raw.unconfirmed(register.table, register.address) else ""
        return f"{label or key}  {_value_text(profile, register, value)}{mark}"

    lines: list[str] = []
    for key, label in (
        ("power", "power (coil 0)"),
        ("running", "running (discrete input 0)"),
        ("operating_mode", None),
        ("power_mode", None),
    ):
        if profile.has(key):
            lines.append(line(key, label))

    setpoints = profile.setpoint_by_operating_mode
    if profile.has("operating_mode"):
        mode = raw.get(Table.HOLDING, profile.register("operating_mode").address)
        keys = [setpoints[mode]] if mode in setpoints else list(setpoints.values())
    else:
        keys = list(setpoints.values())
    lines += [line(k) for k in keys]
    lines += [line(k) for k in ("inlet_temp", "outlet_temp", "ambient_temp") if profile.has(k)]

    if profile.has("compressor_current") and profile.has("pfc_voltage"):
        current, voltage = profile.register("compressor_current"), profile.register("pfc_voltage")
        raw_current, raw_voltage = raw.get(Table.INPUT, current.address), raw.get(Table.INPUT, voltage.address)
        if raw_current is None or raw_voltage is None:
            lines.append("estimated compressor power  unavailable")
        else:
            watts = decode(current, raw_current) * decode(voltage, raw_voltage)
            lines.append(f"estimated compressor power  {round(watts)} W{_ESTIMATE_NOTE}")
    return lines


def _faults(profile: BoardProfile, raw: _Raw) -> list[str]:
    if profile.fault_block_start is None:
        return ["not defined for this board"]
    block = raw.blocks.get((Table.DISCRETE_INPUT, profile.fault_block_start))
    if block is None or block.outcome is not Outcome.OK or block.values is None:
        return ["unavailable"]
    faults = decode_faults([bool(v) for v in block.values], profile.faults, profile.fault_block_start)
    mark = _UNCONFIRMED_MARK if block.unconfirmed else ""
    if not faults:
        return ["none" + mark]
    return [f"{f.code}  {f.kind.value}  {f.description}{mark}" for f in faults]


def _printable(byte: int) -> str:
    return chr(byte) if 0x20 <= byte <= 0x7E else "."


def _ascii_line(field: TextField, raw: _Raw) -> str:
    values = [raw.get(field.table, a) for a in range(field.first, field.last + 1)]
    low = "".join("?" if v is None else _printable(v & 0xFF) for v in values)
    two = "".join("??" if v is None else _printable(v >> 8 & 0xFF) + _printable(v & 0xFF) for v in values)
    return f'{field.label}  low byte: "{low}"  two bytes: "{two}"'


def _raw_field_line(field: TextField, raw: _Raw) -> str:
    value = raw.get(field.table, field.first)
    return f"{field.label}  " + ("unavailable" if value is None else f"raw {value}")


def _counts(results: list[BlockResult]) -> str:
    def n(outcome: Outcome) -> int:
        return sum(1 for r in results if r.outcome is outcome)

    return (
        f"{n(Outcome.OK)} ok, {n(Outcome.REFUSED)} refused, {n(Outcome.FAILED)} failed, "
        f"{n(Outcome.NOT_ATTEMPTED)} not attempted"
    )


def render_report(run: ProbeRun, profile: BoardProfile) -> str:
    raw = _Raw(run)
    standard = [r for r in run.results if not r.spec.extended]
    extended = [r for r in run.results if r.spec.extended]

    out = [f"board: {profile.key} ({profile.name}) — profile {profile.verification.value}"]
    out += ["== Summary: compare with the pump display =="]
    out += _summary(profile, raw)
    out += ["", "== Active faults =="]
    out += _faults(profile, raw)
    out += ["", "== Standard blocks =="]
    for result in standard:
        out += _block_lines(result, profile)

    if run.extended:
        out += ["", _EXTENDED_HEADING]
        for result in extended:
            out += _block_lines(result, profile)
        out += [_ascii_line(f, raw) for f in profile.text_fields]
        out += [_raw_field_line(f, raw) for f in profile.raw_fields]

    out += ["", "== Result =="]
    out.append(f"standard: {_counts(standard)}")
    if run.extended:
        out.append(f"extended: {_counts(extended)}")
    if repaired := sum(1 for r in run.results if r.repaired):
        out.append(f"repaired: {repaired} block(s) had their lost unit id byte restored; the link is marginal")
    if unconfirmed := sum(1 for r in run.results if r.unconfirmed):
        out.append(
            f"unconfirmed: {unconfirmed} block(s) followed a timeout; with RTU framing their values may "
            "belong to the previous block"
        )
    out.append(f"run ended: {_RUN_END_TEXT[run.end]}")
    return "\n".join(out) + "\n"


def build_transcript(run: ProbeRun, *, port: int, unit_id: int, timeout_s: float, probe_version: str) -> dict[str, Any]:
    """The JSON-serialisable transcript. It never contains the gateway host."""
    return {
        "format_version": TRANSCRIPT_FORMAT_VERSION,
        "probe_version": probe_version,
        "board": run.board,
        "started_utc": run.started_utc.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "port": port,
        "unit_id": unit_id,
        "timeout_s": timeout_s,
        "extended": run.extended,
        "run_end": run.end.value,
        "blocks": [
            {
                "table": r.spec.table.value,
                "start": r.spec.start,
                "count": r.spec.count,
                "extended": r.spec.extended,
                "outcome": r.outcome.value,
                "reason": r.reason.value if r.reason else None,
                "exception_code": r.exception_code,
                "repaired": r.repaired,
                "unconfirmed": r.unconfirmed,
                "values": list(r.values) if r.outcome is Outcome.OK and r.values is not None else None,
            }
            for r in run.results
        ],
    }
