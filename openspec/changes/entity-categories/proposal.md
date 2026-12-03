## Why

On the reference unit the device page lists about 30 pump sensors as standard entities. Six of them repeat values that the controls already show. Most of the rest are refrigeration and power-electronics readings that matter only for diagnosis. The maintainer agreed a new split on 2026-12-03: fewer standard sensors, no duplicates, and the low-level readings moved to diagnostics.

This change cannot reach the pump. It only changes which MQTT discovery entities are published, and how they are categorised.

## What Changes

- **Removed when the matching control exists** (`profile.may_write(key)`): the `power` binary sensor and the `operating_mode`, `power_mode`, `target_temp_auto`, `target_temp_heating` and `target_temp_cooling` sensors. Their retained discovery is cleared, so Home Assistant deletes them. An unverified profile (no controls) keeps them.
- **Standard sensors:** inlet, outlet and ambient temperature; compressor current; estimated compressor power; running; defrosting; fault, fault description and fault active. Outlet temperature becomes enabled by default.
- **Diagnostics** (`entity_category: diagnostic`): every other register sensor, including the other temperatures, compressor speed and frequencies, fan speed, expansion valve opening, PFC and supply voltage, compressor demand and restart delay, the setpoint limits, and DIN/OUT. A diagnostic that is enabled today stays enabled, and one that is disabled stays disabled.

## Capabilities

### Modified Capabilities
- `mqtt-publishing`: P8 (entity set).

## Out of Scope

- Renaming entities or changing units.
- The existing diagnostic, config and control entities.
