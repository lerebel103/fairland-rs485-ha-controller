"""State messages for the pump entities (spec P3 to P8). Pure: returns data, publishes nothing.

A value that is absent, unsupported or not finite produces no message, so Home Assistant
never receives a placeholder such as `unavailable`. State is not retained.
"""

from __future__ import annotations

import json
import math
from collections.abc import Mapping
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from typing import TYPE_CHECKING

from app.ha import topics
from app.ha.catalogue import NO_FAULT, build_catalogue, label, slug
from app.ha.ports import PollSnapshot
from app.modbus.model import BoardProfile, Codec, Fault

if TYPE_CHECKING:
    from app.ha.controls import ControlSpec

PUMP_OFFLINE_AFTER = 3
HVAC_MODES = {"auto": "auto", "heating": "heat", "cooling": "cool"}  # operating mode slug -> hvac mode


@dataclass(frozen=True, slots=True)
class Message:
    topic: str
    payload: str
    retain: bool


@dataclass(frozen=True, slots=True)
class Diagnostics:
    consecutive_failed_passes: int
    total_read_failures: int
    total_decode_errors: int
    last_success: datetime | None
    app_version: str
    board: str


@dataclass(frozen=True, slots=True)
class PumpLink:
    consecutive_failed_passes: int
    online: bool


def advance_link(link: PumpLink, snap: PollSnapshot, offline_after: int = PUMP_OFFLINE_AFTER) -> PumpLink:
    """A pass with no successful block counts as failed; any successful block recovers the link."""
    if snap.blocks_ok >= 1:
        return PumpLink(0, True)
    failed = link.consecutive_failed_passes + 1
    return PumpLink(failed, link.online and failed < offline_after)


def advance_diagnostics(diag: Diagnostics, snap: PollSnapshot, decode_errors: int = 0) -> Diagnostics:
    ok = snap.blocks_ok >= 1
    return replace(
        diag,
        consecutive_failed_passes=0 if ok else diag.consecutive_failed_passes + 1,
        total_read_failures=diag.total_read_failures + snap.blocks_failed,
        total_decode_errors=diag.total_decode_errors + decode_errors,
        last_success=snap.taken_at if ok else diag.last_success,
    )


def availability_message(node: str, online: bool) -> Message:
    return Message(topics.pump_availability(node), "online" if online else "offline", True)


def _utc_iso(moment: datetime) -> str:
    return moment.astimezone(UTC).isoformat().replace("+00:00", "Z")


def _diagnostic_messages(
    profile: BoardProfile, node: str, snap: PollSnapshot | None, diag: Diagnostics
) -> list[Message]:
    def msg(name: str, payload: str) -> Message:
        return Message(topics.diagnostic_state(node, name), payload, False)

    out = [
        msg("app_version", diag.app_version),
        msg("board", diag.board),
        msg("verification", label(profile.verification.value)),
    ]
    if snap is not None:
        out += [
            msg("gateway_link", "ON" if snap.blocks_ok >= 1 else "OFF"),
            msg("failed_passes", str(diag.consecutive_failed_passes)),
            msg("read_failures", str(diag.total_read_failures)),
            msg("decode_errors", str(diag.total_decode_errors)),
        ]
    if snap is not None and (duration := _number(snap.duration_s, 3)):
        out.append(msg("poll_duration", duration))
    if diag.last_success is not None:
        out.append(msg("last_poll", _utc_iso(diag.last_success)))
    return out


def _number(value: float | int, decimals: int) -> str | None:
    """Plain decimal string, or None when the value is not a finite number."""
    if isinstance(value, bool):
        return None
    if isinstance(value, float):
        if not math.isfinite(value):
            return None
        if decimals == 0:
            return str(int(round(value)))
        text = f"{round(value, decimals):.{decimals}f}".rstrip("0")
        return text + "0" if text.endswith(".") else text
    return str(int(value))


_ENUM_KEYS = ("operating_mode", "power_mode")


def unnamed_values(profile: BoardProfile, snap: PollSnapshot | None) -> list[str]:
    """Register keys whose raw enum value has no name in the profile (their state is dropped)."""
    if snap is None:
        return []
    return [
        key
        for key in _ENUM_KEYS
        if key in snap.values and key in profile.value_names and snap.values[key] not in profile.value_names[key]
    ]


def _enum_payload(profile: BoardProfile, key: str, value: float | int | bool) -> str | None:
    names = profile.value_names.get(key)
    if names is None or isinstance(value, bool) or not isinstance(value, int):
        return None
    name = names.get(value)
    return label(name) if name is not None else None


MAX_STATE_CHARS = 255  # Home Assistant rejects a state longer than this


def _fault_text(faults: list[Fault], limit: int = MAX_STATE_CHARS) -> str:
    """Short names of the active faults, lowest address first, or `No fault`.

    Kept within Home Assistant's state limit: whole names that fit, then `+N more`. The complete
    list is always in the fault attributes.
    """
    if not faults:
        return "No fault"
    names = [f.short or f.description for f in faults]
    for shown in range(len(names), 0, -1):
        hidden = len(names) - shown
        text = ", ".join(names[:shown]) + (f", +{hidden} more" if hidden else "")
        if len(text) <= limit:
            return text
    return names[0][: limit - 1] + "\u2026"  # a single name longer than the limit


def _fault_messages(node: str, snap: PollSnapshot) -> list[Message]:
    faults = sorted(snap.active_faults, key=lambda f: f.address)
    attrs = {
        "active_faults": [
            {"code": f.code, "address": f.address, "kind": f.kind.value, "description": f.description} for f in faults
        ]
    }
    return [
        Message(topics.state_topic(node, "sensor", "fault"), faults[0].code if faults else NO_FAULT, False),
        Message(topics.state_topic(node, "sensor", "fault_description"), _fault_text(faults), False),
        Message(topics.fault_attributes(node), json.dumps(attrs), False),
        Message(topics.state_topic(node, "binary_sensor", "fault_active"), "ON" if faults else "OFF", False),
    ]


def build_state_messages(
    profile: BoardProfile, node: str, snap: PollSnapshot | None, diag: Diagnostics
) -> list[Message]:
    """State messages for the pump sensors and binary sensors present in `snap`."""
    messages = _diagnostic_messages(profile, node, snap, diag)
    if snap is None:
        return messages
    for spec in build_catalogue(profile):
        if not spec.pump or not profile.has(spec.key):  # pump readings, standard or diagnostic (P8.6)
            continue
        if spec.options is not None:
            if spec.key in _ENUM_KEYS and spec.key in snap.values:
                enum = _enum_payload(profile, spec.key, snap.values[spec.key])
                if enum is not None:
                    messages.append(Message(topics.state_topic(node, spec.component, spec.key), enum, False))
            continue
        if spec.component not in ("sensor", "binary_sensor") or spec.key not in snap.values:
            continue
        register = profile.register(spec.key)
        value = snap.values[spec.key]
        if register.codec is Codec.BOOL:
            payload: str | None = "ON" if value else "OFF"
        else:
            payload = _number(value, 0 if register.codec is Codec.RAW else 1)
        if payload:
            messages.append(Message(topics.state_topic(node, spec.component, spec.key), payload, False))
    current = snap.values.get("compressor_current")
    voltage = snap.values.get("pfc_voltage")
    if current is not None and voltage is not None:
        try:
            power = float(current) * float(voltage)
        except TypeError, ValueError, OverflowError:
            power = math.nan
        payload = _number(power, 0)
        if payload:
            messages.append(Message(topics.state_topic(node, "sensor", "compressor_power_est"), payload, False))
    if snap.faults_read:
        messages += _fault_messages(node, snap)
    return messages


def _climate_messages(profile: BoardProfile, node: str, values: Mapping[str, float | int | bool]) -> list[Message]:
    """Hvac mode, target and current temperature and preset of the climate entity (spec K5.1)."""

    def msg(field: str, payload: str) -> Message:
        return Message(topics.control_state(node, f"climate/{field}"), payload, False)

    out: list[Message] = []
    mode_raw = values.get("operating_mode")
    power = values.get("power")
    if power is not None:
        name = profile.value_names.get("operating_mode", {}).get(mode_raw) if isinstance(mode_raw, int) else None
        hvac = HVAC_MODES.get(slug(name) if name else "") if power else "off"
        if hvac:
            out.append(msg("mode", hvac))
    setpoint = profile.setpoint_by_operating_mode.get(mode_raw) if isinstance(mode_raw, int) else None
    if setpoint is not None and setpoint in values and (text := _number(values[setpoint], 1)):
        out.append(msg("temperature", text))
    if "power_mode" in values and (preset := _enum_payload(profile, "power_mode", values["power_mode"])):
        out.append(msg("preset", preset))
    if "inlet_temp" in values and (text := _number(values["inlet_temp"], 1)):
        out.append(msg("current_temperature", text))
    return out


def control_state_messages(
    profile: BoardProfile, node: str, values: Mapping[str, float | int | bool], specs: tuple[ControlSpec, ...]
) -> list[Message]:
    """State of the switch, select, number and climate controls, only for values present in `values` (spec K3).

    The state is always what the pump reported on a poll, never what was commanded. Not retained.
    """
    out: list[Message] = []
    for spec in specs:
        if spec.component == "climate":
            out += _climate_messages(profile, node, values)
            continue
        if spec.key not in values:
            continue
        value = values[spec.key]
        payload: str | None
        if spec.component == "switch":
            payload = "ON" if value else "OFF"
        elif spec.component == "select":
            payload = _enum_payload(profile, spec.key, value)
        else:
            payload = _number(value, 1)
        if payload:
            out.append(Message(topics.control_state(node, spec.key), payload, False))
    return out
