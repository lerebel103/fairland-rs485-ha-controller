"""The board pages in docs/boards/ must match the profiles in code (B6)."""

import importlib.util
from pathlib import Path

import pytest

from app.modbus.boards import PROFILES

_PATH = Path(__file__).resolve().parents[2] / "scripts" / "render_modbus_map.py"


def _load():
    spec = importlib.util.spec_from_file_location("render_modbus_map", _PATH)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_docs_are_up_to_date():
    mod = _load()
    assert mod.main(["--check"]) == 0, "Run `make modbus-map` and commit docs/boards/"


@pytest.mark.parametrize("profile", PROFILES.values(), ids=list(PROFILES))
def test_every_register_key_appears_on_its_page(profile):
    mod = _load()
    text = mod.page_path(profile).read_text()
    assert [r.key for r in profile.registers if f"`{r.key}`" not in text] == []


def test_every_profile_has_a_page():
    mod = _load()
    assert all(mod.page_path(p).is_file() for p in PROFILES.values())


def test_a_stale_page_is_named(tmp_path, monkeypatch, capsys):
    mod = _load()
    monkeypatch.setattr(mod, "BOARDS_DIR", tmp_path)
    monkeypatch.setattr(mod, "ROOT", tmp_path)
    for profile in PROFILES.values():
        mod.page_path(profile).write_text(mod.render(_template(), profile))
    stale = mod.page_path(PROFILES["mwh298"])
    stale.write_text(stale.read_text().replace("Power switch", "Power switch (edited)"))
    assert mod.main(["--check"]) == 1
    err = capsys.readouterr().err
    assert "mwh298.md is stale" in err
    assert "mwh366.md" not in err


def _template() -> str:
    return "\n".join(
        f"<!-- BEGIN GENERATED: {name} -->\n<!-- END GENERATED: {name} -->"
        for name in ("read_rules", "coil", "discrete_input", "holding", "input", "value_names", "faults")
    )
