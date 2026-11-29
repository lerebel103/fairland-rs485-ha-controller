# Tasks

Implement in order, test-first. Tick a task when its verify commands pass; every task ends with `make check` green. Scenario numbers: `B` refers to `specs/board-profiles/spec.md`, `R` to `specs/readonly-probe/spec.md`.

Read only `design.md`, the delta specs, this file and the files listed in the design's "Files" section.

## 1. Model

- [ ] 1.1 Create `app/modbus/model.py` with the moved types (`Table`, `Codec`, `Evidence`, function-code maps, `Register` with `zero_means_unsupported`, `FaultKind`, `Fault`) and the new `BlockDef`, `ReadRules`, `TextField`, `Verification`, `BoardProfile`. Leave `registers.py` and `faults.py` in place, importing the moved types from `model.py` so nothing else breaks. Tests in `tests/unit/test_model.py`: `ReadRules` allow/deny cases for a fixed-3 and a max-8 rule set; one failing construction per B2 case; `may_write` false when unverified and true only for intended keys when verified. Covers B2.1–B2.5, B3.1, B3.2. Verify: `uv run pytest tests/unit/test_model.py -q`, `make check`.

## 2. Board profiles

- [ ] 2.1 Create `app/modbus/boards/mwh298.py` from the current `REGISTERS` and `FAULTS`, per the design. Tests in `tests/unit/test_boards.py`: register count per table (3, 18, 14, 21); intended allowlist pinned; read rules; extended plan; value names; 36 faults; unverified. Covers B5.1–B5.4, B3.3. Verify: `uv run pytest tests/unit/test_boards.py -q`, `make check`.
- [ ] 2.2 Create `app/modbus/boards/mwh366.py` per the design. Tests: read rules; unit id default and range; `power_mode` range and names; intended allowlist exactly `power` and `power_mode`; `unit_id`, `forced_defrost`, `factory_reset` not on it; probe plan in order; empty extended plan; unverified. Covers B4.1–B4.5, B3.3. Verify: as 2.1.
- [ ] 2.3 Create `app/modbus/boards/__init__.py` with `DEFAULT_BOARD`, `PROFILES`, `get_profile`. Tests: exactly two keys in order; default `mwh366`; unknown key raises with the known keys in the message; the hypothesis property over plan counts. Covers B1.1–B1.3. Verify: as 2.1.

## 3. Codec and faults

- [ ] 3.1 Change `codec.encode` to `(profile, key, value)` and `decode_faults` to take the table and start. Update `tests/unit/test_codec.py` and `test_faults.py` per the design's test strategy (verified copy for the existing encode cases; shipped profiles refuse every encode). Covers B3.1, B3.2, B3.4. Verify: `uv run pytest tests/unit/test_codec.py tests/unit/test_faults.py -q`, `make check`.

## 4. Probe on profiles

- [ ] 4.1 `readonly_link.py`: explicit `BlockSpec.count`, `min_gap_s` constructor argument, imports from `model.py`. Update `tests/unit/test_readonly_link.py` and `fakes.py`; add a case reading 8 registers and a case with a custom gap. Covers R3.1, R3.4. Verify: `uv run pytest tests/unit/test_readonly_link.py -q`, `make check`.
- [ ] 4.2 `probe.py`: plans from the profile, `run_probe(profile=...)`, `ProbeRun.board`, `--board`, unit id default and range from the profile, the `--extended` check. Tests in `tests/unit/test_probe.py`: default board is `mwh366` and its requests are the B4.5 plan with counts 48 and 8; `--board mwh298` sends today's plan; unknown board returns 2 listing the boards and opens nothing; unit id 17 is rejected for `mwh366` and accepted for `mwh298`; `--extended` with `mwh366` returns 2 and opens nothing; `--help` lists the boards. Covers R1.2, R1.3, R1.7, R3.1, R3.2, R6.2, R6.6, R11.1. Verify: `uv run pytest tests/unit/test_probe.py -q`, `uv run python -m app.modbus.probe --help`, `make check`.
- [ ] 4.3 `probe_report.py`: `render_report(run, profile)`, the board line, profile-driven names, faults, summary, text and raw fields; transcript version 2 with `board`. Tests in `tests/unit/test_probe_report.py`: the pinned `mwh298` report equals today's plus the board line; an `mwh366` run shows `not defined for this board`, omits undefined summary items, prints raw bits for discrete input block 48 and raw-only lines for unmapped registers, and prints no text or raw fields; transcript keys and version. Update `probe.py`'s call sites. Covers R8.1, R11.2–R11.5. Verify: `uv run pytest tests/unit/test_probe_report.py tests/unit/test_probe.py -q`, `make check`.

## 5. Remove the old map and regenerate the docs

- [ ] 5.1 `scripts/render_modbus_map.py`: render per board into `docs/boards/<key>.md`; create both pages with their hand-written parts and markers; slim `docs/modbus-map.md` per the design; update `tests/unit/test_modbus_map_doc.py` (stale page is named; every register key of each profile appears on its page). Run `make modbus-map`. Covers B6.1, B6.2. Verify: `uv run pytest tests/unit/test_modbus_map_doc.py -q`, `make check`.
- [ ] 5.2 Delete `app/modbus/registers.py` and `tests/unit/test_registers.py`; reduce `faults.py` to `decode_faults`. Confirm with `grep -rn "modbus.registers\|FAULT_BLOCK_START\|APP_WRITABLE_KEYS" app scripts tests` returning nothing. Verify: `make check`.

## 6. Documentation

- [ ] 6.1 Update the documents listed in the design's "Files" section: `AGENTS.md` safety rule 1 (intended allowlist per profile, gated on verification; the pinning tests are in `tests/unit/test_boards.py`) and rule 3 (bus rules are the selected board's; `--extended` is the `mwh298` exception) and its "Where knowledge lives" rows; `docs/architecture.md` (profiles in `app/modbus/boards/`); `docs/design-decisions.md` (the Decisions of this design; "the register map is code" now names the profiles); `README.md` ("Verifying your heat pump" shows `--board`); the `live-probe` and `modbus-register` skills and their `.kiro` copies (registers live in a board profile; choose the board; outcomes unchanged); `openspec/config.yaml` context; `.github/copilot-instructions.md` (allowlist and read-shape lines refer to the selected profile). Verify: `make check`.

## 7. Final check

- [ ] 7.1 Run `make check`; the coverage floor in `pyproject.toml` is unchanged and met. Run `npx -y @fission-ai/openspec@latest validate board-profiles` and fix anything it reports. Verify: both commands succeed.
