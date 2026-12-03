"""Pump state messages (spec P3.1, P4.4, P5.3, P5.5, P7.2, P8.4)."""

from __future__ import annotations

import json
import math
from dataclasses import replace
from datetime import UTC, datetime, timedelta, timezone

import pytest
from hypothesis import given
from hypothesis import strategies as st

from app.ha import topics
from app.ha.catalogue import build_catalogue
from app.ha.controls import build_controls
from app.ha.ports import PollSnapshot
from app.ha.state import (
    PUMP_OFFLINE_AFTER,
    Diagnostics,
    Message,
    PumpLink,
    advance_diagnostics,
    advance_link,
    availability_message,
    build_state_messages,
    control_state_messages,
)
from app.modbus.boards import PROFILES
from app.modbus.boards.mwh298 import PROFILE as MWH298
from app.modbus.boards.mwh366 import PROFILE as MWH366
from app.modbus.model import Codec, Verification

# Keeps the power, mode and setpoint sensors, which the shipped (verified) mwh366 replaces by controls.
U366 = replace(MWH366, verification=Verification.UNVERIFIED)

NODE = "pool_heat_pump"
FORBIDDEN = {"unavailable", "unknown", "None", ""}
DIAG = Diagnostics(
    consecutive_failed_passes=0,
    total_read_failures=0,
    total_decode_errors=0,
    last_success=None,
    app_version="0.0.0",
    board="mwh366",
)


def snap(values: dict, faults_read: bool = True) -> PollSnapshot:
    return PollSnapshot(
        taken_at=datetime(2025, 1, 1, tzinfo=UTC),
        duration_s=0.5,
        blocks_ok=1,
        blocks_failed=0,
        values=values,
        active_faults=(),
        faults_read=faults_read,
    )


def by_topic(messages: list[Message]) -> dict[str, Message]:
    return {m.topic: m for m in messages}


def values_only(messages: list[Message]) -> list[Message]:
    """Drop the fault entities, which are published for every snapshot whose fault block was read."""
    skip = {
        topics.state_topic(NODE, "sensor", "fault"),
        topics.state_topic(NODE, "sensor", "fault_description"),
        topics.state_topic(NODE, "binary_sensor", "fault_active"),
        topics.fault_attributes(NODE),
    }
    return [m for m in messages if m.topic not in skip and "/diagnostic/" not in m.topic]


def topic(profile, key: str) -> str:
    spec = next(e for e in build_catalogue(profile) if e.key == key)
    return topics.state_topic(NODE, spec.component, key)


def test_message_is_frozen():
    m = Message("t", "p", False)
    try:
        m.payload = "x"  # type: ignore[misc]
    except AttributeError:
        return
    raise AssertionError("Message must be frozen")


def test_numeric_rounding_and_no_unit_text():
    msgs = by_topic(
        build_state_messages(
            MWH366, NODE, snap({"inlet_temp": 26.5, "compressor_freq": 42, "compressor_current": 3.04}), DIAG
        )
    )
    assert msgs[topic(MWH366, "inlet_temp")].payload == "26.5"
    assert msgs[topic(MWH366, "compressor_freq")].payload == "42"
    for m in msgs.values():
        if "/diagnostic/" in m.topic:
            continue  # text diagnostics such as "Verified" are not numbers
        assert not any(u in m.payload for u in ("°C", "Hz", "A", "V", "%"))


def test_float_noise_is_rounded_to_register_resolution():
    msgs = by_topic(build_state_messages(MWH366, NODE, snap({"inlet_temp": 26.500000001}), DIAG))
    assert msgs[topic(MWH366, "inlet_temp")].payload == "26.5"


def test_binary_values_are_on_off():
    msgs = by_topic(build_state_messages(U366, NODE, snap({"power": True, "running": False}), DIAG))
    assert msgs[topic(U366, "power")].payload == "ON"
    assert msgs[topic(U366, "running")].payload == "OFF"


def test_absent_values_publish_nothing():
    assert values_only(build_state_messages(MWH366, NODE, snap({}), DIAG)) == []
    assert values_only(build_state_messages(MWH366, NODE, None, DIAG)) == []
    msgs = values_only(build_state_messages(MWH366, NODE, snap({"inlet_temp": 20.0}), DIAG))
    assert [m.topic for m in msgs] == [topic(MWH366, "inlet_temp")]


def test_non_finite_floats_publish_nothing():
    for bad in (math.nan, math.inf, -math.inf):
        assert values_only(build_state_messages(MWH366, NODE, snap({"inlet_temp": bad}), DIAG)) == []


def test_state_is_never_retained():
    msgs = build_state_messages(
        MWH366, NODE, snap({"inlet_temp": 20.0, "power": True, "compressor_current": 2.0, "pfc_voltage": 300}), DIAG
    )
    assert msgs and all(m.retain is False for m in msgs)


def test_compressor_power_needs_both_inputs():
    key = topic(MWH366, "compressor_power_est")
    both = by_topic(build_state_messages(MWH366, NODE, snap({"compressor_current": 2.5, "pfc_voltage": 300}), DIAG))
    assert both[key].payload == "750"
    for only in ({"compressor_current": 2.5}, {"pfc_voltage": 300}):
        assert key not in by_topic(build_state_messages(MWH366, NODE, snap(only), DIAG))


def test_compressor_power_skipped_when_not_finite():
    key = topic(MWH366, "compressor_power_est")
    msgs = by_topic(
        build_state_messages(MWH366, NODE, snap({"compressor_current": math.inf, "pfc_voltage": 300}), DIAG)
    )
    assert key not in msgs


def _values(profile):
    regs = [r for r in profile.registers]
    entries = {}
    for r in regs:
        if r.codec is Codec.BOOL:
            entries[r.key] = st.booleans()
        elif r.codec is Codec.RAW:
            entries[r.key] = st.integers(0, 1000)
        else:
            entries[r.key] = st.floats()
    return st.fixed_dictionaries({}, optional=entries)


@given(data=st.data())
def test_no_payload_is_ever_a_placeholder(data):
    profile = PROFILES[data.draw(st.sampled_from(sorted(PROFILES)))]
    values = data.draw(_values(profile))
    msgs = build_state_messages(profile, NODE, snap(values), DIAG)
    for m in msgs:
        assert m.payload not in FORBIDDEN
        assert m.payload.lower() not in {"nan", "inf", "-inf"}
        assert m.retain is False
    assert len({m.topic for m in msgs}) == len(msgs)


def test_mwh298_profile_publishes_pump_values_only():
    msgs = build_state_messages(MWH298, NODE, snap({"inlet_temp": 20.0}), DIAG)
    assert [m.topic for m in values_only(msgs)] == [topic(MWH298, "inlet_temp")]


# --- enum and fault entities (P6.2 to P6.6) ---


def faulty(profile, n: int = 2) -> tuple:
    return tuple(sorted(profile.faults.values(), key=lambda f: f.address))[:n]


def with_faults(values: dict, faults: tuple, faults_read: bool = True) -> PollSnapshot:
    return PollSnapshot(
        taken_at=datetime(2025, 1, 1, tzinfo=UTC),
        duration_s=0.5,
        blocks_ok=1,
        blocks_failed=0,
        values=values,
        active_faults=faults,
        faults_read=faults_read,
    )


def enum_keys(profile) -> list[str]:
    return [k for k in ("operating_mode", "power_mode") if k in profile.value_names]


def test_enum_payload_is_label_of_profile_name():
    from app.ha.catalogue import label

    for profile in (MWH298, U366):
        for key in enum_keys(profile):
            for raw, name in profile.value_names[key].items():
                msgs = by_topic(build_state_messages(profile, NODE, snap({key: raw}), DIAG))
                assert msgs[topic(profile, key)].payload == label(name)
                assert msgs[topic(profile, key)].retain is False


def test_unnamed_enum_value_is_dropped_and_listed():
    from app.ha.state import unnamed_values

    for profile in (MWH298, U366):
        for key in enum_keys(profile):
            bad = max(profile.value_names[key]) + 100
            s = snap({key: bad})
            assert topic(profile, key) not in by_topic(build_state_messages(profile, NODE, s, DIAG))
            assert unnamed_values(profile, s) == [key]
            good = next(iter(profile.value_names[key]))
            assert unnamed_values(profile, snap({key: good})) == []


def test_unnamed_values_empty_cases():
    from app.ha.state import unnamed_values

    assert unnamed_values(MWH366, None) == []
    assert unnamed_values(MWH366, snap({})) == []


def test_no_faults_gives_none_empty_attributes_and_off():
    msgs = by_topic(build_state_messages(MWH366, NODE, snap({}), DIAG))
    assert msgs[topics.state_topic(NODE, "sensor", "fault")].payload == "No fault"
    assert msgs[topics.state_topic(NODE, "sensor", "fault_description")].payload == "No fault"
    assert msgs[topics.state_topic(NODE, "binary_sensor", "fault_active")].payload == "OFF"
    attrs = msgs[topics.fault_attributes(NODE)]
    assert json.loads(attrs.payload) == {"active_faults": []}
    assert attrs.retain is False


def test_unread_fault_block_publishes_no_fault_topics():
    msgs = by_topic(build_state_messages(MWH366, NODE, snap({"inlet_temp": 20.0}, faults_read=False), DIAG))
    for t in (
        topics.state_topic(NODE, "sensor", "fault"),
        topics.state_topic(NODE, "sensor", "fault_description"),
        topics.state_topic(NODE, "binary_sensor", "fault_active"),
        topics.fault_attributes(NODE),
    ):
        assert t not in msgs
    assert topic(MWH366, "inlet_temp") in msgs


def test_fault_code_keeps_display_case():
    e3 = MWH366.faults[51]
    msgs = by_topic(build_state_messages(MWH366, NODE, with_faults({}, (e3,)), DIAG))
    assert msgs[topics.state_topic(NODE, "sensor", "fault")].payload == "E3"
    assert msgs[topics.state_topic(NODE, "sensor", "fault_description")].payload == "no flow"


def test_every_fault_has_a_short_name_of_at_most_two_words():
    for profile in (MWH298, MWH366):
        for f in profile.faults.values():
            assert f.short and len(f.short.split()) <= 2, f.code


def test_read_fault_block_with_no_faults_still_publishes_none():
    msgs = by_topic(build_state_messages(MWH366, NODE, snap({}, faults_read=True), DIAG))
    assert msgs[topics.state_topic(NODE, "sensor", "fault")].payload == "No fault"
    assert json.loads(msgs[topics.fault_attributes(NODE)].payload) == {"active_faults": []}
    assert msgs[topics.state_topic(NODE, "binary_sensor", "fault_active")].payload == "OFF"


def test_lowest_address_fault_wins_and_all_listed_in_attributes():
    f = faulty(MWH366, 3)
    s = with_faults({}, (f[2], f[0], f[1]))
    msgs = by_topic(build_state_messages(MWH366, NODE, s, DIAG))
    assert msgs[topics.state_topic(NODE, "sensor", "fault")].payload == f[0].code
    text = msgs[topics.state_topic(NODE, "sensor", "fault_description")].payload
    assert text == ", ".join(x.short for x in f)
    assert msgs[topics.state_topic(NODE, "binary_sensor", "fault_active")].payload == "ON"
    attrs = json.loads(msgs[topics.fault_attributes(NODE)].payload)["active_faults"]
    assert attrs == [
        {"code": x.code, "address": x.address, "kind": x.kind.value, "description": x.description} for x in f
    ]
    assert all(m.retain is False for m in msgs.values())


def test_no_pump_messages_without_snapshot():
    assert values_only(build_state_messages(MWH366, NODE, None, DIAG)) == []


@given(data=st.data())
def test_every_enum_payload_is_in_entity_options(data):
    profile = data.draw(st.sampled_from([MWH298, MWH366]))
    values = {k: data.draw(st.integers(0, 300)) for k in enum_keys(profile)}
    faults = tuple(data.draw(st.lists(st.sampled_from(list(profile.faults.values())), max_size=4, unique=True)))
    faults_read = data.draw(st.booleans())
    msgs = by_topic(build_state_messages(profile, NODE, with_faults(values, faults, faults_read), DIAG))
    fault_topics = {
        topics.state_topic(NODE, "sensor", "fault"),
        topics.state_topic(NODE, "sensor", "fault_description"),
        topics.state_topic(NODE, "binary_sensor", "fault_active"),
        topics.fault_attributes(NODE),
    }
    assert (fault_topics <= msgs.keys()) == faults_read
    assert faults_read or not (fault_topics & msgs.keys())
    for spec in build_catalogue(profile):
        if spec.options is None:
            continue
        m = msgs.get(topics.state_topic(NODE, spec.component, spec.key))
        if m is not None:
            assert m.payload in spec.options


# Diagnostics and pump availability (P4.2, P4.3, P9.2, P9.3)
def make_snap(ok: int, failed: int = 0, minute: int = 0, duration: float = 0.5) -> PollSnapshot:
    return PollSnapshot(
        taken_at=datetime(2025, 1, 1, tzinfo=UTC) + timedelta(minutes=minute),
        duration_s=duration,
        blocks_ok=ok,
        blocks_failed=failed,
        values={},
        active_faults=(),
        faults_read=False,
    )


def diag_payloads(profile, snapshot, diag) -> dict[str, str]:
    prefix = topics.diagnostic_state(NODE, "")[: -len("/state")]
    return {
        m.topic[len(prefix) :].removesuffix("/state"): m.payload
        for m in build_state_messages(profile, NODE, snapshot, diag)
        if m.topic.startswith(prefix)
    }


def test_diagnostic_counters_start_at_zero_and_timestamp_is_absent():
    payloads = diag_payloads(MWH366, make_snap(0, 2), DIAG)
    assert payloads["failed_passes"] == "0"
    assert payloads["read_failures"] == "0"
    assert payloads["decode_errors"] == "0"
    assert "last_poll" not in payloads


def test_diagnostics_without_snapshot_are_version_board_verification_only():
    payloads = diag_payloads(MWH366, None, DIAG)
    assert payloads == {"app_version": "0.0.0", "board": "mwh366", "verification": "Verified"}


def test_diagnostics_after_success_and_failures():
    d = advance_diagnostics(DIAG, make_snap(3, 1, minute=5, duration=1.23456), decode_errors=2)
    payloads = diag_payloads(MWH366, make_snap(3, 1, minute=5, duration=1.23456), d)
    assert payloads["gateway_link"] == "ON"
    assert payloads["last_poll"] in ("2025-01-01T00:05:00Z", "2025-01-01T00:05:00+00:00")
    assert payloads["poll_duration"] == "1.235"
    assert (payloads["failed_passes"], payloads["read_failures"], payloads["decode_errors"]) == ("0", "1", "2")
    failed = make_snap(0, 4, minute=6)
    d2 = advance_diagnostics(d, failed)
    payloads = diag_payloads(MWH366, failed, d2)
    assert payloads["gateway_link"] == "OFF"
    assert payloads["failed_passes"] == "1"
    assert payloads["read_failures"] == "5"
    assert payloads["last_poll"].startswith("2025-01-01T00:05:00")  # unchanged by the failed pass
    d3 = advance_diagnostics(d2, make_snap(1, 0, minute=7))
    assert d3.consecutive_failed_passes == 0 and d3.last_success == make_snap(1, 0, minute=7).taken_at


def test_non_utc_timestamp_is_rendered_in_utc():
    local = replace(DIAG, last_success=datetime(2025, 1, 1, 2, 0, tzinfo=timezone(timedelta(hours=2))))
    assert diag_payloads(MWH366, make_snap(1), local)["last_poll"] in (
        "2025-01-01T00:00:00Z",
        "2025-01-01T00:00:00+00:00",
    )


def test_verification_payload_follows_profile():
    for profile in (MWH298, MWH366):
        assert diag_payloads(profile, make_snap(1), DIAG)["verification"] == profile.verification.value.capitalize()
        assert diag_payloads(profile, make_snap(1), DIAG)["verification"] in ("Verified", "Unverified")


def test_diagnostic_topics_match_catalogue_and_are_not_retained():
    names = {e.key.removeprefix("diag_") for e in build_catalogue(MWH366) if e.key.startswith("diag_")}
    d = advance_diagnostics(DIAG, make_snap(1))
    assert set(diag_payloads(MWH366, make_snap(1), d)) == names
    assert all(not m.retain for m in build_state_messages(MWH366, NODE, make_snap(1), d))


def test_link_goes_offline_at_exactly_third_failed_pass_and_recovers_on_first_success():
    link = PumpLink(0, True)
    assert PUMP_OFFLINE_AFTER == 3
    for expected_online in (True, True, False, False):
        link = advance_link(link, make_snap(0, 2))
        assert link.online is expected_online
    assert link.consecutive_failed_passes == 4
    link = advance_link(link, make_snap(1, 2))
    assert link == PumpLink(0, True)


def test_partial_failure_pass_keeps_link_online_and_resets_count():
    link = advance_link(advance_link(PumpLink(0, True), make_snap(0, 1)), make_snap(0, 1))
    assert link.consecutive_failed_passes == 2
    link = advance_link(link, make_snap(1, 3))
    assert link == PumpLink(0, True)


def test_availability_message_is_retained():
    on = availability_message(NODE, True)
    off = availability_message(NODE, False)
    assert (on.topic, on.payload, on.retain) == (topics.pump_availability(NODE), "online", True)
    assert (off.payload, off.retain) == ("offline", True)


# --- the fault description stays within Home Assistant's 255-character state limit ---


@pytest.mark.parametrize("profile", [MWH298, MWH366], ids=lambda p: p.key)
def test_every_fault_active_fits_the_state_limit_and_the_attributes_keep_them_all(profile):
    every = tuple(sorted(profile.faults.values(), key=lambda f: f.address))
    msgs = by_topic(build_state_messages(profile, NODE, with_faults({}, every), DIAG))
    text = msgs[topics.state_topic(NODE, "sensor", "fault_description")].payload
    assert 0 < len(text) <= 255
    attrs = json.loads(msgs[topics.fault_attributes(NODE)].payload)["active_faults"]
    assert len(attrs) == len(every), "the attributes carry the complete list"


def test_a_long_fault_list_is_cut_at_a_name_and_says_how_many_are_hidden():
    from app.ha.state import _fault_text
    from app.modbus.model import Fault

    template = next(iter(MWH366.faults.values()))
    many = [
        Fault(
            template.address,
            f"E{i}",
            f"Fault number {i} with a fairly long description",
            template.kind,
            short=f"Name {i:02d}" * 2,
        )
        for i in range(60)
    ]
    text = _fault_text(many)
    assert len(text) <= 255 and text.startswith(many[0].short)
    assert text.endswith(" more") and "+" in text
    shown = text.split(", +")[0].split(", ")
    assert shown == [f.short for f in many[: len(shown)]]
    hidden = int(text.rsplit("+", 1)[1].split()[0])
    assert len(shown) + hidden == 60


def test_a_single_name_longer_than_the_limit_is_truncated():
    from app.ha.state import _fault_text
    from app.modbus.model import Fault

    template = next(iter(MWH366.faults.values()))
    fault = Fault(template.address, "E1", "x" * 400, template.kind)
    assert len(_fault_text([fault])) == 255


def _control_states(values: dict) -> dict[str, tuple[str, bool]]:
    messages = control_state_messages(MWH366, NODE, values, build_controls(MWH366))
    return {m.topic: (m.payload, m.retain) for m in messages}


def test_control_state_payloads_follow_the_snapshot():
    got = _control_states(
        {"power": True, "operating_mode": 1, "power_mode": 3, "target_temp_heating": 28.0, "target_temp_auto": 25.5}
    )
    expected = {
        topics.control_state(NODE, "climate/mode"): "heat",
        topics.control_state(NODE, "climate/temperature"): "28.0",
        topics.control_state(NODE, "climate/preset"): "Turbo",
        topics.control_state(NODE, "power"): "ON",
        topics.control_state(NODE, "operating_mode"): "Heating",
        topics.control_state(NODE, "power_mode"): "Turbo",
        topics.control_state(NODE, "target_temp_heating"): "28.0",
        topics.control_state(NODE, "target_temp_auto"): "25.5",
    }
    assert got == {t: (p, False) for t, p in expected.items()}


def test_control_state_is_only_published_for_values_present():
    assert _control_states({}) == {}
    assert set(_control_states({"power": False})) == {
        topics.control_state(NODE, "power"),
        topics.control_state(NODE, "climate/mode"),
    }
    assert _control_states({"power": False})[topics.control_state(NODE, "power")][0] == "OFF"


def test_control_state_drops_unnamed_enum_and_non_finite_numbers():
    assert _control_states({"power_mode": 99, "target_temp_auto": math.nan, "target_temp_cooling": math.inf}) == {}


def test_unverified_profile_has_no_control_state():
    assert control_state_messages(MWH366, NODE, {"power": True}, ()) == []


def _climate(values: dict) -> dict[str, str]:
    prefix = f"fairland/{NODE}/control/climate/"
    states = _control_states(values)
    return {t.removeprefix(prefix).removesuffix("/state"): p for t, (p, _) in states.items() if t.startswith(prefix)}


def test_climate_state_follows_the_snapshot():
    values = {
        "power": True,
        "operating_mode": 2,
        "power_mode": 1,
        "target_temp_heating": 28.0,
        "target_temp_cooling": 22.5,
        "inlet_temp": 24.0,
    }
    assert _climate(values) == {
        "mode": "cool",
        "temperature": "22.5",
        "preset": "Silence",
        "current_temperature": "24.0",
    }


@pytest.mark.parametrize(("raw", "hvac"), [(0, "auto"), (1, "heat"), (2, "cool")])
def test_climate_mode_comes_from_the_operating_mode_when_on(raw: int, hvac: str):
    assert _climate({"power": True, "operating_mode": raw})["mode"] == hvac


def test_climate_mode_is_off_when_the_pump_is_off():
    assert _climate({"power": False, "operating_mode": 1})["mode"] == "off"


def test_climate_publishes_only_what_is_known():
    assert _climate({}) == {}
    assert _climate({"power": True}) == {}  # on, but the mode is not known
    assert _climate({"operating_mode": 1}) == {}  # no setpoint value yet
    assert _climate({"power_mode": 99, "operating_mode": 9, "target_temp_heating": 28.0}) == {}
    assert _climate({"inlet_temp": math.nan}) == {}


def test_climate_state_is_not_retained():
    messages = control_state_messages(MWH366, NODE, {"power": False}, build_controls(MWH366))
    assert all(not m.retain for m in messages)
