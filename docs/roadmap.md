# Roadmap

Planned changes, in order. Each becomes an OpenSpec change (`openspec/changes/<name>/`) when it is picked up, and is archived into `openspec/specs/` when done. See `docs/ways-of-working.md`.

| # | Change name | Purpose | Status |
|---|---|---|---|
| 001 | `readonly-probe` | A read-only command-line probe that reads every block through the gateway and prints raw and decoded values, to verify the map on the AXCR21V | done (archived) |
| 002 | `board-profiles` | Board families as selectable profiles (registers, read rules, mode values, faults, write allowlist); an MWH366 profile for the reference unit; the probe reads the selected board | done (archived) |
| 003 | `modbus-client` | Async client: fixed block reads, request spacing, allowlisted writes with read-back, reconnect and backoff | done (archived) |
| 004 | `config-and-state` | Config loading and validation, `AppState`, debounced persistence of settings to `config.yaml` | done (archived) |
| 005 | `poll-loop` | Poll loop, immutable snapshots, command queue | done (archived) |
| 006 | `mqtt-discovery-sensors` | MQTT client, device and discovery payloads, read-only sensors, fault reporting, diagnostic entities, and the settings entities (gateway host and port, poll interval; default 5 s) | done (archived) |
| 006a | `write-check` | A write-check program, built like the probe: write every value of each candidate register, read back twice, restore; the evidence for verifying a profile | done (archived; run on the AXCR21V 2026-12-03) |
| 006b | `verify-mwh366` | Mark `mwh366` verified and give it the `mwh298` write allowlist | done (archived) |
| 007 | `mqtt-controls` | Power, operating mode, power mode and setpoint control from Home Assistant; climate entity | done (archived) |
| 007a | `responsive-controls` | Commands written between polls; read-back published at once | done (archived) |
| 007b | `entity-categories` | Fewer standard sensors, low-level readings as diagnostics, no sensor repeating a control | done (archived) |
| 007c | `friendly-labels` | Human-readable options, presets and names | done (archived) |
| 007d | `poll-schedule` | Start-to-start poll interval, applied live | done (archived) |
| 007e | `device-identity` | Device made by LeRebel103, no app version sensor, version in the log | done (archived) |

All planned changes are done and archived. The first release is `v0.1.0` (2026-12-03).

Spec 001 comes first because every later change depends on knowing the map is right for this pump.

`board-profiles` was added on 2026-11-29, when the reference unit's board turned out to be an MWH366-V9 and not an MWH216 / MWH298 (`docs/hardware/mwh366-v9.md`). It comes before the client so that everything after it is built on the right board's rules. Running the existing probe on the pump does not wait for it: its read shapes are legal on the MWH366.

`write-check` was added on 2026-12-03, before 007: controls need a verified profile, and verifying one needs write evidence that reads cannot give.

008 `diagnostics` was merged into 006 on 2026-12-02: the diagnostic entities share 006's discovery and state code, so a separate change would only split one module. The number is not reused. The poll interval defaults to 5 s (1 to 30 s).
