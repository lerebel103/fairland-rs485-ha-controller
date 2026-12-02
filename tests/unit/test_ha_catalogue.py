"""Entity catalogue (spec P5, P6.1, P8, S1.1/S1.2, P9.1)."""

from __future__ import annotations

from dataclasses import replace

import pytest

from app.ha import catalogue
from app.ha.catalogue import EXCLUDED_KEYS, KEY_CLASSES, EntitySpec, build_catalogue, slug
from app.modbus.boards import PROFILES
from app.modbus.boards.mwh366 import PROFILE as MWH366
from app.modbus.model import Evidence

TEMP = ("temperature", "°C", "measurement")
EXPECTED: dict[str, tuple[str | None, str | None, str | None]] = {
    # key: (device_class, unit, state_class)
    **{
        k: TEMP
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
        )
    },
    "compressor_freq": ("frequency", "Hz", "measurement"),
    "compressor_target_freq": ("frequency", "Hz", "measurement"),
    "compressor_current": ("current", "A", "measurement"),
    "pfc_voltage": ("voltage", "V", "measurement"),
    "supply_voltage": ("voltage", "V", "measurement"),
    "compressor_speed_pct": (None, "%", "measurement"),
    "eev_opening": (None, None, "measurement"),
    "fan_speed": (None, "RPM", "measurement"),
    "compressor_power_est": ("apparent_power", "VA", "measurement"),
}


def _by_key(profile=MWH366) -> dict[str, EntitySpec]:
    return {e.key: e for e in build_catalogue(profile)}


@pytest.mark.parametrize(("key", "expected"), sorted(EXPECTED.items()))
def test_numeric_class_unit_state(key: str, expected: tuple[str | None, str | None, str | None]) -> None:
    e = _by_key()[key]
    assert (e.device_class, e.unit, e.state_class) == expected
    assert e.component == "sensor"


def test_fan_speed_and_percentage_have_no_device_class() -> None:
    by = _by_key()
    assert by["fan_speed"].device_class is None
    assert by["compressor_speed_pct"].device_class is None


def test_compressor_power_estimate_name() -> None:
    assert "estimated" in _by_key()["compressor_power_est"].name.lower()


@pytest.mark.parametrize(
    ("key", "component", "device_class"),
    [
        ("power", "binary_sensor", "power"),
        ("running", "binary_sensor", "running"),
        ("defrosting", "binary_sensor", None),
        ("compressor_demand", "binary_sensor", None),
        ("fault_active", "binary_sensor", "problem"),
    ],
)
def test_binary_sensors(key: str, component: str, device_class: str | None) -> None:
    e = _by_key()[key]
    assert (e.component, e.device_class, e.state_class, e.unit) == (component, device_class, None, None)


def test_three_setpoints_are_sensors() -> None:
    by = _by_key()
    for key in ("target_temp_auto", "target_temp_heating", "target_temp_cooling"):
        assert by[key].component == "sensor"
        assert by[key].pump


@pytest.mark.parametrize("profile", PROFILES.values(), ids=list(PROFILES))
def test_every_register_catalogued_or_excluded_never_both(profile) -> None:
    keys = {e.key for e in build_catalogue(profile)}
    for register in profile.registers:
        in_catalogue, excluded = register.key in keys, register.key in EXCLUDED_KEYS
        assert in_catalogue != excluded, register.key
    assert not set(KEY_CLASSES) & EXCLUDED_KEYS


@pytest.mark.parametrize("profile", PROFILES.values(), ids=list(PROFILES))
def test_unique_keys_and_no_command_topic(profile) -> None:
    entities = build_catalogue(profile)
    assert len({e.key for e in entities}) == len(entities)
    assert not [f for f in EntitySpec.__slots__ if "command" in f]
    assert all(not e.pump for e in entities if e.component in ("text", "number"))


@pytest.mark.parametrize("profile", PROFILES.values(), ids=list(PROFILES))
def test_disabled_by_default(profile) -> None:
    by = {e.key: e for e in build_catalogue(profile)}
    for r in profile.registers:
        if r.key in EXCLUDED_KEYS:
            continue
        hidden = r.evidence is Evidence.COMMUNITY or r.key.startswith(("din", "out"))
        assert by[r.key].enabled_by_default is (not hidden), r.key
    assert by["fault_active"].enabled_by_default


def test_known_disabled_entities_on_mwh366() -> None:
    by = _by_key()
    for key in ("din1", "din5", "out1", "out9", "supply_voltage", "auto_temp_min", "cooling_temp_max"):
        assert not by[key].enabled_by_default, key
    assert by["inlet_temp"].enabled_by_default


@pytest.mark.parametrize("profile", PROFILES.values(), ids=list(PROFILES))
def test_units_from_register(profile) -> None:
    by = {e.key: e for e in build_catalogue(profile)}
    for r in profile.registers:
        if r.key in EXCLUDED_KEYS or by[r.key].component != "sensor" or r.key in profile.value_names:
            continue
        assert by[r.key].unit == (r.unit or None), r.key
        if r.unit:
            assert by[r.key].unit is not None


def test_no_total_state_class_outside_error_counters() -> None:
    for e in build_catalogue(MWH366):
        if e.state_class == "total_increasing":
            assert e.key in ("diag_read_failures", "diag_decode_errors")


def test_enum_options_are_slugs_of_value_names() -> None:
    by = _by_key()
    for key, names in MWH366.value_names.items():
        e = by[key]
        assert e.device_class == "enum"
        assert e.options == tuple(slug(n) for n in names.values())
    assert "super_silence" in (by["power_mode"].options or ())


def test_fault_enum_options() -> None:
    e = _by_key()["fault"]
    codes = tuple(f.code for f in MWH366.faults.values())
    assert e.device_class == "enum"
    assert e.options == ("none", *codes)
    assert len(set(codes)) == len(codes)


def test_fault_description_is_a_plain_pump_sensor() -> None:
    e = _by_key()["fault_description"]
    assert (e.component, e.device_class, e.options, e.pump, e.enabled_by_default) == ("sensor", None, None, True, True)


@pytest.mark.parametrize(
    ("text", "expected"), [("super silence", "super_silence"), ("E3", "e3"), (" Turbo-Mode ", "turbo_mode")]
)
def test_slug(text: str, expected: str) -> None:
    assert slug(text) == expected


def test_diagnostics() -> None:
    by = _by_key()
    diag = {k: e for k, e in by.items() if k.startswith("diag_")}
    assert set(diag) == {
        "diag_gateway_link",
        "diag_last_poll",
        "diag_poll_duration",
        "diag_failed_passes",
        "diag_read_failures",
        "diag_decode_errors",
        "diag_app_version",
        "diag_board",
        "diag_verification",
    }
    assert all(e.category == "diagnostic" and not e.pump for e in diag.values())
    assert (diag["diag_gateway_link"].component, diag["diag_gateway_link"].device_class) == (
        "binary_sensor",
        "connectivity",
    )
    assert diag["diag_last_poll"].device_class == "timestamp"
    d = diag["diag_poll_duration"]
    assert (d.device_class, d.unit, d.state_class) == ("duration", "s", "measurement")
    assert diag["diag_failed_passes"].state_class == "measurement"
    assert diag["diag_read_failures"].state_class == "total_increasing"
    assert diag["diag_decode_errors"].state_class == "total_increasing"
    v = diag["diag_verification"]
    assert (v.device_class, v.options) == ("enum", ("verified", "unverified"))


def test_settings() -> None:
    by = _by_key()
    assert by["gateway_host"].component == "text"
    assert by["gateway_port"].component == "number"
    assert by["poll_interval"].component == "number"
    assert by["poll_interval"].unit == "s"
    for k in ("gateway_host", "gateway_port", "poll_interval"):
        assert by[k].category == "config" and not by[k].pump


def test_pump_flag_only_for_pump_entities() -> None:
    for e in build_catalogue(MWH366):
        assert e.pump == (e.category is None), e.key


def test_unmapped_register_raises() -> None:
    # Rename an already-polled plain sensor so the profile still satisfies the
    # poll-plan coverage rule while carrying a key the catalogue does not know.
    renamed = tuple(replace(r, key="brand_new") if r.key == "fan_speed" else r for r in MWH366.registers)
    synthetic = replace(MWH366, registers=renamed)
    with pytest.raises(ValueError, match="brand_new"):
        build_catalogue(synthetic)


def test_module_exports() -> None:
    assert {"unit_id", "forced_defrost", "factory_reset", "power_off_memory", "pump_mode", "eev_superheat_heating"} <= (
        catalogue.EXCLUDED_KEYS
    )
