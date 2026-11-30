## Why

The reference unit's control board is an MWH366-V9 (`docs/hardware/mwh366-v9.md`). Fairland publishes a separate Modbus protocol for the MWH366 / MWH367 / MWH381 family, and it differs from the MWH216 / MWH298 table the project's map was built from: register reads may be up to 8 long, the slave address is configurable, and holding register 1 uses different values for the same modes. A single hard-coded map can no longer be right for the board we target, and writing with the wrong family's values would select the wrong mode.

This change can reach the pump: it alters which read requests the read-only probe sends. It adds no write path.

## What Changes

- Introduce **board profiles**: one immutable description per board family holding its registers, read rules, mode value names, faults, probe read plan and intended write allowlist.
- Add a profile for **MWH366 / MWH367 / MWH381** (`mwh366`), containing only what the vendor protocol header confirms, and make it the default.
- Move the existing map into a profile for **MWH216 / MWH298** (`mwh298`), unchanged in content.
- **Gate writes on verification**: a profile marked unverified permits no write at all, whatever its intended allowlist. Both profiles start unverified.
- The **probe selects a board** with `--board` (default `mwh366`) and takes its read plan, block sizes, unit id default and range, labels and mode names from that profile. Its report and transcript name the board.
- **BREAKING** (internal): `app/modbus/registers.py` is removed; `codec.encode` takes a profile and a key.
- Generated register documentation becomes one page per board under `docs/boards/`.

### Out of scope

- The full MWH366 register table. It is not yet available; entries are added later through the `modbus-register` skill as the probe and the vendor document confirm them.
- Any Modbus write, and marking any profile verified.
- A probe option to scan arbitrary register ranges.
- Selecting the board from `config.yaml`; that belongs to `config-and-state`.
- Auto-detecting the board.

## Capabilities

### New Capabilities

- `board-profiles`: the registry of board families and what each profile must contain and guarantee.

### Modified Capabilities

- `readonly-probe`: board selection; read shapes, plan, unit id and labels come from the selected profile; the transcript records the board.

## Impact

- Code: `app/modbus/` (new `model.py`, `boards/`; changed `codec.py`, `faults.py`, `readonly_link.py`, `probe.py`, `probe_report.py`; removed `registers.py`), `scripts/render_modbus_map.py`, tests.
- Docs: `docs/boards/`, `docs/modbus-map.md`, `docs/architecture.md`, `docs/design-decisions.md`, `AGENTS.md` (safety rules 1 and 3 reworded per profile), `README.md`, the `live-probe` and `modbus-register` skills, `openspec/config.yaml`.
- Write allowlist: not widened. The intended allowlist of `mwh298` is unchanged, and `mwh366` intends only power and fan speed selection. Neither is active while its profile is unverified. This strengthens safety rule 2 by enforcing it in code.
- Safety rule 3: for `mwh366` the vendor allows any first address for register reads of up to 8, so its probe plan needs no exception. The `--extended` exception remains specific to `mwh298`.
