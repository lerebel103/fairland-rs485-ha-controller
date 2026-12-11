"""Discovery payloads for sensors, binary sensors and diagnostics (spec P2, P4, P5, P6.1, P7.1, P9)."""

from __future__ import annotations

import json
import re
from dataclasses import replace

import pytest

from app.ha import topics
from app.ha.catalogue import build_catalogue
from app.ha.controls import build_controls
from app.ha.discovery import build_discovery, control_discovery_topics, superseded_discovery_topics
from app.modbus.boards import PROFILES
from app.modbus.boards.mwh366 import PROFILE as MWH366
from app.modbus.model import Verification
from tests.unit.fakes import FakeSettings

NODE = "pool_heat_pump"
INTERVAL = 7
VERSION = "9.8.7"


def build(profile=MWH366, node=NODE, interval=INTERVAL):
    return build_discovery(profile, node, VERSION, interval, FakeSettings())


def by_key(profile=MWH366) -> dict[str, tuple[str, dict]]:
    out = {}
    for topic, payload in build(profile):
        key = payload["unique_id"].removeprefix(f"fairland_{NODE}_")
        out[key] = (topic, payload)
    return out


@pytest.fixture(scope="module")
def entries():
    return by_key()


def test_one_payload_per_entity_on_discovery_topic(entries):
    specs = list(build_catalogue(MWH366))
    controls = {c.key if c.component == "climate" else f"control_{c.key}" for c in build_controls(MWH366)}
    assert set(entries) == {s.key for s in specs} | controls
    for spec in specs:
        topic, _ = entries[spec.key]
        assert topic == topics.discovery_topic(spec.component, NODE, spec.key)


@pytest.mark.parametrize("profile", PROFILES.values(), ids=list(PROFILES))
def test_common_fields_and_no_object_id(profile):
    result = build(profile)
    assert result
    devices = []
    for _, p in result:
        assert "object_id" not in p
        assert p["unique_id"].startswith(f"fairland_{NODE}_")
        component, _, entity = p["default_entity_id"].partition(".")
        assert component in ("sensor", "binary_sensor", "text", "number", "switch", "select", "climate")
        assert entity == p["unique_id"].removeprefix("fairland_")
        assert p["origin"]["name"]
        assert p["origin"]["sw_version"] == VERSION
        assert p["name"]
        assert p["state_topic"] if component != "climate" else p["mode_state_topic"]
        devices.append(p["device"])
        json.dumps(p)  # serialisable
    assert all(d == devices[0] for d in devices)


def test_payloads_are_stable_across_calls():
    assert build() == build()


def test_unique_ids_are_unique():
    ids = [p["unique_id"] for _, p in build()]
    assert len(ids) == len(set(ids))


def test_device_block_carries_profile_label_and_app_version(entries):
    device = entries["inlet_temp"][1]["device"]
    assert device["model"] == MWH366.name
    assert device["sw_version"] == VERSION
    assert device["identifiers"] == [f"fairland_{NODE}"]
    assert device["name"]
    assert device["manufacturer"]
    assert set(device) == {"identifiers", "name", "manufacturer", "model", "sw_version"}


def test_node_changes_ids_and_topics():
    out = by_key_for_node("other_node")
    topic, payload = out["inlet_temp"]
    assert topic == "homeassistant/sensor/other_node_inlet_temp/config"
    assert payload["unique_id"] == "fairland_other_node_inlet_temp"
    assert payload["state_topic"] == "fairland/other_node/sensor/inlet_temp/state"


def by_key_for_node(node):
    return {p["unique_id"].removeprefix(f"fairland_{node}_"): (t, p) for t, p in build(node=node)}


def test_pump_entities_list_both_topics_with_mode_all(entries):
    pump_keys = {s.key for s in build_catalogue(MWH366) if s.pump}
    assert pump_keys
    for key in pump_keys:
        p = entries[key][1]
        assert p["availability"] == [
            {"topic": topics.app_availability(NODE)},
            {"topic": topics.pump_availability(NODE)},
        ]
        assert p["availability_mode"] == "all"


def test_diagnostics_list_only_app_topic(entries):
    diag = [s for s in build_catalogue(MWH366) if s.category == "diagnostic" and not s.pump]
    assert len(diag) == 8
    for spec in diag:
        p = entries[spec.key][1]
        assert p["availability"] == [{"topic": topics.app_availability(NODE)}]
        assert p["availability_mode"] == "all"
        assert p["entity_category"] == "diagnostic"
        assert p["state_topic"] == topics.diagnostic_state(NODE, spec.key.removeprefix("diag_"))


def test_expire_after_on_pump_sensors_and_binary_sensors_only(entries):
    for spec in build_catalogue(MWH366):
        p = entries[spec.key][1]
        if spec.component in ("sensor", "binary_sensor") and spec.pump:
            assert p["expire_after"] == 10 * INTERVAL, spec.key
        else:
            assert "expire_after" not in p, spec.key


def test_expire_after_follows_interval():
    out = by_key_for_node(NODE)
    new = {p["unique_id"].removeprefix(f"fairland_{NODE}_"): p for _, p in build(interval=1)}
    assert new["inlet_temp"]["expire_after"] == 10
    assert out["inlet_temp"][1]["expire_after"] == 70


def test_numeric_sensor_schema(entries):
    p = entries["inlet_temp"][1]
    assert (p["device_class"], p["unit_of_measurement"], p["state_class"]) == ("temperature", "°C", "measurement")
    p = entries["fan_speed"][1]
    assert p["unit_of_measurement"] == "RPM" and p["state_class"] == "measurement"
    assert "device_class" not in p
    p = entries["compressor_speed_pct"][1]
    assert p["unit_of_measurement"] == "%" and "device_class" not in p


def test_compressor_power_estimate(entries):
    p = entries["compressor_power_est"][1]
    assert "estimated" in p["name"]
    assert (p["device_class"], p["unit_of_measurement"], p["state_class"]) == ("apparent_power", "VA", "measurement")


def test_absent_optional_fields_are_omitted(entries):
    p = entries["defrosting"][1]
    assert p["expire_after"] == 10 * INTERVAL  # a stale on/off state must not look current
    for k in ("device_class", "unit_of_measurement", "state_class", "options", "entity_category"):
        assert k not in p


def test_enum_sensors_carry_options():
    unverified = replace(MWH366, verification=Verification.UNVERIFIED)  # keeps the mode sensors
    entries = by_key(unverified)
    spec = {s.key: s for s in build_catalogue(unverified)}
    for key in ("operating_mode", "power_mode", "fault", "diag_verification"):
        p = entries[key][1]
        assert p["device_class"] == "enum"
        assert p["options"] == list(spec[key].options)
    assert entries["fault"][1]["options"][0] == "No fault"
    assert entries["diag_verification"][1]["options"] == ["Verified", "Unverified"]


def test_fault_sensor_has_attributes_topic(entries):
    p = entries["fault"][1]
    assert p["json_attributes_topic"] == topics.fault_attributes(NODE)
    others = [k for k, (_, q) in entries.items() if k != "fault" and "json_attributes_topic" in q]
    assert others == []


def test_binary_sensors():
    entries = by_key(replace(MWH366, verification=Verification.UNVERIFIED))  # keeps the power sensor
    for key in ("power", "running", "defrosting", "compressor_demand", "fault_active", "diag_gateway_link"):
        topic, p = entries[key]
        assert topic.startswith("homeassistant/binary_sensor/")
        assert p["payload_on"] == "ON" and p["payload_off"] == "OFF"
    assert entries["power"][1]["device_class"] == "power"
    assert entries["running"][1]["device_class"] == "running"
    assert "device_class" not in entries["defrosting"][1]
    assert "device_class" not in entries["compressor_demand"][1]
    assert entries["fault_active"][1]["device_class"] == "problem"
    assert entries["diag_gateway_link"][1]["device_class"] == "connectivity"
    assert entries["power"][1]["state_topic"] == topics.state_topic(NODE, "binary_sensor", "power")


def test_sensors_have_no_on_off_payloads(entries):
    assert "payload_on" not in entries["inlet_temp"][1]


def test_diagnostic_schemas(entries):
    p = entries["diag_last_poll"][1]
    assert p["device_class"] == "timestamp"
    p = entries["diag_poll_duration"][1]
    assert (p["device_class"], p["unit_of_measurement"], p["state_class"]) == ("duration", "s", "measurement")
    assert entries["diag_failed_passes"][1]["state_class"] == "measurement"
    assert entries["diag_read_failures"][1]["state_class"] == "total_increasing"
    assert entries["diag_decode_errors"][1]["state_class"] == "total_increasing"
    assert "device_class" not in entries["diag_board"][1]


def test_disabled_entities_flagged(entries):
    spec = {s.key: s for s in build_catalogue(MWH366)}
    disabled = [k for k, s in spec.items() if not s.enabled_by_default]
    assert disabled
    for key, (_, p) in entries.items():
        if key in disabled:
            assert p["enabled_by_default"] is False
        else:
            assert "enabled_by_default" not in p


SETTINGS = ("gateway_host", "gateway_port", "poll_interval", "modbus_timeout", "modbus_retries")


def test_settings_entities_topics_and_availability(entries):
    for key in SETTINGS:
        topic, p = entries[key]
        component = p["default_entity_id"].partition(".")[0]
        assert topic == topics.discovery_topic(component, NODE, key)
        assert p["command_topic"] == topics.setting_command(NODE, key)
        assert p["state_topic"] == topics.setting_state(NODE, key)
        assert p["entity_category"] == "config"
        assert p["availability"] == [{"topic": topics.app_availability(NODE)}]
        assert p.get("availability_mode", "all") == "all"
        assert not p.get("retain", False)
        assert "expire_after" not in p
        assert "enabled_by_default" not in p


def test_settings_host_text_constraints(entries):
    p = entries["gateway_host"][1]
    assert p["default_entity_id"].startswith("text.")
    assert (p["min"], p["max"]) == (1, 253)
    assert p["pattern"] == r"^[A-Za-z0-9._:-]{1,253}$"
    assert "mode" not in p or p["mode"] == "text"
    rx = re.compile(p["pattern"])
    assert rx.fullmatch("192.168.1.5") and rx.fullmatch("gw-1.local") and rx.fullmatch("fe80::1")
    for bad in ("", "a b", "a/b", "a;b", "x" * 254):
        assert not rx.fullmatch(bad)


def test_settings_numbers_are_boxes_with_bounds(entries):
    port = entries["gateway_port"][1]
    assert port["default_entity_id"].startswith("number.")
    assert (port["mode"], port["min"], port["max"], port["step"]) == ("box", 1, 65535, 1)
    assert "unit_of_measurement" not in port
    interval = entries["poll_interval"][1]
    assert (interval["mode"], interval["min"], interval["max"], interval["step"]) == ("box", 1, 30, 1)
    assert interval["unit_of_measurement"] == "s"
    assert all(p.get("mode") != "slider" for _, p in build())


def test_no_payload_exposes_broker_credentials():
    for profile in PROFILES.values():
        text = json.dumps(build(profile)).lower()
        for word in ("broker", "username", "password"):
            assert word not in text, word


CONTROLS = ("power", "operating_mode", "power_mode", "target_temp_auto", "target_temp_heating", "target_temp_cooling")


def test_control_entities_use_control_topics_and_both_availability_topics(entries):
    for key in CONTROLS:
        topic, p = entries[f"control_{key}"]
        component = p["default_entity_id"].partition(".")[0]
        assert topic == topics.discovery_topic(component, NODE, f"control_{key}")
        assert p["command_topic"] == topics.control_command(NODE, key)
        assert p["state_topic"] == topics.control_state(NODE, key)
        assert p["availability"] == [
            {"topic": topics.app_availability(NODE)},
            {"topic": topics.pump_availability(NODE)},
        ]
        assert p["availability_mode"] == "all"
        assert "retain" not in p
        assert "expire_after" not in p


def test_control_components_and_constraints(entries):
    assert entries["control_power"][1]["default_entity_id"].startswith("switch.")
    assert (entries["control_power"][1]["payload_on"], entries["control_power"][1]["payload_off"]) == ("ON", "OFF")
    assert entries["control_power_mode"][1]["options"] == ["Smart", "Silence", "Super silence", "Turbo"]
    assert entries["control_operating_mode"][1]["options"] == ["Auto", "Heating", "Cooling"]
    heating = entries["control_target_temp_heating"][1]
    assert heating["default_entity_id"].startswith("number.")
    assert (heating["mode"], heating["min"], heating["max"], heating["step"]) == ("box", 18.0, 40.0, 1.0)
    assert heating["unit_of_measurement"] == "°C"


def test_no_control_is_discovered_for_an_unverified_profile():
    result = build(replace(MWH366, verification=Verification.UNVERIFIED))
    assert not [
        p
        for _, p in result
        if "command_topic" in p and p["command_topic"].startswith("fairland/pool_heat_pump/control/")
    ]
    assert not [t for t, _ in result if "_control_" in t]


def test_control_discovery_topics_cover_every_possible_control():
    found = set(control_discovery_topics(MWH366, NODE))
    discovered = {t for t, _ in build() if "_control_" in t}
    assert discovered <= found
    assert f"homeassistant/climate/{NODE}_climate/config" in found
    assert len(found) == 7


def test_climate_discovery_maps_the_registers():
    topic, p = by_key()["climate"]
    assert topic == f"homeassistant/climate/{NODE}_climate/config"
    base = f"fairland/{NODE}/control/climate"
    assert p["modes"] == ["off", "auto", "heat", "cool"]
    assert p["preset_modes"] == ["Smart", "Silence", "Super silence", "Turbo"]
    assert p["mode_command_topic"] == f"{base}/mode/set" and p["mode_state_topic"] == f"{base}/mode/state"
    assert p["temperature_command_topic"] == f"{base}/temperature/set"
    assert p["temperature_state_topic"] == f"{base}/temperature/state"
    assert p["preset_mode_command_topic"] == f"{base}/preset/set"
    assert p["preset_mode_state_topic"] == f"{base}/preset/state"
    assert p["current_temperature_topic"] == f"{base}/current_temperature/state"
    assert (p["min_temp"], p["max_temp"], p["temp_step"], p["temperature_unit"]) == (12.0, 40.0, 1.0, "C")
    assert p["availability_mode"] == "all" and len(p["availability"]) == 2
    assert "retain" not in p
    assert "command_topic" not in p and "state_topic" not in p


def test_climate_without_an_inlet_temperature_register_has_no_current_temperature():
    registers = tuple(r for r in MWH366.registers if r.key != "inlet_temp")
    p = by_key(replace(MWH366, registers=registers))["climate"][1]
    assert "current_temperature_topic" not in p


def test_no_climate_for_an_unverified_profile():
    assert "climate" not in by_key(replace(MWH366, verification=Verification.UNVERIFIED))


# ---- entity-categories (P8.6, P8.7) ---------------------------------------------------------

DUPLICATE_TOPICS = [
    f"homeassistant/binary_sensor/{NODE}_power/config",
    *(
        f"homeassistant/sensor/{NODE}_{k}/config"
        for k in ("operating_mode", "power_mode", "target_temp_auto", "target_temp_heating", "target_temp_cooling")
    ),
]


def test_superseded_sensor_topics_on_a_writable_profile():
    """P8.7: the discovery topics a control replaces, to be cleared."""
    assert sorted(superseded_discovery_topics(MWH366, NODE)) == sorted(DUPLICATE_TOPICS)
    published = {t for t, _ in build(MWH366)}
    assert not published & set(DUPLICATE_TOPICS)


def test_no_superseded_topics_without_controls():
    unverified = replace(MWH366, verification=Verification.UNVERIFIED)
    assert superseded_discovery_topics(unverified, NODE) == []
    assert set(DUPLICATE_TOPICS) <= {t for t, _ in build(unverified)}


def test_diagnostic_pump_sensors_keep_pump_availability(entries):
    p = entries["exhaust_temp"][1]
    assert p["entity_category"] == "diagnostic"
    assert {"topic": topics.pump_availability(NODE)} in p["availability"]
    assert p["state_topic"] == topics.state_topic(NODE, "sensor", "exhaust_temp")  # where state.py publishes it


# ---- friendly-labels (P6.2, P6.8, P6.9) -------------------------------------------------------

FAULT_CODE = re.compile(r"[EPF][0-9A-Za-z]")


@pytest.mark.parametrize(
    "profile",
    [MWH366, replace(MWH366, verification=Verification.UNVERIFIED), PROFILES["mwh298"]],
    ids=["mwh366", "mwh366-unverified", "mwh298"],
)
def test_every_shown_string_reads_as_text(profile):
    for topic, p in build(profile):
        name = p.get("name") or ""
        assert "_" not in name, (topic, name)
        assert not re.search(r"\(AIN\d+\)|\bDIN\d|\bOUT\d", name), (topic, name)
        for option in [*p.get("options", []), *p.get("preset_modes", [])]:
            if FAULT_CODE.fullmatch(option):
                continue  # fault codes stay as the pump's display writes them
            assert "_" not in option and option[:1].isupper(), (topic, option)
        if "modes" in p:
            assert p["modes"] == ["off", "auto", "heat", "cool"]  # Home Assistant translates these


def test_names_lose_their_board_codes():
    unverified = replace(MWH366, verification=Verification.UNVERIFIED)
    names = {s.key: s.name for s in build_catalogue(unverified)}
    assert names["inlet_temp"] == "Water inlet temperature"
    assert names["evaporator_coil_temp"] == "Outer coil temperature, evaporator"
    assert names["din1"] == "Digital input 1"
    assert names["out9"] == "Output 9"


# ---- device identity (P9.1, P9.4, P9.5) -------------------------------------------------------


def test_the_app_version_is_not_a_sensor_but_the_device_software_version(entries):
    """P9.1, P9.4: the version shows on the device page, not as a diagnostic entity."""
    assert "diag_app_version" not in entries
    p = entries["inlet_temp"][1]
    assert p["device"]["sw_version"] == VERSION
    assert p["origin"]["sw_version"] == VERSION


def test_the_device_and_origin_name_the_software_owner(entries):
    """P9.4: LeRebel103 makes this software; the board model comes from the profile."""
    p = entries["inlet_temp"][1]
    assert p["device"]["manufacturer"] == "LeRebel103"
    assert p["device"]["model"] == MWH366.name
    assert p["origin"]["support_url"] == "https://github.com/lerebel103/fairland-rs485-ha-controller"


def test_retired_entities_are_cleared():
    """P9.5: the app version sensor an earlier version published."""
    from app.ha.discovery import retired_discovery_topics

    assert retired_discovery_topics(NODE) == [f"homeassistant/sensor/{NODE}_diag_app_version/config"]
    assert not set(retired_discovery_topics(NODE)) & {t for t, _ in build(MWH366)}


def test_timeout_and_retries_boxes_have_their_bounds(entries):
    """S1.1, S1.3"""
    timeout = entries["modbus_timeout"][1]
    assert (timeout["mode"], timeout["min"], timeout["max"], timeout["step"]) == ("box", 0.2, 30, 0.1)
    assert timeout["unit_of_measurement"] == "s" and timeout["name"] == "Modbus timeout"
    retries = entries["modbus_retries"][1]
    assert (retries["mode"], retries["min"], retries["max"], retries["step"]) == ("box", 0, 5, 1)
    assert "unit_of_measurement" not in retries and retries["name"] == "Modbus retries"
    for p in (timeout, retries):
        assert p["default_entity_id"].startswith("number.") and p["entity_category"] == "config"


def test_timeout_and_retries_are_present_for_every_board_profile():
    """S1.6"""
    for profile in PROFILES.values():
        found = {topic for topic, _ in build(profile)}
        for key in ("modbus_timeout", "modbus_retries"):
            assert topics.discovery_topic("number", NODE, key) in found


def test_the_setting_bounds_agree_across_config_client_settings_and_discovery():
    """The limits are written in four places; each must accept the ends and refuse just outside."""
    from app.config import ConfigError, _parse_retries, _parse_timeout
    from app.ha.discovery import SETTING_FIELDS
    from app.ha.settings import validate_retries, validate_timeout
    from app.modbus.client import RETRIES_RANGE, TIMEOUT_RANGE_S

    assert (SETTING_FIELDS["modbus_timeout"]["min"], SETTING_FIELDS["modbus_timeout"]["max"]) == TIMEOUT_RANGE_S
    assert (SETTING_FIELDS["modbus_retries"]["min"], SETTING_FIELDS["modbus_retries"]["max"]) == RETRIES_RANGE
    assert TIMEOUT_RANGE_S == (0.2, 30.0) and RETRIES_RANGE == (0, 5)
    assert _parse_timeout(0.2, "t") == 0.2 and _parse_timeout(30, "t") == 30.0
    assert validate_timeout("0.2") == 0.2 and validate_timeout("30") == 30.0
    assert _parse_retries(0, "r") == 0 and _parse_retries(5, "r") == 5
    assert validate_retries("0") == 0 and validate_retries("5") == 5
    for bad in (0.1, 30.1):
        with pytest.raises(ConfigError):
            _parse_timeout(bad, "t")
    for bad in ("0.1", "31"):
        with pytest.raises(ValueError):
            validate_timeout(bad)
    for bad in (-1, 6):
        with pytest.raises(ConfigError):
            _parse_retries(bad, "r")
    with pytest.raises(ValueError):
        validate_retries("6")
