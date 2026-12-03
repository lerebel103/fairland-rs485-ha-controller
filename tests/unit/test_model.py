"""Tests for the shared model: read rules, register validation and profile integrity (B2, B3)."""

from dataclasses import replace

import pytest

from app.modbus.boards import mwh298, mwh366
from app.modbus.model import (
    BlockDef,
    BoardProfile,
    Codec,
    Fault,
    ReadRules,
    Register,
    Table,
    TextField,
    Verification,
)

C, D, H, I = Table.COIL, Table.DISCRETE_INPUT, Table.HOLDING, Table.INPUT  # noqa: E741

FIXED = mwh298.PROFILE.read_rules  # exactly 3 registers from labelled first addresses
MAX8 = mwh366.PROFILE.read_rules  # 1 to 8 registers from any first address


@pytest.mark.parametrize(
    ("block", "allowed"),
    [
        (BlockDef(C, 0, 48), True),
        (BlockDef(D, 48, 48), True),
        (BlockDef(D, 0, 47), False),  # wrong bit count
        (BlockDef(D, 24, 48), False),  # first address not 0 or 48
        (BlockDef(H, 0, 3), True),
        (BlockDef(H, 18, 3), True),
        (BlockDef(H, 0, 2), False),  # fixed count
        (BlockDef(H, 24, 3), False),  # first address not labelled
        (BlockDef(I, 12, 3), True),
        (BlockDef(I, 15, 3), False),
    ],
)
def test_fixed_read_rules(block, allowed):
    assert FIXED.allows(block) is allowed


@pytest.mark.parametrize(
    ("block", "allowed"),
    [
        (BlockDef(C, 0, 48), True),
        (BlockDef(D, 48, 48), True),
        (BlockDef(D, 1, 48), False),
        (BlockDef(H, 0, 8), True),
        (BlockDef(H, 200, 8), True),  # any first address
        (BlockDef(H, 7, 1), True),
        (BlockDef(I, 31, 5), True),
        (BlockDef(H, 0, 9), False),
        (BlockDef(H, 0, 0), False),
    ],
)
def test_max_count_read_rules(block, allowed):
    assert MAX8.allows(block) is allowed


def test_extended_block_checks_count_only():
    assert FIXED.count_allowed(BlockDef(H, 24, 3))
    assert not FIXED.start_allowed(BlockDef(H, 24, 3))


def _profile(**changes) -> BoardProfile:
    return replace(mwh366.PROFILE, **changes)


def _reg(key="x", table=H, address=50, **kw) -> Register:
    return Register(key, table, address, key, **kw)


def test_duplicate_key_is_rejected():
    with pytest.raises(ValueError, match="duplicate register key"):
        _profile(registers=(*mwh366.REGISTERS, _reg("power_mode", address=77)))


def test_duplicate_address_is_rejected():
    with pytest.raises(ValueError, match="duplicate register address"):
        _profile(registers=(*mwh366.REGISTERS, _reg("other", H, 1)))


def test_probe_block_breaking_the_read_rules_is_rejected():
    with pytest.raises(ValueError, match="read rules"):
        _profile(probe_blocks=(BlockDef(H, 0, 9),))
    with pytest.raises(ValueError, match="read rules"):
        replace(mwh298.PROFILE, probe_blocks=(BlockDef(H, 24, 3),))


def test_extended_block_with_a_wrong_count_is_rejected():
    with pytest.raises(ValueError, match="extended probe block"):
        replace(mwh298.PROFILE, probe_extended_blocks=(BlockDef(H, 24, 2),))


def test_extended_block_with_an_off_list_first_address_is_accepted():
    profile = replace(mwh298.PROFILE, probe_extended_blocks=(BlockDef(H, 24, 3),))
    assert profile.probe_extended_blocks == (BlockDef(H, 24, 3),)


def test_value_names_for_an_unknown_register_are_rejected():
    with pytest.raises(ValueError, match="unknown register"):
        _profile(value_names={"nope": {0: "x"}})


def test_setpoint_mapping_to_an_unknown_register_is_rejected():
    with pytest.raises(ValueError, match="unknown register"):
        _profile(setpoint_by_operating_mode={0: "nope"})


def test_text_field_with_first_after_last_is_rejected():
    with pytest.raises(ValueError, match="first > last"):
        _profile(text_fields=(TextField("t", I, 5, 4),))


def test_raw_field_on_a_bit_table_is_rejected():
    with pytest.raises(ValueError, match="bit table"):
        _profile(raw_fields=(TextField("t", D, 5, 5),))


def test_faults_without_a_block_start_are_rejected():
    with pytest.raises(ValueError, match="fault block start"):
        _profile(faults={48: Fault(48, "E0", "x")}, fault_block_start=None)


def test_fault_outside_the_block_is_rejected():
    with pytest.raises(ValueError, match="outside"):
        replace(mwh298.PROFILE, faults={96: Fault(96, "E0", "x")})


def test_default_unit_id_outside_its_range_is_rejected():
    with pytest.raises(ValueError, match="default unit id"):
        _profile(default_unit_id=17)


def test_may_write_is_false_when_unverified():
    for profile in (mwh298.PROFILE, replace(mwh366.PROFILE, verification=Verification.UNVERIFIED)):
        assert profile.verification is Verification.UNVERIFIED
        assert not any(profile.may_write(r.key) for r in profile.registers)


def test_may_write_is_true_only_for_intended_keys_when_verified():
    profile = replace(mwh366.PROFILE, verification=Verification.VERIFIED)
    allowed = {r.key for r in profile.registers if profile.may_write(r.key)}
    assert (
        allowed
        == profile.intended_writable_keys
        == {
            "power",
            "operating_mode",
            "power_mode",
            "target_temp_auto",
            "target_temp_heating",
            "target_temp_cooling",
        }
    )
    assert not profile.may_write("nope")


def test_register_lookups():
    profile = mwh366.PROFILE
    assert profile.register("power").address == 0
    assert profile.has("power") and not profile.has("nope")
    assert profile.at(H, 1).key == "power_mode"
    assert profile.at(H, 99) is None
    with pytest.raises(KeyError):
        profile.register("nope")


@pytest.mark.parametrize(
    "kwargs",
    [
        {"table": Table.INPUT, "device_writable": True},
        {"table": Table.HOLDING, "app_writable": True},
        {"table": Table.HOLDING, "device_writable": True, "app_writable": True},
        {"table": Table.COIL, "codec": Codec.RAW},
        {"table": Table.HOLDING, "address": -1},
    ],
)
def test_invalid_register_definitions_are_rejected(kwargs):
    base = {"key": "x", "table": Table.HOLDING, "address": 0, "name": "x"}
    with pytest.raises(ValueError):
        Register(**(base | kwargs))


def test_read_rules_is_frozen():
    with pytest.raises(AttributeError):
        ReadRules.__setattr__(MAX8, "bit_count", 1)


# ---- poll plan (B7) -----------------------------------------------------------


def test_poll_block_breaking_the_read_rules_is_rejected():
    """B7.1"""
    with pytest.raises(ValueError, match="poll block"):
        _profile(poll_blocks=(*mwh366.PROFILE.poll_blocks, BlockDef(H, 0, 9)))
    with pytest.raises(ValueError, match="poll block"):
        replace(mwh298.PROFILE, poll_blocks=(*mwh298.PROFILE.poll_blocks, BlockDef(H, 24, 3)))


def test_pollable_register_outside_the_plan_is_rejected():
    """B7.2"""
    with pytest.raises(ValueError, match="not covered by the poll plan"):
        _profile(registers=(*mwh366.REGISTERS, _reg("extra", H, 90)))
    # the same register, marked as not polled, is accepted
    profile = _profile(registers=(*mwh366.REGISTERS, _reg("extra", H, 90, poll=False)))
    assert not profile.covered_by_poll(profile.register("extra"))


def test_dropping_a_block_leaves_its_registers_uncovered():
    """B7.2"""
    plan = tuple(b for b in mwh366.PROFILE.poll_blocks if b != BlockDef(I, 0, 3))
    with pytest.raises(ValueError, match="not covered by the poll plan"):
        _profile(poll_blocks=plan)


def test_writable_register_outside_the_plan_is_rejected():
    """B7.3: even when it is marked poll=False, a writable register must be readable back."""
    power = replace(mwh366.PROFILE.register("power"), poll=False)
    registers = tuple(power if r.key == "power" else r for r in mwh366.REGISTERS)
    plan = tuple(b for b in mwh366.PROFILE.poll_blocks if b != BlockDef(C, 0, 48))
    with pytest.raises(ValueError, match="writable register 'power'"):
        _profile(registers=registers, poll_blocks=plan)


def test_poll_block_for_finds_the_first_covering_block():
    profile = mwh366.PROFILE
    assert profile.poll_block_for(profile.register("power_mode")) == BlockDef(H, 0, 3)
    assert profile.poll_block_for(profile.register("unit_id")) is None
