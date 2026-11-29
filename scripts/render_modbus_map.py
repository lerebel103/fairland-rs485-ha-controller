"""Render the generated register blocks in docs/boards/<board>.md from the board profiles.

Usage:
    uv run python scripts/render_modbus_map.py          # rewrite the generated blocks
    uv run python scripts/render_modbus_map.py --check  # exit 1 if a board page is stale
"""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.modbus.boards import PROFILES  # noqa: E402
from app.modbus.codec import decode  # noqa: E402
from app.modbus.model import READ_FUNCTION_CODE, BlockDef, BoardProfile, Codec, Register, Table  # noqa: E402

BOARDS_DIR = ROOT / "docs" / "boards"

_CODEC_LABEL = {
    Codec.BOOL: "bit",
    Codec.RAW: "raw",
    Codec.TEMP_TYPE1: "temp type 1",
    Codec.TEMP_TYPE2: "temp type 2",
    Codec.DECI: "raw / 10",
}
_NONE_DEFINED = "None defined."


def page_path(profile: BoardProfile) -> Path:
    return BOARDS_DIR / f"{profile.key}.md"


def _range(register: Register) -> str:
    if register.raw_min is None or register.raw_max is None:
        return ""
    text = f"{register.raw_min}–{register.raw_max}"
    if register.codec is not Codec.RAW:
        text += f" ({decode(register, register.raw_min):g}–{decode(register, register.raw_max):g})"
    if register.raw_step != 1:
        text += f", step {register.raw_step}"
    return text


def _write(register: Register) -> str:
    if register.app_writable:
        return "app (intended)"
    return "device only" if register.device_writable else "—"


def render_table(profile: BoardProfile, table: Table) -> str:
    registers = profile.by_table(table)
    if not registers:
        return _NONE_DEFINED
    lines = [
        "| Addr | Key | Name | Decode | Unit | Raw range (decoded) | Write | Evidence | Notes |",
        "|---:|---|---|---|---|---|---|---|---|",
    ]
    for r in registers:
        lines.append(
            f"| {r.address} | `{r.key}` | {r.name} | {_CODEC_LABEL[r.codec]} | {r.unit} | {_range(r)} "
            f"| {_write(r)} | {r.evidence.value} | {r.notes} |"
        )
    return "\n".join(lines)


def render_faults(profile: BoardProfile) -> str:
    if not profile.faults:
        return _NONE_DEFINED
    lines = ["| Addr | Code | Kind | Description |", "|---:|---|---|---|"]
    lines += [f"| {f.address} | {f.code} | {f.kind.value} | {f.description} |" for f in profile.faults.values()]
    return "\n".join(lines)


def render_value_names(profile: BoardProfile) -> str:
    if not profile.value_names:
        return _NONE_DEFINED
    lines = ["| Register | Raw | Name |", "|---|---:|---|"]
    for key, names in profile.value_names.items():
        lines += [f"| `{key}` | {raw} | {name} |" for raw, name in names.items()]
    return "\n".join(lines)


def _plan(blocks: tuple[BlockDef, ...]) -> str:
    return ", ".join(f"{b.table.value} {b.start} ({b.count})" for b in blocks) or "none"


def render_read_rules(profile: BoardProfile) -> str:
    rules = profile.read_rules
    if rules.register_starts is None:
        register_starts = "any"
    else:
        register_starts = "; ".join(
            f"{table.value} {', '.join(str(a) for a in starts)}" for table, starts in rules.register_starts.items()
        )
    register_count = (
        f"exactly {rules.register_max_count}" if rules.register_fixed_count else f"1 to {rules.register_max_count}"
    )
    functions = ", ".join(f"{t.value} {READ_FUNCTION_CODE[t]:02d}" for t in Table)
    rows = [
        ("Read functions", functions),
        ("Bits per coil or discrete input read", str(rules.bit_count)),
        ("Allowed first addresses, coils and discrete inputs", ", ".join(str(a) for a in rules.bit_starts)),
        ("Registers per holding or input read", register_count),
        ("Allowed first addresses, registers", register_starts),
        ("Minimum gap between requests", f"{rules.min_gap_s * 1000:g} ms"),
        (
            "Unit id default and range",
            f"{profile.default_unit_id}, {profile.unit_id_range[0]} to {profile.unit_id_range[1]}",
        ),
        ("Poll plan (table first address (count))", _plan(profile.poll_blocks)),
        ("Probe plan (table first address (count))", _plan(profile.probe_blocks)),
        ("Extended probe plan", _plan(profile.probe_extended_blocks)),
    ]
    lines = ["| Rule | Value |", "|---|---|"]
    lines += [f"| {name} | {value} |" for name, value in rows]
    return "\n".join(lines)


def blocks(profile: BoardProfile) -> dict[str, str]:
    rendered = {"read_rules": render_read_rules(profile)}
    rendered.update({table.value: render_table(profile, table) for table in Table})
    rendered["value_names"] = render_value_names(profile)
    rendered["faults"] = render_faults(profile)
    return rendered


def render(text: str, profile: BoardProfile) -> str:
    """Return *text* with every generated block replaced by the profile's current rendering."""
    for name, body in blocks(profile).items():
        pattern = re.compile(rf"(<!-- BEGIN GENERATED: {name} -->\n)(?:.*?\n)?(<!-- END GENERATED: {name} -->)", re.S)
        if not pattern.search(text):
            raise SystemExit(f"marker for generated block '{name}' not found in {page_path(profile)}")
        text = pattern.sub(lambda m, body=body: m.group(1) + body + "\n" + m.group(2), text)
    return text


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--check", action="store_true", help="do not write; exit 1 if a board page is stale")
    args = parser.parse_args(argv)

    stale: list[Path] = []
    for profile in PROFILES.values():
        path = page_path(profile)
        current = path.read_text()
        updated = render(current, profile)
        if current == updated:
            continue
        if args.check:
            stale.append(path)
        else:
            path.write_text(updated)
    for path in stale:
        print(f"{path.relative_to(ROOT)} is stale. Run: make modbus-map", file=sys.stderr)
    return 1 if stale else 0


if __name__ == "__main__":
    raise SystemExit(main())
