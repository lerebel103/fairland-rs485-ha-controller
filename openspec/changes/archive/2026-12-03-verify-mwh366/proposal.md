## Why

The `mwh366` register map is now confirmed on the reference unit, a TiLAB AXCR21V with an MWH366-V9 board. Read-only probes (2026-11-29, 2026-12-02) and the write check of 2026-12-03 confirmed it, and the maintainer compared the temperatures with the display. The controller still refuses every write because the profile is marked unverified. Change 007 (`mqtt-controls`) needs it verified.

**This change makes pump writes reachable.** Once `mwh366` is verified, `ModbusClient.write` can write its allowlist. Nothing in the app calls the write path yet, so no write happens until 007 adds the Home Assistant controls.

## What Changes

- **Decision: mark `mwh366` verified** (maintainer approval, 2026-12-03). The Verification table on `docs/boards/mwh366.md` is complete for the AXCR21V. Holding 200 (slave number) and the DIN/OUT functions are recorded as not required: the app never writes the slave number, and DIN/OUT stay disabled-by-default diagnostics.
- **Decision: widen the `mwh366` intended allowlist** from `power` and `power_mode` to also include `operating_mode`, `target_temp_auto`, `target_temp_heating` and `target_temp_cooling`. Every value of every one of these was confirmed by the write check, except turbo (see below). This is the `mwh298` allowlist, at the same addresses.
- **Power mode:** all four values (smart, silence, super silence, turbo) stay valid. Turbo was acknowledged but read back as smart without water flow. Under the maintainer's rule, the mode counts as valid because smart and silence confirm. The board page asks for turbo to be re-checked with flow.
- `mwh298` stays unverified, with its allowlist unchanged.
- Update the pinning tests (`tests/unit/test_boards.py`, `test_model.py`, `test_codec.py`, `test_client.py`), `AGENTS.md` rules 1 and 2, `docs/modbus-map.md`, `docs/design-decisions.md`, `README.md` and the board page.

## Capabilities

### Modified Capabilities
- `board-profiles`: B3.3 (which profiles ship verified) and B4.4 / B4.6 (the `mwh366` allowlist).
- `modbus-client`: C4.6 (which registers each profile can write).

## Out of Scope

- Any code that issues a write. That is 007.
- Service parameters, slave number, forced defrost and factory reset stay off every allowlist.
- Verifying `mwh298`.
