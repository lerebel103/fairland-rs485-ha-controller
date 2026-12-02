---
name: modbus-register
description: Add or change a heat pump Modbus register, fault code or decode rule. Use when reading a new register, exposing one to Home Assistant, or correcting the map after a probe.
---

# Add or change a register

1. **Choose the board.** Registers belong to one board profile (`mwh366` or `mwh298`). The same address can mean different things on different families, so never copy an entry across. Note whether the entry is in the vendor table, used by a community project, or observed on this pump.
2. **Find the evidence.** Check the board's page `docs/boards/<key>.md` (Sources), `docs/hardware/mwh366-v9.md` and anything in `incoming/`. Note whether the entry is in the vendor table, used by a community project, or observed on this pump.
3. **Edit the code, not the doc tables.** Registers and faults live in the board's profile, `app/modbus/boards/<key>.py`. Set the table, address, codec, unit, raw range and step, evidence and notes.
4. **Leave `app_writable` false.** It marks the intended allowlist, and a profile permits no write until it is verified. Changing either needs an approved OpenSpec change and a deliberate change to the pinned allowlist in `tests/unit/test_boards.py`. Never make forced defrost, factory reset or a service parameter writable.
5. **Respect the bus rules.** Reads follow the profile's read rules (`mwh298`: fixed blocks from labelled first addresses; `mwh366`: up to 8 registers from any first address). If a plan block must fall outside them, record that in the notes and in the verification table; profile construction rejects a plan that breaks the rules.
6. **Add tests**: a decode case in `tests/unit/test_codec.py`, and a case in `tests/unit/test_boards.py` for the new entry (count per table, value names, probe plan if it changed).
7. **Re-render the docs**: `make modbus-map`. Update the prose on the board's page if a reserved range or an open question changed.
8. Run `make check`.
