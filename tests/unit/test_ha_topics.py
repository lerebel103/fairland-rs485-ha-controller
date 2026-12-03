"""Topic and id builders (spec P2, design 'Topic layout')."""

from __future__ import annotations

import pytest

from app.ha import topics

NODE = "pool_heat_pump"


def test_defaults() -> None:
    assert topics.PREFIX == "fairland"
    assert topics.DEFAULT_NODE == "pool_heat_pump"
    assert topics.HA_STATUS_TOPIC == "homeassistant/status"


def test_topics_match_design_table() -> None:
    assert topics.app_availability(NODE) == "fairland/pool_heat_pump/availability"
    assert topics.pump_availability(NODE) == "fairland/pool_heat_pump/pump/availability"
    assert topics.state_topic(NODE, "sensor", "inlet_temp") == "fairland/pool_heat_pump/sensor/inlet_temp/state"
    assert topics.fault_attributes(NODE) == "fairland/pool_heat_pump/sensor/fault/attributes"
    assert topics.diagnostic_state(NODE, "uptime") == "fairland/pool_heat_pump/diagnostic/uptime/state"
    assert topics.setting_state(NODE, "gateway_host") == "fairland/pool_heat_pump/settings/gateway_host/state"
    assert topics.setting_command(NODE, "gateway_host") == "fairland/pool_heat_pump/settings/gateway_host/set"
    assert topics.control_command(NODE, "power") == "fairland/pool_heat_pump/control/power/set"
    assert topics.control_state(NODE, "power") == "fairland/pool_heat_pump/control/power/state"
    assert (
        topics.discovery_topic("sensor", NODE, "inlet_temp") == "homeassistant/sensor/pool_heat_pump_inlet_temp/config"
    )


def test_ids_stable_and_shaped() -> None:
    assert topics.unique_id(NODE, "inlet_temp") == "fairland_pool_heat_pump_inlet_temp"
    assert topics.unique_id(NODE, "inlet_temp") == topics.unique_id(NODE, "inlet_temp")
    assert topics.default_entity_id("sensor", NODE, "inlet_temp") == "sensor.pool_heat_pump_inlet_temp"
    assert topics.default_entity_id("sensor", NODE, "inlet_temp") == topics.default_entity_id(
        "sensor", NODE, "inlet_temp"
    )


@pytest.mark.parametrize("node", ["a", "pool_heat_pump", "x1_2", "a" * 32, "0"])
def test_valid_node(node: str) -> None:
    assert topics.validate_node(node) == node


@pytest.mark.parametrize(
    "node",
    ["", "a" * 33, "Pool", "pool-pump", "pool pump", "pool/pump", "pool+", "pool#", "é", "a\n", "٣"],
)
def test_invalid_node(node: str) -> None:
    with pytest.raises(ValueError):
        topics.validate_node(node)
