## Why

The register map was checked by reading only. Before any profile can be marked verified, or an allowlist widened, the maintainer needs evidence that each candidate register is what the map says it is when written: the pump accepts the value, reports it back, keeps it, and returns to its original state afterwards. This change adds a write-check program, built like the read-only probe, that produces that evidence as a report and a JSON transcript.

**This change writes to the pump.** It is the first code that issues Modbus writes (function codes 05 and 06) to real hardware, and it does so while the profiles are still unverified. That makes it an explicit, scoped exception to `AGENTS.md` rule 2, as the probe's `--extended` flag is to rule 3. Only the program can use the exception. The controller's write gate (`BoardProfile.may_write`) is unchanged and still refuses every write while a profile is unverified.

## What Changes

- New `python -m app.modbus.write_check HOST`: for each candidate register it reads the original value, writes each test value, reads it back right away and again after a settle time, then writes the original value back and confirms it. On any failure, interrupt or lost connection it still tries to restore every value it changed. It reports per register and saves a transcript.
- **Candidate registers (maintainer decision 2026-12-03):** `power`, `operating_mode`, `power_mode` (all four values: smart, silence, super silence, turbo), `target_temp_auto`, `target_temp_heating`, `target_temp_cooling`. This is the `mwh298` intended allowlist, and on the AXCR21V the same registers exist at the same addresses. The set is hard-coded and pinned by a test. No other register can be written, whatever the arguments.
- New `WriteCheckLink`: the program's only request sender. Like `ReadOnlyLink`, it follows the board's read shapes and 60 ms spacing, and it can also send a single-coil or single-register write, but only to a candidate address.
- `codec.to_raw(register, value)`: the pure conversion split out of `codec.encode`. `encode` keeps its permission check and calls it.
- Amend `AGENTS.md` rule 2, the `live-probe` skill and `docs/modbus-map.md` to name the exception.

## Capabilities

### New Capabilities
- `write-check`: the write-check program, its single sender, candidate set, restore guarantee, report and transcript.

### Modified Capabilities
- None. `readonly-probe` stays read-only, and the controller's write gate and allowlists are unchanged.

## Out of Scope

- Marking a profile verified, or widening an allowlist. The maintainer decides that from this program's output, in a later change.
- Service parameters, slave number (holding 200), forced defrost and factory reset. These are never candidates.
- Running it against the pump. That is the maintainer's step, under the `live-probe` skill.

## Maintainer decisions (2026-12-03)

1. **Power** is tested in either direction, with no extra confirmation. There is no water flow during the test, so the compressor cannot start.
2. **Settle time** defaults to 5 s, adjustable with `--settle`.
3. **Setpoints** are tested across their whole range, one register step at a time (raw step 2, which is 1 °C), not just one step: 68 setpoint writes plus 6 mode and power writes. With 5 s settling the run takes about 7 minutes.
4. **Writes need the pump running.** If power is off, the program switches it on first and off last (W3.7). If switching it on is not confirmed, the others are not tested.
5. **Power mode is judged on smart and silence.** With no water flow, the pump does not take turbo when set from the vendor app. If smart and silence are confirmed, all four power-mode values count as valid for now; turbo and super silence are re-checked with flow later. The program still reports what each value did.
