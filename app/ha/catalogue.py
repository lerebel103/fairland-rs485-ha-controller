"""Entity catalogue derived from a board profile (design 'Interfaces' and 'Entity catalogue').

Device class and state class per register key live in `KEY_CLASSES`. A profile register that is
neither mapped there nor in `EXCLUDED_KEYS` raises at build time, so a new register cannot be
forgotten. Nothing here defines a command topic: pump entities are read-only.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Literal

from app.modbus.model import BoardProfile, Codec, Evidence, Register, Verification

Component = Literal["sensor", "binary_sensor", "text", "number"]
StateClass = Literal["measurement", "total_increasing"]
Category = Literal["diagnostic", "config"]


@dataclass(frozen=True, slots=True)
class EntitySpec:
    key: str  # register key, or "diag_<name>" for diagnostics
    component: Component
    name: str
    unit: str | None
    device_class: str | None
    state_class: StateClass | None
    category: Category | None
    enabled_by_default: bool
    options: tuple[str, ...] | None  # enum sensors
    pump: bool  # True: pump availability applies


_M: StateClass = "measurement"
_TEMP = ("temperature", _M)

# register key -> (device class, state class)
KEY_CLASSES: dict[str, tuple[str | None, StateClass | None]] = {
    **{
        k: _TEMP
        for k in (
            "inlet_temp",
            "outlet_temp",
            "ambient_temp",
            "exhaust_temp",
            "evaporator_coil_temp",
            "suction_temp",
            "exchanger_coil_temp",
            "cooling_plate_temp",
            "target_temp_auto",
            "target_temp_heating",
            "target_temp_cooling",
            "auto_temp_min",
            "auto_temp_max",
            "heating_temp_min",
            "heating_temp_max",
            "cooling_temp_min",
            "cooling_temp_max",
        )
    },
    "compressor_freq": ("frequency", _M),
    "compressor_target_freq": ("frequency", _M),
    "compressor_current": ("current", _M),
    "pfc_voltage": ("voltage", _M),
    "supply_voltage": ("voltage", _M),
    "compressor_speed_pct": (None, _M),
    "eev_opening": (None, _M),
    "fan_speed": (None, _M),
    "compressor_restart_delay": ("duration", _M),
    "operating_mode": ("enum", None),
    "power_mode": ("enum", None),
    "power": ("power", None),
    "running": ("running", None),
    "defrosting": (None, None),
    "compressor_demand": (None, None),
    **{f"din{i}": (None, None) for i in range(1, 6)},
    **{f"out{i}": (None, None) for i in range(1, 10)},
}

# Never exposed: identity, one-shot commands and service parameters. `fault_indicator` is left
# out because `fault_active` is derived from the fault block (some boards leave the bit at 0).
EXCLUDED_KEYS: frozenset[str] = frozenset(
    {
        "unit_id",
        "forced_defrost",
        "factory_reset",
        "power_off_memory",
        "fault_indicator",
        "pump_mode",
        "pump_time",
        "defrost_interval",
        "defrost_entry_temp",
        "defrost_max_time",
        "defrost_exit_temp",
        "eev_superheat_heating",
        "eev_superheat_cooling",
    }
)

NO_FAULT = "No fault"  # the fault sensor when no fault bit is set (P6.5); "None" would read as unknown in HA

# Day-to-day pump entities (change entity-categories, maintainer 2026-12-03). Every other register
# entity is a diagnostic. The last six are only built when the profile has no control for them.
STANDARD_KEYS: frozenset[str] = frozenset(
    {
        "inlet_temp",
        "outlet_temp",
        "ambient_temp",
        "compressor_current",
        "running",
        "defrosting",
        "power",
        "operating_mode",
        "power_mode",
        "target_temp_auto",
        "target_temp_heating",
        "target_temp_cooling",
    }
)

# Registers a control can show (switch, selects, numbers, climate): their sensor would repeat it.
CONTROL_KEYS: frozenset[str] = frozenset({"power", "operating_mode", "power_mode"})


def controlled_keys(profile: BoardProfile) -> frozenset[str]:
    """Registers this profile shows through a control, so no sensor is built for them (P8.7)."""
    candidates = CONTROL_KEYS | frozenset(profile.setpoint_by_operating_mode.values())
    return frozenset(k for k in candidates if profile.has(k) and profile.may_write(k))


_NAMES = {
    "operating_mode": "Operating mode",
    "power_mode": "Power mode",
    "power": "Power",
    "running": "Running",
}


def label(text: str) -> str:
    """What Home Assistant shows for a value name, e.g. 'super silence' -> 'Super silence'.

    MQTT select options, climate presets and enum states are shown exactly as published (spec P6.2).
    """
    text = " ".join(text.replace("_", " ").split())
    return text[:1].upper() + text[1:]


_CODE_SUFFIX = re.compile(r"\s*\(AIN\d+\)$")
_DIN_OUT = re.compile(r"\b(?:DIN|OUT)(\d+)$")


def display_name(name: str) -> str:
    """An entity name without board codes: 'Water inlet temperature (AIN1)' -> 'Water inlet temperature' (P6.8)."""
    return _DIN_OUT.sub(r"\1", _CODE_SUFFIX.sub("", name))


def slug(text: str) -> str:
    """Lowercase snake_case slug, e.g. 'super silence' -> 'super_silence'."""
    return re.sub(r"[^a-z0-9]+", "_", text.lower()).strip("_")


def _register_entity(profile: BoardProfile, r: Register) -> EntitySpec:
    device_class, state_class = KEY_CLASSES[r.key]
    names = profile.value_names.get(r.key)
    options: tuple[str, ...] | None = None
    if names is not None:
        component: Component = "sensor"
        options = tuple(label(n) for n in names.values())
    elif r.codec is Codec.BOOL:
        component = "binary_sensor"
    else:
        component = "sensor"
    standard = r.key in STANDARD_KEYS
    hidden = not standard and (r.evidence is Evidence.COMMUNITY or r.key.startswith(("din", "out")))
    return EntitySpec(
        key=r.key,
        component=component,
        name=_NAMES.get(r.key, display_name(r.name)),
        unit=r.unit or None if component == "sensor" and options is None else None,
        device_class=device_class,
        state_class=state_class,
        category=None if standard else "diagnostic",
        enabled_by_default=not hidden,
        options=options,
        pump=True,
    )


def _extra(
    key: str,
    component: Component,
    name: str,
    *,
    unit: str | None = None,
    device_class: str | None = None,
    state_class: StateClass | None = None,
    category: Category | None = None,
    options: tuple[str, ...] | None = None,
    pump: bool = False,
) -> EntitySpec:
    return EntitySpec(key, component, name, unit, device_class, state_class, category, True, options, pump)


def build_catalogue(profile: BoardProfile) -> tuple[EntitySpec, ...]:
    """All entities for this profile. Raises ValueError for a register that is neither mapped nor excluded."""
    entities: list[EntitySpec] = []
    controlled = controlled_keys(profile)
    for r in profile.registers:
        if r.key in EXCLUDED_KEYS or r.key in controlled:
            continue
        if r.key not in KEY_CLASSES:
            raise ValueError(f"{profile.key}: register '{r.key}' is neither in KEY_CLASSES nor in EXCLUDED_KEYS")
        entities.append(_register_entity(profile, r))
    entities.append(
        _extra(
            "compressor_power_est",
            "sensor",
            "Compressor power (estimated)",
            unit="VA",
            device_class="apparent_power",
            state_class=_M,
            pump=True,
        )
    )
    entities.append(
        _extra(
            "fault",
            "sensor",
            "Fault",
            device_class="enum",
            options=(NO_FAULT, *(f.code for f in profile.faults.values())),
            pump=True,
        )
    )
    entities.append(_extra("fault_description", "sensor", "Fault description", pump=True))
    entities.append(_extra("fault_active", "binary_sensor", "Fault active", device_class="problem", pump=True))
    diag: Category = "diagnostic"
    entities += [
        _extra("diag_gateway_link", "binary_sensor", "Gateway link", device_class="connectivity", category=diag),
        _extra("diag_last_poll", "sensor", "Last successful poll", device_class="timestamp", category=diag),
        _extra(
            "diag_poll_duration",
            "sensor",
            "Poll duration",
            unit="s",
            device_class="duration",
            state_class=_M,
            category=diag,
        ),
        _extra("diag_failed_passes", "sensor", "Consecutive failed passes", state_class=_M, category=diag),
        _extra("diag_read_failures", "sensor", "Total read failures", state_class="total_increasing", category=diag),
        _extra("diag_decode_errors", "sensor", "Total decode errors", state_class="total_increasing", category=diag),
        _extra("diag_board", "sensor", "Board profile", category=diag),
        _extra(
            "diag_verification",
            "sensor",
            "Profile verification",
            device_class="enum",
            options=(label(Verification.VERIFIED.value), label(Verification.UNVERIFIED.value)),
            category=diag,
        ),
    ]
    cfg: Category = "config"
    entities += [
        _extra("gateway_host", "text", "Gateway host", category=cfg),
        _extra("gateway_port", "number", "Gateway port", category=cfg),
        _extra("poll_interval", "number", "Poll interval", unit="s", category=cfg),
        _extra("modbus_timeout", "number", "Modbus timeout", unit="s", category=cfg),
        _extra("modbus_retries", "number", "Modbus retries", category=cfg),
    ]
    return tuple(entities)
