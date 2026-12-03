"""Control entities for a board profile: which keys Home Assistant may command (spec K1).

A control exists only for a key where `profile.may_write(key)` is true, so an unverified profile
has none. This module imports no codec, client or `write_*`; commands leave through `CommandPort`.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Mapping
from dataclasses import dataclass
from decimal import Decimal
from typing import Literal

from app.ha import topics
from app.ha.catalogue import slug
from app.ha.keys import Keys
from app.ha.ports import CommandPort, CommandRejectedError
from app.ha.state import HVAC_MODES, Message, control_state_messages
from app.log_throttle import LogThrottle, safe_text
from app.modbus.model import BoardProfile, Codec, Register

log = logging.getLogger(__name__)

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
    built = {s.key: s for s in specs}
    if {"power", "operating_mode", "power_mode", *setpoint_keys} <= built.keys():
        numbers = [built[k] for k in setpoint_keys]
        low = min(n.minimum for n in numbers if n.minimum is not None)
        high = max(n.maximum for n in numbers if n.maximum is not None)
        step = max(n.step for n in numbers if n.step is not None)
        options = built["power_mode"].options  # the presets
        specs.append(ControlSpec(CLIMATE_KEY, "climate", _NAMES[CLIMATE_KEY], options, low, high, step, "°C"))
    return tuple(specs)


def climate_topic_key(field: str) -> str:
    """The `key` passed to `topics.control_command` / `control_state` for a climate field."""
    return f"{CLIMATE_KEY}/{field}"


CLIMATE_COMMAND_FIELDS = ("mode", "temperature", "preset")


_DECIMAL = re.compile(r"[0-9]{1,4}(\.[0-9]{1,3})?")


class _InvalidError(ValueError):
    """The payload is not valid for the entity."""


def _decode(payload: bytes) -> str:
    try:
        return payload.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise _InvalidError("not UTF-8") from exc


class ControlHandler:
    """Validates control commands and hands accepted ones to the `CommandPort` (spec K2 to K4).

    Never raises for a bad command. State comes only from `observe`, which the bridge calls with
    each poll; a rejected command republishes that state and an accepted one publishes nothing.
    """

    def __init__(
        self, profile: BoardProfile, node: str, commands: CommandPort, *, throttle: LogThrottle | None = None
    ) -> None:
        self._profile = profile
        self._node = node
        self._commands = commands
        self._throttle = throttle or LogThrottle(log)
        built = {s.key: s for s in build_controls(profile)}
        self._specs = {k: s for k, s in built.items() if s.component != "climate"}
        self._climate = built.get(CLIMATE_KEY)
        # topic -> (spec the echo comes from, climate field or None)
        self._by_topic: dict[str, tuple[ControlSpec, str | None]] = {
            topics.control_command(node, key): (spec, None) for key, spec in self._specs.items()
        }
        if self._climate is not None:
            for field in CLIMATE_COMMAND_FIELDS:
                self._by_topic[topics.control_command(node, climate_topic_key(field))] = (self._climate, field)
        self._values: dict[str, float | int | bool] = {}
        self._online = False

    @property
    def command_topics(self) -> tuple[str, ...]:
        return tuple(sorted(self._by_topic))

    def observe(self, values: Mapping[str, float | int | bool], online: bool) -> None:
        """Remember the latest value of each key and whether the pump answers."""
        self._values.update(values)
        self._online = online

    def _echo(self, spec: ControlSpec) -> list[Message]:
        return control_state_messages(self._profile, self._node, self._values, (spec,))

    def handle(self, topic: str, payload: bytes, retain: bool) -> list[Message]:
        found = self._by_topic.get(topic)
        if found is None:
            self._throttle.warning(Keys.CONTROL_UNKNOWN, "command on a topic that is not a control ignored")
            return []
        spec, field = found
        if retain:
            self._throttle.warning(Keys.CONTROL_STALE, "retained control command for %s ignored", spec.key)
            return self._echo(spec)
        try:
            if not self._online:
                raise _InvalidError("the pump is offline")
            writes = self._plan(spec, field, _decode(payload))
            for key, _ in writes:
                if not self._profile.may_write(key):  # second gate; the client checks again
                    raise _InvalidError("the profile does not allow writing this key")
        except _InvalidError as exc:
            self._throttle.warning(
                Keys.CONTROL_INVALID,
                "rejected %s command (%s): %s",
                spec.key,
                exc,
                safe_text(payload.decode("utf-8", errors="replace")),
            )
            return self._echo(spec)
        try:
            for key, value in writes:
                self._commands.enqueue(key, value)
        except CommandRejectedError:
            self._throttle.warning(Keys.CONTROL_QUEUE_FULL, "command queue is full; %s command dropped", spec.key)
            return self._echo(spec)
        return []

    def _plan(self, spec: ControlSpec, field: str | None, text: str) -> list[tuple[str, bool | int | float]]:
        """The writes, in order, that this command means. Raises `_InvalidError` for a bad one."""
        if field is None:
            return [(spec.key, self._parse(spec, text))]
        if field == "preset":
            return [("power_mode", self._parse(self._specs["power_mode"], text))]
        if field == "temperature":
            mode = self._values.get("operating_mode")
            key = self._profile.setpoint_by_operating_mode.get(mode) if isinstance(mode, int) else None
            if key is None or key not in self._specs:
                raise _InvalidError("the operating mode is not known")
            return [(key, self._number(self._specs[key], text))]
        # mode: the pump only takes writes while it runs, so power goes first (K5.3)
        if text == "off":
            return [("power", False)]
        wanted = next(
            (
                raw
                for raw, name in self._profile.value_names["operating_mode"].items()
                if HVAC_MODES.get(slug(name)) == text
            ),
            None,
        )
        if wanted is None:
            raise _InvalidError("not an hvac mode")
        writes: list[tuple[str, bool | int | float]] = []
        if self._values.get("power") is not True:
            writes.append(("power", True))
        writes.append(("operating_mode", wanted))
        return writes

    def _parse(self, spec: ControlSpec, text: str) -> bool | int | float:
        if spec.component == "switch":
            if text not in ("ON", "OFF"):
                raise _InvalidError("expected ON or OFF")
            return text == "ON"
        if spec.component == "select":
            names = self._profile.value_names[spec.key]
            for raw, name in names.items():
                if text == slug(name):
                    return raw
            raise _InvalidError("not one of the options")
        return self._number(spec, text)

    @staticmethod
    def _number(spec: ControlSpec, text: str) -> float:
        if _DECIMAL.fullmatch(text) is None or spec.minimum is None or spec.maximum is None or not spec.step:
            raise _InvalidError("not a plain decimal")
        value = Decimal(text)
        low, high, step = Decimal(str(spec.minimum)), Decimal(str(spec.maximum)), Decimal(str(spec.step))
        if not low <= value <= high:
            raise _InvalidError("out of range")
        steps = (value - low) / step
        if steps != steps.to_integral_value():
            raise _InvalidError("off the step")
        return float(value)
