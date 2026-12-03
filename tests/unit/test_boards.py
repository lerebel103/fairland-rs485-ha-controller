"""Tests for the board registry and the two shipped profiles (B1, B3.3, B4, B5)."""

from dataclasses import replace

import pytest
from hypothesis import given
from hypothesis import strategies as st

from app.modbus.boards import DEFAULT_BOARD, PROFILES, get_profile, mwh298, mwh366
from app.modbus.model import BlockDef, FaultKind, Table, Verification

C, D, H, I = Table.COIL, Table.DISCRETE_INPUT, Table.HOLDING, Table.INPUT  # noqa: E741
M298, M366 = mwh298.PROFILE, mwh366.PROFILE


# ---- registry (B1) ----------------------------------------------------------


def test_registry_holds_exactly_the_two_boards_in_order():
    assert list(PROFILES) == ["mwh366", "mwh298"]
    assert all(key == profile.key for key, profile in PROFILES.items())


def test_default_board_is_mwh366():
    assert DEFAULT_BOARD == "mwh366"


def test_get_profile_returns_the_profile():
    assert get_profile("mwh298") is M298


def test_unknown_board_names_the_known_boards():
    with pytest.raises(KeyError) as excinfo:
        get_profile("nope")
    assert "unknown board 'nope'; known boards: mwh366, mwh298" in str(excinfo.value)


def test_only_mwh366_ships_verified():
    """B3.3: verified on the AXCR21V on 2026-12-03 (change verify-mwh366)."""
    assert {k: p.verification for k, p in PROFILES.items()} == {
        "mwh366": Verification.VERIFIED,
        "mwh298": Verification.UNVERIFIED,
    }


@pytest.mark.parametrize(
    "profile",
    [PROFILES["mwh298"], replace(PROFILES["mwh366"], verification=Verification.UNVERIFIED)],
    ids=["mwh298", "mwh366-unverified"],
)
def test_no_register_is_writable_while_unverified(profile):
    assert [r.key for r in profile.registers if profile.may_write(r.key)] == []


def test_verified_mwh366_writes_exactly_its_allowlist():
    assert {r.key for r in M366.registers if M366.may_write(r.key)} == M366.intended_writable_keys


@pytest.mark.parametrize("profile", PROFILES.values(), ids=list(PROFILES))
def test_by_table_is_sorted_by_address(profile):
    for table in Table:
        addresses = [r.address for r in profile.by_table(table)]
        assert addresses == sorted(addresses)


@pytest.mark.parametrize("profile", PROFILES.values(), ids=list(PROFILES))
def test_read_only_tables_have_no_writable_points(profile):
    for table in (D, I):
        assert not any(r.device_writable for r in profile.by_table(table))


# ---- MWH366 (B4) ------------------------------------------------------------


def test_mwh366_read_rules():
    rules = M366.read_rules
    assert (rules.bit_count, rules.bit_starts) == (48, (0, 48))
    assert (rules.register_max_count, rules.register_fixed_count, rules.register_starts) == (8, False, None)
    assert rules.min_gap_s == 0.06


def test_mwh366_unit_id():
    assert M366.default_unit_id == 1
    assert M366.unit_id_range == (1, 16)


def test_mwh366_power_mode_uses_the_mwh298_names():
    """On the AXCR21V, smart read 0 and silence read 1 (2026-11-29)."""
    register = M366.register("power_mode")
    assert (register.table, register.address) == (H, 1)
    assert (register.raw_min, register.raw_max) == (0, 3)
    assert M366.value_names["power_mode"] == {0: "smart", 1: "silence", 2: "super silence", 3: "turbo"}


def test_mwh366_intended_allowlist_is_pinned():
    """Widening this set needs an approved spec; see docs/modbus-map.md (Write policy)."""
    assert M366.intended_writable_keys == {
        "power",
        "operating_mode",
        "power_mode",
        "target_temp_auto",
        "target_temp_heating",
        "target_temp_cooling",
    }
    for key in ("unit_id", "forced_defrost", "factory_reset"):
        assert M366.register(key).device_writable
        assert key not in M366.intended_writable_keys


def test_mwh366_probe_plan():
    assert M366.probe_blocks == (
        BlockDef(C, 0, 48),
        BlockDef(D, 0, 48),
        BlockDef(D, 48, 48),
        *(BlockDef(H, s, 3) for s in (0, 3, 6, 9, 12, 15, 18, 21, 24, 27, 30, 200)),
        *(BlockDef(I, s, 3) for s in (0, 3, 6, 9, 12, 15, 18, 21, 24, 27, 30)),
    )
    assert M366.probe_extended_blocks == ()


def test_mwh366_takes_the_mwh298_map():
    """Observed on the AXCR21V (docs/boards/mwh366.md): the MWH366-V9 serves the MWH298 map."""
    for r298 in M298.registers:
        r366 = M366.register(r298.key)
        assert (r366.table, r366.address) == (r298.table, r298.address)
        assert (r366.codec, r366.raw_min, r366.raw_max, r366.raw_step) == (
            r298.codec,
            r298.raw_min,
            r298.raw_max,
            r298.raw_step,
        )
    assert {r.key for r in M366.registers} - {r.key for r in M298.registers} == {
        "unit_id",
        "supply_voltage",
        "compressor_restart_delay",
    }
    assert M366.value_names["operating_mode"] == M298.value_names["operating_mode"]
    assert M366.setpoint_by_operating_mode == M298.setpoint_by_operating_mode


def test_mwh366_faults_are_the_mwh298_faults():
    assert M366.faults == M298.faults
    assert M366.fault_block_start == 48
    assert M366.faults[51].code == "E3"  # seen on the reference unit's display and at DI 51


def test_mwh366_has_the_mwh298_allowlist():
    """B4.4: confirmed by the write check on the AXCR21V (2026-12-03)."""
    assert M366.intended_writable_keys == M298.intended_writable_keys


@pytest.mark.parametrize("key", ["forced_defrost", "factory_reset", "pump_mode", "eev_superheat_heating", "unit_id"])
def test_mwh366_service_points_are_never_writable(key):
    assert M366.register(key).device_writable
    assert not M366.may_write(key)


def test_mwh366_defines_no_text_or_raw_fields():
    assert (M366.text_fields, M366.raw_fields) == ((), ())


# ---- MWH298 (B5) ------------------------------------------------------------


def test_mwh298_intended_allowlist_is_pinned():
    """Widening this set needs an approved spec; see docs/modbus-map.md (Write policy)."""
    assert M298.intended_writable_keys == {
        "power",
        "operating_mode",
        "power_mode",
        "target_temp_auto",
        "target_temp_heating",
        "target_temp_cooling",
    }


@pytest.mark.parametrize("key", ["forced_defrost", "factory_reset", "pump_mode", "eev_superheat_heating"])
def test_mwh298_service_points_are_never_intended_app_writable(key):
    assert M298.register(key).device_writable
    assert not M298.register(key).app_writable


def test_mwh298_register_counts_per_table():
    assert [len(M298.by_table(t)) for t in (C, D, H, I)] == [3, 18, 14, 21]


def test_mwh298_read_rules():
    rules = M298.read_rules
    assert (rules.bit_count, rules.bit_starts) == (48, (0, 48))
    assert (rules.register_max_count, rules.register_fixed_count) == (3, True)
    assert rules.register_starts == {H: (0, 3, 6, 9, 12, 15, 18), I: (0, 3, 6, 9, 12)}
    assert rules.min_gap_s == 0.06


def test_mwh298_probe_plans():
    assert M298.probe_blocks == (
        BlockDef(C, 0, 48),
        BlockDef(D, 0, 48),
        BlockDef(D, 48, 48),
        *(BlockDef(H, s, 3) for s in (0, 3, 6, 9, 12, 15, 18)),
        *(BlockDef(I, s, 3) for s in (0, 3, 6, 9, 12)),
    )
    assert M298.probe_extended_blocks == (
        BlockDef(H, 24, 3),
        *(BlockDef(I, s, 3) for s in (15, 18, 21, 24, 27, 30)),
    )


def test_mwh298_value_names_fit_the_register_ranges():
    for key, names in M298.value_names.items():
        register = M298.register(key)
        assert set(names) == set(range(register.raw_min, register.raw_max + 1))
    assert M298.value_names["power_mode"] == {0: "smart", 1: "silence", 2: "super silence", 3: "turbo"}
    assert M298.setpoint_by_operating_mode == {
        0: "target_temp_auto",
        1: "target_temp_heating",
        2: "target_temp_cooling",
    }


def test_mwh298_faults():
    assert len(M298.faults) == 36
    assert M298.fault_block_start == 48
    assert all(48 <= address <= 91 for address in M298.faults)
    protections = {f.code for f in M298.faults.values() if f.kind is FaultKind.PROTECTION}
    assert protections == {"E3", "E5", "E6", "Eb", "Ed"}


def test_mwh298_zero_means_unsupported_on_the_setpoint_limits_only():
    flagged = {r.address for r in M298.registers if r.zero_means_unsupported}
    assert flagged == set(range(15, 21))
    assert all(r.table is I for r in M298.registers if r.zero_means_unsupported)


# ---- both ------------------------------------------------------------------


@given(profile=st.sampled_from(list(PROFILES.values())))
def test_every_plan_block_has_a_count_the_read_rules_allow(profile):
    for block in (*profile.probe_blocks, *profile.probe_extended_blocks):
        assert profile.read_rules.count_allowed(block)
    for block in profile.probe_blocks:
        assert profile.read_rules.allows(block)


# ---- poll plans (B7) ------------------------------------------------------------


@pytest.mark.parametrize("profile", PROFILES.values(), ids=list(PROFILES))
def test_poll_plan_satisfies_the_read_rules(profile):
    assert profile.poll_blocks
    assert all(profile.read_rules.allows(b) for b in profile.poll_blocks)
    assert len(set(profile.poll_blocks)) == len(profile.poll_blocks)


@pytest.mark.parametrize("profile", PROFILES.values(), ids=list(PROFILES))
def test_poll_plan_covers_every_pollable_and_every_intended_writable_register(profile):
    for r in profile.registers:
        if r.poll or r.app_writable:
            assert profile.covered_by_poll(r), r.key
        if r.poll is False:
            assert not r.app_writable


def test_mwh366_poll_plan_is_pinned():
    assert M366.poll_blocks == (
        BlockDef(C, 0, 48),
        BlockDef(D, 0, 48),
        BlockDef(D, 48, 48),
        *(BlockDef(H, s, 3) for s in (0, 3, 6, 9, 17, 25)),
        *(BlockDef(I, s, 3) for s in (0, 3, 6, 9, 12, 15, 18, 30)),
    )
    assert [r.key for r in M366.registers if not r.poll] == ["unit_id"]


def test_mwh298_poll_plan_is_the_vendor_fixed_shapes():
    assert M298.poll_blocks == M298.probe_blocks
    assert {r.key for r in M298.registers if not r.poll} == {
        "power_off_memory",
        "auto_temp_min",
        "auto_temp_max",
        "heating_temp_min",
        "heating_temp_max",
        "cooling_temp_min",
        "cooling_temp_max",
    }
