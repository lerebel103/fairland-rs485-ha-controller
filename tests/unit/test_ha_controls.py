"""Control catalogue (spec K1.1 to K1.3)."""

from __future__ import annotations

from dataclasses import replace

import pytest

from app.ha.controls import ControlSpec, build_controls
from app.modbus.boards import PROFILES
from app.modbus.boards.mwh298 import PROFILE as MWH298
from app.modbus.boards.mwh366 import PROFILE as MWH366
from app.modbus.model import BoardProfile, Verification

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
    assert specs["operating_mode"].options == ("auto", "heating", "cooling")
    assert specs["power_mode"].component == "select"
    assert specs["power_mode"].options == ("smart", "silence", "super_silence", "turbo")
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
