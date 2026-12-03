"""Control entities for a board profile: which keys Home Assistant may command (spec K1).

A control exists only for a key where `profile.may_write(key)` is true, so an unverified profile
has none. This module imports no codec, client or `write_*`; commands leave through `CommandPort`.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from app.ha.catalogue import slug
from app.modbus.model import BoardProfile, Codec, Register

ControlComponent = Literal["switch", "select", "number", "climate"]

CLIMATE_KEY = "climate"
_NAMES = {"power": "Power", "operating_mode": "Operating mode", "power_mode": "Power mode", CLIMATE_KEY: "Heat pump"}
_SCALE = {Codec.TEMP_TYPE1: 0.5, Codec.TEMP_TYPE2: 0.5, Codec.DECI: 0.1, Codec.RAW: 1.0}


@dataclass(frozen=True, slots=True)
class ControlSpec:
    key: str  # register key, or "climate"
    component: ControlComponent
    name: str
    options: tuple[str, ...] | None  # slugs, select only
    minimum: float | None
    maximum: float | None
    step: float | None
    unit: str | None


def _degrees(register: Register, raw: int) -> float:
    if register.codec is Codec.TEMP_TYPE1:
        return (raw - 60) / 2
    return raw * _SCALE[register.codec]


def _number(register: Register) -> ControlSpec | None:
    if register.raw_min is None or register.raw_max is None or register.codec not in _SCALE:
        return None
    return ControlSpec(
        key=register.key,
        component="number",
        name=register.name,
        options=None,
        minimum=_degrees(register, register.raw_min),
        maximum=_degrees(register, register.raw_max),
        step=register.raw_step * _SCALE[register.codec],
        unit=register.unit or None,
    )


def build_controls(profile: BoardProfile) -> tuple[ControlSpec, ...]:
    """The control entities this profile allows; `()` while it is unverified."""
    specs: list[ControlSpec] = []
    if profile.has("power") and profile.may_write("power"):
        specs.append(ControlSpec("power", "switch", _NAMES["power"], None, None, None, None, None))
    for key in ("operating_mode", "power_mode"):
        names = profile.value_names.get(key)
        if names is not None and profile.has(key) and profile.may_write(key):
            options = tuple(slug(n) for n in names.values())
            specs.append(ControlSpec(key, "select", _NAMES[key], options, None, None, None, None))
    setpoint_keys = tuple(dict.fromkeys(profile.setpoint_by_operating_mode.values()))
    for key in setpoint_keys:
        if profile.has(key) and profile.may_write(key) and (number := _number(profile.register(key))) is not None:
            specs.append(number)
    built = {s.key for s in specs}
    if {"power", "operating_mode", "power_mode", *setpoint_keys} <= built:
        specs.append(ControlSpec(CLIMATE_KEY, "climate", _NAMES[CLIMATE_KEY], None, None, None, None, None))
    return tuple(specs)
