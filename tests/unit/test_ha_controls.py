"""Control catalogue (spec K1.1 to K1.3)."""

from __future__ import annotations

import logging
from dataclasses import replace

import pytest
from hypothesis import given
from hypothesis import strategies as st

from app.ha import topics
from app.ha.controls import ControlHandler, ControlSpec, build_controls
from app.log_throttle import LogThrottle
from app.modbus.boards import PROFILES
from app.modbus.boards.mwh298 import PROFILE as MWH298
from app.modbus.boards.mwh366 import PROFILE as MWH366
from app.modbus.model import BoardProfile, Verification
from tests.unit.fakes import FakeCommands

VERIFIED_298 = replace(MWH298, verification=Verification.VERIFIED)
UNVERIFIED_366 = replace(MWH366, verification=Verification.UNVERIFIED)


def _without(profile: BoardProfile, key: str) -> BoardProfile:
    registers = tuple(replace(r, app_writable=False) if r.key == key else r for r in profile.registers)
    return replace(profile, registers=registers)


def _by_key(specs: tuple[ControlSpec, ...]) -> dict[str, ControlSpec]:
    return {s.key: s for s in specs}


def test_unverified_profile_has_no_controls() -> None:
    assert build_controls(UNVERIFIED_366) == ()
    assert build_controls(MWH298) == ()


@pytest.mark.parametrize("profile", [MWH366, VERIFIED_298], ids=lambda p: p.key)
def test_verified_profile_has_the_full_set(profile: BoardProfile) -> None:
    specs = _by_key(build_controls(profile))
    assert set(specs) == {
        "power",
        "operating_mode",
        "power_mode",
        "target_temp_auto",
        "target_temp_heating",
        "target_temp_cooling",
        "climate",
    }
    assert specs["power"].component == "switch"
    assert specs["operating_mode"].component == "select"
    assert specs["operating_mode"].options == ("Auto", "Heating", "Cooling")
    assert specs["power_mode"].component == "select"
    assert specs["power_mode"].options == ("Smart", "Silence", "Super silence", "Turbo")
    assert specs["climate"].component == "climate"
    expected = {
        "target_temp_auto": (12.0, 40.0),
        "target_temp_heating": (18.0, 40.0),
        "target_temp_cooling": (12.0, 30.0),
    }
    for key, (low, high) in expected.items():
        spec = specs[key]
        assert spec.component == "number"
        assert (spec.minimum, spec.maximum, spec.step, spec.unit) == (low, high, 1.0, "°C")


def test_missing_operating_mode_drops_climate_and_that_select() -> None:
    specs = _by_key(build_controls(_without(MWH366, "operating_mode")))
    assert "climate" not in specs
    assert "operating_mode" not in specs
    assert {"power", "power_mode", "target_temp_auto"} <= set(specs)


@pytest.mark.parametrize("key", ["power", "power_mode", "target_temp_heating"])
def test_any_missing_climate_input_drops_climate_only(key: str) -> None:
    specs = _by_key(build_controls(_without(MWH366, key)))
    assert "climate" not in specs
    assert key not in specs
    assert len(specs) == 5


@pytest.mark.parametrize("profile", [*PROFILES.values(), VERIFIED_298, UNVERIFIED_366], ids=lambda p: p.key)
def test_every_spec_key_may_be_written(profile: BoardProfile) -> None:
    for spec in build_controls(profile):
        if spec.key != "climate":
            assert profile.may_write(spec.key)


NODE = "pool_heat_pump"
STATE = {
    "power": True,
    "operating_mode": 1,
    "power_mode": 0,
    "target_temp_auto": 25.0,
    "target_temp_heating": 28.0,
    "target_temp_cooling": 22.0,
}


def make(*, online: bool = True, reject: bool = False, profile: BoardProfile = MWH366):
    commands = FakeCommands(reject=reject)
    handler = ControlHandler(profile, NODE, commands, throttle=LogThrottle(logging.getLogger("test.controls")))
    handler.observe(STATE, online)
    return handler, commands


def send(handler: ControlHandler, key: str, payload: bytes | str, retain: bool = False):
    data = payload.encode() if isinstance(payload, str) else payload
    return handler.handle(topics.control_command(NODE, key), data, retain)


def test_command_topics_are_the_allowed_controls():
    handler, _ = make()
    climate = [topics.control_command(NODE, f"climate/{f}") for f in ("mode", "temperature", "preset")]
    assert handler.command_topics == tuple(sorted([*(topics.control_command(NODE, k) for k in STATE), *climate]))
    unverified, _ = make(profile=UNVERIFIED_366)
    assert unverified.command_topics == ()


@pytest.mark.parametrize(
    ("payload", "queued"),
    [("ON", [("power", True)]), ("OFF", [("power", False)])],
)
def test_switch_accepts_only_on_and_off(payload: str, queued: list) -> None:
    handler, commands = make()
    assert send(handler, "power", payload) == []
    assert commands.calls == queued


@pytest.mark.parametrize("payload", ["on", "off", "", "1", "true", "ON ", " ON", "On", "ON\n"])
def test_switch_rejects_everything_else_and_echoes_state(payload: str) -> None:
    handler, commands = make()
    replies = send(handler, "power", payload)
    assert commands.calls == []
    assert [(m.topic, m.payload, m.retain) for m in replies] == [(topics.control_state(NODE, "power"), "ON", False)]


@pytest.mark.parametrize(
    ("key", "payload", "raw"),
    [
        ("operating_mode", "Auto", 0),
        ("operating_mode", "Heating", 1),
        ("operating_mode", "Cooling", 2),
        ("power_mode", "Smart", 0),
        ("power_mode", "Silence", 1),
        ("power_mode", "Super silence", 2),
        ("power_mode", "Turbo", 3),
    ],
)
def test_select_queues_the_raw_value_of_a_named_option(key: str, payload: str, raw: int) -> None:
    handler, commands = make()
    assert send(handler, key, payload) == []
    assert commands.calls == [(key, raw)]


@pytest.mark.parametrize(
    "payload", ["", "auto", "super silence", "super_silence", "heat", "4", "0", "Turbo ", "\u00e9"]
)
def test_select_rejects_an_unknown_option(payload: str) -> None:
    handler, commands = make()
    replies = send(handler, "power_mode", payload)
    assert commands.calls == []
    assert [m.payload for m in replies] == ["Smart"]


@pytest.mark.parametrize(
    ("key", "payload", "value"),
    [
        ("target_temp_heating", "28", 28.0),
        ("target_temp_heating", "28.0", 28.0),
        ("target_temp_heating", "18", 18.0),
        ("target_temp_heating", "40", 40.0),
        ("target_temp_cooling", "12", 12.0),
        ("target_temp_cooling", "30.00", 30.0),
        ("target_temp_auto", "12", 12.0),
    ],
)
def test_number_accepts_in_range_on_step(key: str, payload: str, value: float) -> None:
    handler, commands = make()
    assert send(handler, key, payload) == []
    assert commands.calls == [(key, value)]


@pytest.mark.parametrize(
    "payload",
    [
        "nan",
        "inf",
        "-inf",
        "-1",
        "1e1",
        "1E1",
        "",
        " 28",
        "28 ",
        "28.5",
        "17",
        "41",
        "0",
        "28,0",
        "+28",
        "0x1c",
        "２８",
        "1" * 40,
    ],
)
def test_number_rejects_bad_input(payload: str) -> None:
    handler, commands = make()
    replies = send(handler, "target_temp_heating", payload)
    assert commands.calls == []
    assert [m.payload for m in replies] == ["28.0"]


def test_non_utf8_payload_is_rejected_without_raising() -> None:
    handler, commands = make()
    for key in STATE:
        assert isinstance(send(handler, key, b"\xff\xfe\x00"), list)
    assert commands.calls == []


@given(payload=st.binary(max_size=40), key=st.sampled_from(sorted(STATE)))
def test_handler_never_raises_and_queues_only_values_in_range(payload: bytes, key: str) -> None:
    handler, commands = make()
    send(handler, key, payload)
    specs = {s.key: s for s in build_controls(MWH366)}
    for queued_key, value in commands.calls:
        assert queued_key == key
        spec = specs[key]
        if spec.component == "number":
            assert spec.minimum <= value <= spec.maximum
            assert (value - spec.minimum) % spec.step == 0
        elif spec.component == "select":
            assert isinstance(value, int) and value in MWH366.value_names[key]
        else:
            assert isinstance(value, bool)


def test_retained_command_is_ignored_and_state_republished() -> None:
    handler, commands = make()
    replies = send(handler, "power", "OFF", retain=True)
    assert commands.calls == []
    assert [m.payload for m in replies] == ["ON"]


def test_unknown_topic_and_climate_topic_queue_nothing() -> None:
    handler, commands = make()
    assert handler.handle(topics.control_command(NODE, "forced_defrost"), b"ON", False) == []
    assert handler.handle(topics.control_command(NODE, "factory_reset"), b"ON", False) == []
    assert handler.handle("fairland/other/control/power/set", b"ON", False) == []
    assert commands.calls == []


def test_queue_full_drops_the_command_and_echoes_state() -> None:
    handler, commands = make(reject=True)
    replies = send(handler, "power", "OFF")
    assert commands.calls == []
    assert [m.payload for m in replies] == ["ON"]


def test_offline_pump_rejects_commands() -> None:
    handler, commands = make(online=False)
    replies = send(handler, "power", "OFF")
    assert commands.calls == []
    assert [m.payload for m in replies] == ["ON"]


def test_no_command_is_accepted_before_the_first_poll() -> None:
    commands = FakeCommands()
    handler = ControlHandler(MWH366, NODE, commands)
    assert send(handler, "power", "ON") == []
    assert commands.calls == []


def test_second_gate_refuses_when_the_profile_stops_allowing_the_key() -> None:
    handler, commands = make()
    handler._profile = _without(MWH366, "power")
    send(handler, "power", "ON")
    send(handler, "power_mode", "Turbo")
    assert commands.calls == [("power_mode", 3)]


def test_rejection_with_no_known_value_echoes_nothing() -> None:
    commands = FakeCommands()
    handler = ControlHandler(MWH366, NODE, commands)
    handler.observe({}, True)
    assert send(handler, "power", "bad") == []


def test_accepted_command_never_publishes_state() -> None:
    handler, commands = make()
    assert send(handler, "target_temp_cooling", "20") == []
    assert len(commands.calls) == 1


def test_a_thousand_invalid_commands_log_at_most_two_lines(caplog: pytest.LogCaptureFixture) -> None:
    commands = FakeCommands()
    handler = ControlHandler(MWH366, NODE, commands)  # the default throttle, as in the app
    handler.observe(STATE, True)
    with caplog.at_level(logging.DEBUG):
        for i in range(1000):
            send(handler, "target_temp_heating", f"bad{i}")
            send(handler, "power", "x" * 500)
    assert commands.calls == []
    lines = [r for r in caplog.records if r.name == "app.ha.controls"]
    assert len(lines) <= 2
    assert all(len(r.getMessage()) < 300 for r in lines)


def test_each_recurring_control_path_logs_once(caplog: pytest.LogCaptureFixture) -> None:
    handler = ControlHandler(MWH366, NODE, FakeCommands(reject=True))
    handler.observe(STATE, True)
    with caplog.at_level(logging.DEBUG):
        for _ in range(50):
            send(handler, "power", "OFF")  # queue full
            send(handler, "power", "OFF", retain=True)  # retained
            handler.handle("fairland/x/control/y/set", b"1", False)  # unknown
    assert len([r for r in caplog.records if r.name == "app.ha.controls"]) == 3


# ---- climate (K5) ---------------------------------------------------------------------------


def climate(handler: ControlHandler, field: str, payload: bytes | str, retain: bool = False):
    data = payload.encode() if isinstance(payload, str) else payload
    return handler.handle(topics.control_command(NODE, f"climate/{field}"), data, retain)


def test_hvac_off_queues_power_false() -> None:
    handler, commands = make()
    assert climate(handler, "mode", "off") == []
    assert commands.calls == [("power", False)]


@pytest.mark.parametrize(("payload", "raw"), [("auto", 0), ("heat", 1), ("cool", 2)])
def test_hvac_mode_with_the_pump_on_queues_only_the_operating_mode(payload: str, raw: int) -> None:
    handler, commands = make()
    climate(handler, "mode", payload)
    assert commands.calls == [("operating_mode", raw)]


def test_hvac_mode_with_the_pump_off_queues_power_first() -> None:
    handler, commands = make()
    handler.observe({"power": False}, True)
    climate(handler, "mode", "cool")
    assert commands.calls == [("power", True), ("operating_mode", 2)]


def test_hvac_mode_with_unknown_power_queues_power_first() -> None:
    commands = FakeCommands()
    handler = ControlHandler(MWH366, NODE, commands)
    handler.observe({}, True)
    climate(handler, "mode", "heat")
    assert commands.calls == [("power", True), ("operating_mode", 1)]


@pytest.mark.parametrize("payload", ["", "OFF", "heating", "dry", "fan_only", "Heat", "1"])
def test_invalid_hvac_mode_is_rejected_and_state_echoed(payload: str) -> None:
    handler, commands = make()
    replies = climate(handler, "mode", payload)
    assert commands.calls == []
    assert {m.topic.rsplit("/", 2)[-2]: m.payload for m in replies} == {
        "mode": "heat",
        "temperature": "28.0",
        "preset": "Smart",
    }


@pytest.mark.parametrize(
    ("mode", "key"), [(0, "target_temp_auto"), (1, "target_temp_heating"), (2, "target_temp_cooling")]
)
def test_temperature_writes_the_setpoint_of_the_current_operating_mode(mode: int, key: str) -> None:
    handler, commands = make()
    handler.observe({"operating_mode": mode}, True)
    assert climate(handler, "temperature", "26") == []
    assert commands.calls == [(key, 26.0)]


@pytest.mark.parametrize("payload", ["17", "41", "28.5", "nan", "inf", "-1", "1e1", ""])
def test_temperature_outside_the_active_setpoint_is_rejected(payload: str) -> None:
    handler, commands = make()  # heating: 18 to 40, step 1
    climate(handler, "temperature", payload)
    assert commands.calls == []


def test_temperature_range_follows_the_active_setpoint() -> None:
    handler, commands = make()
    handler.observe({"operating_mode": 2}, True)  # cooling: 12 to 30
    climate(handler, "temperature", "35")
    climate(handler, "temperature", "13")
    assert commands.calls == [("target_temp_cooling", 13.0)]


def test_temperature_with_an_unknown_operating_mode_is_rejected() -> None:
    commands = FakeCommands()
    handler = ControlHandler(MWH366, NODE, commands)
    handler.observe({"power": True}, True)
    assert climate(handler, "temperature", "26") == []
    handler.observe({"operating_mode": 9}, True)
    climate(handler, "temperature", "26")
    assert commands.calls == []


@pytest.mark.parametrize(("payload", "raw"), [("Smart", 0), ("Silence", 1), ("Super silence", 2), ("Turbo", 3)])
def test_preset_queues_the_power_mode(payload: str, raw: int) -> None:
    handler, commands = make()
    climate(handler, "preset", payload)
    assert commands.calls == [("power_mode", raw)]


@pytest.mark.parametrize("payload", ["none", "eco", "turbo", "super_silence", ""])
def test_unknown_preset_is_rejected(payload: str) -> None:
    handler, commands = make()
    climate(handler, "preset", payload)
    assert commands.calls == []


def test_climate_commands_are_ignored_retained_offline_or_when_full() -> None:
    handler, commands = make()
    assert climate(handler, "mode", "off", retain=True) != []
    offline, off_commands = make(online=False)
    assert climate(offline, "mode", "off") != []
    full, full_commands = make(reject=True)
    assert climate(full, "preset", "Turbo") != []
    assert commands.calls == off_commands.calls == full_commands.calls == []


def test_climate_second_gate_checks_every_key_of_the_command() -> None:
    handler, commands = make()
    handler.observe({"power": False}, True)
    handler._profile = _without(MWH366, "operating_mode")
    climate(handler, "mode", "heat")
    assert commands.calls == []  # nothing, not even the power write


def test_a_profile_without_a_climate_has_no_climate_topics() -> None:
    handler, _ = make(profile=_without(MWH366, "power_mode"))
    assert not any("/climate/" in t for t in handler.command_topics)


def test_climate_spec_carries_presets_and_the_widest_range() -> None:
    spec = _by_key(build_controls(MWH366))["climate"]
    assert spec.options == ("Smart", "Silence", "Super silence", "Turbo")
    assert (spec.minimum, spec.maximum, spec.step, spec.unit) == (12.0, 40.0, 1.0, "°C")


def test_a_value_missing_from_the_latest_pass_is_forgotten() -> None:
    commands = FakeCommands()
    handler = ControlHandler(MWH366, NODE, commands)
    handler.observe({"power": True, "operating_mode": 2}, True)
    handler.observe({"fan_speed": 1}, True)  # a later pass without power or mode
    climate(handler, "temperature", "26")
    assert commands.calls == []  # the mode is unknown, so no setpoint write
    climate(handler, "mode", "cool")
    assert commands.calls == [("power", True), ("operating_mode", 2)]  # power unknown, so power goes first
