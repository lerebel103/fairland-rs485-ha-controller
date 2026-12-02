"""Discovery payloads (design 'Interfaces' and 'Topic layout'; spec P2, P4, P5, P6.1, P7.1, P9).
`build_discovery` returns `(topic, payload)` pairs; the caller publishes them retained. Settings
entities (category `config`) are included: host `text`, port and interval `number` (mode box).
Their commands are never retained; state is published by the bridge, not here.
"""

from __future__ import annotations

from typing import Any

from app.ha import topics
from app.ha.catalogue import EntitySpec, build_catalogue
from app.ha.ports import SettingsPort
from app.modbus.model import BoardProfile

EXPIRE_FACTOR = 10
HOST_PATTERN = r"^[A-Za-z0-9._:-]{1,253}$"
# setting key -> constraint fields of the discovery payload
SETTING_FIELDS: dict[str, dict[str, Any]] = {
    "gateway_host": {"min": 1, "max": 253, "pattern": HOST_PATTERN},
    "gateway_port": {"mode": "box", "min": 1, "max": 65535, "step": 1},
    "poll_interval": {"mode": "box", "min": 1, "max": 30, "step": 1},
}
ORIGIN_NAME = "Fairland RS485 HA controller"
MANUFACTURER = "Fairland"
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
    if spec.category == "diagnostic":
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


def build_discovery(
    profile: BoardProfile, node: str, version: str, interval_s: int, settings: SettingsPort
) -> list[tuple[str, dict[str, Any]]]:
    """Discovery `(topic, payload)` pairs for pump entities, diagnostics and settings of `profile`."""
    origin = {"name": ORIGIN_NAME, "sw_version": version}
    device = _device(profile, node, version)
    return [
        (topics.discovery_topic(spec.component, node, spec.key), _payload(spec, node, interval_s, origin, device))
        for spec in build_catalogue(profile)
    ]
