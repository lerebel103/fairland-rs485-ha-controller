## Why

Home Assistant can read the pump (change 006) but not control it. This change lets Home Assistant switch the pump on and off and change the settings the board's intended write allowlist already permits.

**This change can reach the pump.** A command from Home Assistant is queued in the poll loop and written through `ModbusClient.write`. It does so only for a profile marked verified (`BoardProfile.may_write`). `mwh366`, the reference unit's board, is verified with power, operating mode, power mode and the three setpoints (change `verify-mwh366`, 2026-12-03), so this change is the first to write to the reference pump.

## What Changes

- New `app/ha/controls.py`: control entities derived from the selected profile's intended allowlist, command validation, and hand-off to the poll loop's command queue.
- Control entities are published only when `profile.may_write` is true for their key: a `switch` for `power`, `select` entities for `operating_mode` and `power_mode`, a `number` per setpoint, and one `climate` entity (hvac mode, current and target temperature, preset from `power_mode`) when every key it needs is allowed. On the verified `mwh366` that is all of them.
- State of every control comes from the next poll (read-back), never from the command. A rejected or failed command changes nothing.
- A command port (`CommandPort.enqueue_all`) replaces the "no pump control" rule of the bridge. `app/ha/` still imports no codec, client or `write_*`.
- The poll loop accepts decimal command values (setpoints are in degrees C).

## Capabilities

### New Capabilities
- `mqtt-controls`: control entities, command validation and queueing, gating on verification.

### Modified Capabilities
- `mqtt-publishing`: P10 "No pump control" becomes "No direct pump access".
- `poll-loop`: queued command values may be decimals (L3).

## Out of Scope

- Widening an allowlist or verifying a profile (done in `verify-mwh366`).
- Service parameters, slave number, defrost, factory reset.
- Optimistic state, command retries, scheduling, a custom Home Assistant integration.

## Maintainer decisions (2026-12-03)

- All four power modes are offered, on the select and as climate presets. Turbo is not taken without water flow; the state shows what the pump reports (K7).
- The climate entity is built from what the profile allows, not from the board name.
- The pump only takes writes while it runs: an hvac mode other than `off` switches power on before writing the mode (K5.3). A setpoint or power-mode change while the pump is off is still sent; the read-back shows whether it took.

## Impact

`app/ha/` (bridge, discovery, topics, ports, new `controls.py`), `app/control/poll_loop.py` (value type), `app/main.py` (adapter), docs and tests. Safety review (`safety-reviewer`) is required before the PR.
