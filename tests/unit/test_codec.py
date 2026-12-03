"""Tests for raw <-> engineering value conversion."""

from dataclasses import replace

import pytest
from hypothesis import given
from hypothesis import strategies as st

from app.modbus.boards import mwh298, mwh366
from app.modbus.codec import decode, encode, to_raw
from app.modbus.model import Verification

M298 = mwh298.PROFILE
# Encoding only works for a verified profile, and none ships verified.
V298 = replace(M298, verification=Verification.VERIFIED)
V366 = replace(mwh366.PROFILE, verification=Verification.VERIFIED)


@pytest.mark.parametrize(
    ("key", "raw", "expected"),
    [
        ("inlet_temp", 120, 30.0),  # vendor sample for temperature type 1
        ("inlet_temp", 60, 0.0),
        ("ambient_temp", 51, -4.5),
        ("exhaust_temp", 120, 60.0),  # vendor sample for temperature type 2
        ("compressor_current", 53, 5.3),
        ("pfc_voltage", 380, 380),
        ("running", 1, True),
        ("running", 0, False),
    ],
)
def test_decode(key, raw, expected):
    assert decode(M298.register(key), raw) == expected


@pytest.mark.parametrize(
    ("key", "value", "raw"),
    [
        ("power", True, 1),
        ("power", False, 0),
        ("operating_mode", 1, 1),
        ("power_mode", 2, 2),
        ("target_temp_heating", 26, 112),  # vendor default
        ("target_temp_heating", 18, 96),
        ("target_temp_heating", 40, 140),
        ("target_temp_cooling", 12, 84),
        ("target_temp_cooling", 30, 120),
    ],
)
def test_encode(key, value, raw):
    assert encode(V298, key, value) == raw


@pytest.mark.parametrize(
    ("key", "value"),
    [
        ("target_temp_heating", 17),  # below range
        ("target_temp_heating", 41),  # above range
        ("target_temp_cooling", 31),
        ("target_temp_heating", 26.5),  # off the 1 degC step
        ("target_temp_heating", 26.25),  # finer than the register resolution
        ("operating_mode", 3),
        ("power_mode", -1),
        ("power", 1),  # coils take a bool, not an int
    ],
)
def test_encode_rejects_invalid_values(key, value):
    with pytest.raises(ValueError):
        encode(V298, key, value)


@pytest.mark.parametrize("key", ["forced_defrost", "factory_reset", "pump_mode", "defrost_exit_temp", "inlet_temp"])
def test_encode_refuses_points_off_the_allowlist(key):
    with pytest.raises(PermissionError):
        encode(V298, key, 1)


def test_encode_for_mwh366_uses_the_mwh298_power_mode_range():
    assert encode(V366, "power_mode", 1) == 1  # silence, as observed on the reference unit
    assert encode(V366, "power", True) == 1
    with pytest.raises(ValueError):
        encode(V366, "power_mode", 4)
    assert encode(V366, "operating_mode", 1) == 1  # on mwh366's allowlist since verify-mwh366
    with pytest.raises(PermissionError):
        encode(V366, "unit_id", 2)


def test_encode_unknown_key_raises():
    with pytest.raises(KeyError):
        encode(V298, "nope", 1)


@pytest.mark.parametrize(
    "profile",
    [mwh298.PROFILE, replace(mwh366.PROFILE, verification=Verification.UNVERIFIED)],
    ids=["mwh298", "mwh366-unverified"],
)
def test_unverified_profiles_refuse_every_encode(profile):
    for register in profile.registers:
        with pytest.raises(PermissionError):
            encode(profile, register.key, 1)


def test_shipped_mwh366_encodes_only_its_allowlist():
    for register in mwh366.PROFILE.registers:
        if register.key in mwh366.PROFILE.intended_writable_keys:
            continue
        with pytest.raises(PermissionError):
            encode(mwh366.PROFILE, register.key, 1)


@pytest.mark.parametrize("key", ["target_temp_auto", "target_temp_heating", "target_temp_cooling"])
@given(data=st.data())
def test_setpoint_round_trip(key, data):
    register = M298.register(key)
    raw = data.draw(st.integers(register.raw_min, register.raw_max).filter(lambda r: (r - register.raw_min) % 2 == 0))
    assert encode(V298, key, decode(register, raw)) == raw


@pytest.mark.parametrize("value", [float("inf"), float("-inf"), float("nan")])
@pytest.mark.parametrize("key", ["target_temp_auto", "power_mode"])
def test_encode_refuses_a_non_finite_value_with_value_error(key, value):
    with pytest.raises(ValueError, match="finite"):
        encode(V298, key, value)


# ---- to_raw: the conversion without the permission check (write-check W1.4) ----


@pytest.mark.parametrize("profile", [V298, V366], ids=["mwh298", "mwh366"])
@given(data=st.data())
def test_to_raw_agrees_with_encode_on_every_allowlisted_key(profile, data):
    key = data.draw(st.sampled_from(sorted(profile.intended_writable_keys)))
    register = profile.register(key)
    if register.raw_min is None or register.raw_max is None:  # a coil
        value: float | int | bool = data.draw(st.booleans())
    else:
        raw = data.draw(st.integers(register.raw_min, register.raw_max))
        value = decode(register, raw)
    try:
        expected = encode(profile, key, value)
    except ValueError:
        with pytest.raises(ValueError):
            to_raw(register, value)
    else:
        assert to_raw(register, value) == expected


def test_to_raw_converts_registers_off_the_mwh366_allowlist():
    register = mwh366.PROFILE.register("target_temp_heating")
    assert to_raw(register, 26) == 112
    assert to_raw(mwh366.PROFILE.register("operating_mode"), 2) == 2


@pytest.mark.parametrize(("key", "value"), [("target_temp_heating", 41), ("operating_mode", 3), ("power", 1)])
def test_to_raw_still_validates(key, value):
    with pytest.raises(ValueError):
        to_raw(mwh366.PROFILE.register(key), value)


def test_to_raw_does_not_open_encode_for_unverified_profiles():
    register = mwh298.PROFILE.register("power_mode")
    assert to_raw(register, 1) == 1
    with pytest.raises(PermissionError):
        encode(mwh298.PROFILE, "power_mode", 1)
