"""Discovery payloads (design 'Interfaces' and 'Topic layout'; spec P2, P4, P5, P6.1, P7.1, P9).
`build_discovery` returns `(topic, payload)` pairs; the caller publishes them retained. Settings
entities (category `config`) are included: host `text`, port and interval `number` (mode box).
Their commands are never retained; state is published by the bridge, not here.
"""

from __future__ import annotations

from typing import Any

from app.ha import topics
from app.ha.catalogue import EntitySpec, build_catalogue, controlled_keys
from app.ha.controls import CLIMATE_KEY, ControlSpec, build_controls, climate_topic_key
from app.ha.ports import SettingsPort
from app.modbus.model import BoardProfile, Codec

EXPIRE_FACTOR = 10
HOST_PATTERN = r"^[A-Za-z0-9._:-]{1,253}$"
# setting key -> constraint fields of the discovery payload
SETTING_FIELDS: dict[str, dict[str, Any]] = {
    "gateway_host": {"min": 1, "max": 253, "pattern": HOST_PATTERN},
    "gateway_port": {"mode": "box", "min": 1, "max": 65535, "step": 1},
    "poll_interval": {"mode": "box", "min": 1, "max": 30, "step": 1},
    "modbus_timeout": {"mode": "box", "min": 0.2, "max": 30, "step": 0.1},
    "modbus_retries": {"mode": "box", "min": 0, "max": 5, "step": 1},
}
ORIGIN_NAME = "Fairland RS485 HA controller"
MANUFACTURER = "LeRebel103"  # who makes this software (the pump is built by Fairland; see the model)
SUPPORT_URL = "https://github.com/lerebel103/fairland-rs485-ha-controller"
DEVICE_NAME = "Pool heat pump"


def _device(profile: BoardProfile, node: str, version: str) -> dict[str, Any]:
    return {
        "identifiers": [f"{topics.PREFIX}_{node}"],
        "name": DEVICE_NAME,
        "manufacturer": MANUFACTURER,
        "model": profile.name,
        "sw_version": version,
    }


def _state_topic(node: str, spec: EntitySpec) -> str:
    if spec.category == "diagnostic" and not spec.pump:  # the app's own diagnostics; pump readings keep their topic
        return topics.diagnostic_state(node, spec.key.removeprefix("diag_"))
    return topics.state_topic(node, spec.component, spec.key)


def _payload(
    spec: EntitySpec, node: str, interval_s: int, origin: dict[str, str], device: dict[str, Any]
) -> dict[str, Any]:
    p: dict[str, Any] = {
        "name": spec.name,
        "unique_id": topics.unique_id(node, spec.key),
        "default_entity_id": topics.default_entity_id(spec.component, node, spec.key),
        "state_topic": _state_topic(node, spec),
        "origin": origin,
        "device": device,
    }
    availability = [{"topic": topics.app_availability(node)}]
    if spec.pump and spec.category != "config":
        availability.append({"topic": topics.pump_availability(node)})
    p["availability"] = availability
    p["availability_mode"] = "all"
    if spec.component == "binary_sensor":
        p["payload_on"] = "ON"
        p["payload_off"] = "OFF"
    if spec.unit is not None:
        p["unit_of_measurement"] = spec.unit
    if spec.device_class is not None:
        p["device_class"] = spec.device_class
    if spec.state_class is not None:
        p["state_class"] = spec.state_class
    if spec.category is not None:
        p["entity_category"] = spec.category
    if not spec.enabled_by_default:
        p["enabled_by_default"] = False
    if spec.options is not None:
        p["options"] = list(spec.options)
    if spec.component in ("sensor", "binary_sensor") and spec.pump:
        p["expire_after"] = EXPIRE_FACTOR * interval_s
    if spec.category == "config":
        p["state_topic"] = topics.setting_state(node, spec.key)
        p["command_topic"] = topics.setting_command(node, spec.key)
        p.update(SETTING_FIELDS[spec.key])
    if spec.key == "fault":
        p["json_attributes_topic"] = topics.fault_attributes(node)
    return p


def control_entity_key(spec: ControlSpec) -> str:
    """Key for unique id, entity id and discovery topic. Prefixed so it never collides with a read-only sensor."""
    return spec.key if spec.component == "climate" else f"control_{spec.key}"


def _climate_payload(spec: ControlSpec, node: str, p: dict[str, Any], profile: BoardProfile) -> None:
    """Climate fields (spec K5). Min and max cover every setpoint; the handler checks the active one."""

    def command(field: str) -> str:
        return topics.control_command(node, climate_topic_key(field))

    def state(field: str) -> str:
        return topics.control_state(node, climate_topic_key(field))

    p["modes"] = ["off", "auto", "heat", "cool"]
    p["mode_command_topic"] = command("mode")
    p["mode_state_topic"] = state("mode")
    p["temperature_command_topic"] = command("temperature")
    p["temperature_state_topic"] = state("temperature")
    p["preset_modes"] = list(spec.options or ())
    p["preset_mode_command_topic"] = command("preset")
    p["preset_mode_state_topic"] = state("preset")
    if profile.has("inlet_temp"):
        p["current_temperature_topic"] = state("current_temperature")
    p["temperature_unit"] = "C"
    p["min_temp"] = spec.minimum
    p["max_temp"] = spec.maximum
    p["temp_step"] = spec.step


def _control_payload(
    spec: ControlSpec, node: str, origin: dict[str, str], device: dict[str, Any], profile: BoardProfile
) -> dict[str, Any]:
    entity = control_entity_key(spec)
    p: dict[str, Any] = {
        "name": spec.name,
        "unique_id": topics.unique_id(node, entity),
        "default_entity_id": topics.default_entity_id(spec.component, node, entity),
        "origin": origin,
        "device": device,
        "availability": [{"topic": topics.app_availability(node)}, {"topic": topics.pump_availability(node)}],
        "availability_mode": "all",
    }
    if spec.component == "climate":
        _climate_payload(spec, node, p, profile)
        return p
    p["state_topic"] = topics.control_state(node, spec.key)
    p["command_topic"] = topics.control_command(node, spec.key)
    if spec.component == "switch":
        p["payload_on"] = "ON"
        p["payload_off"] = "OFF"
    elif spec.component == "select":
        p["options"] = list(spec.options or ())
    elif spec.component == "number":
        p["mode"] = "box"
        p["min"] = spec.minimum
        p["max"] = spec.maximum
        p["step"] = spec.step
        if spec.unit is not None:
            p["unit_of_measurement"] = spec.unit
    return p


# Entities an earlier version published and this one does not: their retained discovery is cleared.
RETIRED_ENTITIES: tuple[tuple[str, str], ...] = (("sensor", "diag_app_version"),)


def retired_discovery_topics(node: str) -> list[str]:
    """Discovery topics of entities no longer published, to be cleared (P9.5)."""
    return [topics.discovery_topic(component, node, key) for component, key in RETIRED_ENTITIES]


def superseded_discovery_topics(profile: BoardProfile, node: str) -> list[str]:
    """Discovery topics of the sensors a control replaces on this profile, to be cleared (P8.7)."""
    out = []
    for key in sorted(controlled_keys(profile)):
        component = "binary_sensor" if profile.register(key).codec is Codec.BOOL else "sensor"
        out.append(topics.discovery_topic(component, node, key))
    return out


def control_discovery_topics(profile: BoardProfile, node: str) -> list[str]:
    """Discovery topics of every control this profile could ever have, allowed or not (to clear them)."""
    specs = [
        ControlSpec("power", "switch", "", None, None, None, None, None),
        *(ControlSpec(k, "select", "", (), None, None, None, None) for k in ("operating_mode", "power_mode")),
        *(
            ControlSpec(k, "number", "", None, None, None, None, None)
            for k in dict.fromkeys(profile.setpoint_by_operating_mode.values())
        ),
        ControlSpec(CLIMATE_KEY, "climate", "", None, None, None, None, None),
    ]
    return [topics.discovery_topic(s.component, node, control_entity_key(s)) for s in specs]


def build_discovery(
    profile: BoardProfile, node: str, version: str, interval_s: int, settings: SettingsPort
) -> list[tuple[str, dict[str, Any]]]:
    """Discovery `(topic, payload)` pairs for pump entities, diagnostics, settings and allowed controls of `profile`."""
    origin = {"name": ORIGIN_NAME, "sw_version": version, "support_url": SUPPORT_URL}
    device = _device(profile, node, version)
    entries = [
        (topics.discovery_topic(spec.component, node, spec.key), _payload(spec, node, interval_s, origin, device))
        for spec in build_catalogue(profile)
    ]
    entries += [
        (
            topics.discovery_topic(spec.component, node, control_entity_key(spec)),
            _control_payload(spec, node, origin, device, profile),
        )
        for spec in build_controls(profile)
    ]
    return entries
