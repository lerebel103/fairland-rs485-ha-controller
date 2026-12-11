# Domain conventions

Units, signs and naming used across the app. Change them only through an OpenSpec change.

## Units and values

- **Temperatures** are in °C. Raw temperature registers are decoded by `app/modbus/codec.py`; no other code applies the formulas.
- **Setpoints** are whole degrees (raw step 2). Each operating mode has its own setpoint register; the active one follows the operating mode.
- **Compressor current** is in A (raw / 10). **PFC voltage** is in V.
- **Compressor power** is an estimate: `compressor_current × pfc_voltage`, in W. It is apparent power for the compressor only and must be labelled as estimated.
- **Compressor speed** is a percentage. **Compressor frequency** is in Hz. **Fan speed** is in RPM.

## Naming

- Register keys in the board profiles (`app/modbus/boards/`) are the canonical names; a key used by more than one board means the same thing on each. State fields, MQTT topics and entity ids reuse them.
- Operating mode means auto / heating / cooling (holding register 0). Power mode is the speed selection in holding register 1; its values are named per board (`mwh298`: smart / silence / super silence / turbo; `mwh366`: silence / smart / turbo), so never reuse a raw value across boards. Do not call either one just "mode".
- "Fault" covers both failures and protections. The fault table marks which is which.

## MQTT and Home Assistant
Built in `app/ha/`; not yet verified against a real Home Assistant or the pump. Payloads are checked against the documented fields only.
- **Topics.** The prefix is `fairland` and `<node>` defaults to `pool_heat_pump` (config key `device_id`, `[a-z0-9_]{1,32}`).

| Purpose | Topic | Retained |
|---|---|---|
| App availability | `fairland/<node>/availability` | yes |
| Pump availability | `fairland/<node>/pump/availability` | yes |
| Pump state | `fairland/<node>/<component>/<key>/state` | no |
| Fault attributes | `fairland/<node>/sensor/fault/attributes` | no |
| Diagnostic state | `fairland/<node>/diagnostic/<name>/state` | no |
| Setting state | `fairland/<node>/settings/<key>/state` | yes |
| Setting command | `fairland/<node>/settings/<key>/set` | never; a retained command is ignored |
| Discovery | `homeassistant/<component>/<node>_<key>/config` | yes |

- **Retention.** Discovery, availability and settings state are retained. Sensor and diagnostic state is not, so a value never outlives the app. Retained messages use QoS 1, the rest QoS 0. Discovery is left in place on shutdown; only the app availability goes `offline`.
- **Availability.** Two topics, `availability_mode: all`. Pump entities, standard or diagnostic, list both; the app's diagnostics and settings list only the app topic. The app topic carries the last will. The pump topic goes `offline` after 3 consecutive passes with no successful block and `online` on the first pass with one. Sensors also carry `expire_after` of 10 × the poll interval.
- **Labels.** Home Assistant shows MQTT select options, climate presets and enum states exactly as published, so they are labels: the profile's value name with its first letter capitalised (`super silence` becomes `Super silence`). Commands accept the labels only. Climate hvac modes stay Home Assistant's own `off`, `auto`, `heat`, `cool`, which it translates. Entity names carry no board codes (`(AIN1)`, `DIN1`). A raw value with no name is not published.
- **Classes and units.** Each entity takes its device class, state class and unit from the register (°C, A, V, Hz, %, RPM). Compressor power is `apparent_power` in VA, named "Compressor power (estimated)", and exists only when current and PFC voltage were both read. Operating mode, power mode and fault are `enum` sensors; power, running and fault active use `power`, `running` and `problem`.
- **Entity ids.** Discovery sets `default_entity_id` as `<component>.<node>_<key>`, with `unique_id` `fairland_<node>_<key>`. `object_id` is not used: Home Assistant 2026.4 ignores it.
- **Disabled by default.** The `din*` and `out*` bits and registers whose evidence is community only.
- **Fault.** The fault sensor shows the lowest-address active code exactly as the pump's display writes it (`E3`, `Eb`), or `No fault` (not `None`, which Home Assistant reads as unknown). The fault description sensor shows the short name of every active fault, lowest address first, joined with commas (`no flow`), or `No fault`. The fault sensor's attributes list every active fault (code, address, kind, description). Nothing about faults is published for a pass that did not read the fault block.
- **Settings.** Gateway host, gateway port, poll interval, Modbus timeout (s) and Modbus retries are `text` and `number` (box) entities in the `config` category. 
- **Device.** One device per node: manufacturer `LeRebel103` (the author of this software; the pump itself is Fairland-built), model the board profile's label, software version the app version. The `origin` block names the app, its version and the GitHub repository. There is no app version entity. Entities a newer version drops have their retained discovery cleared.
- **Pump entities.** Sensors, binary sensors and diagnostics are read-only. Standard (no entity category): inlet, outlet and ambient temperature, compressor current, estimated compressor power, running, defrosting, fault, fault description and fault active. Every other register reading is `entity_category: diagnostic` but keeps its pump state topic (`fairland/<node>/sensor/<key>/state`) and pump availability; only the app's own diagnostics use `diagnostic/<name>/state`. When a control exists for power, operating mode, power mode or a setpoint, that register has no sensor, and its old discovery topic is cleared with an empty retained payload.
- **Controls.** Only for keys the selected profile may write (`BoardProfile.may_write`), so none while a profile is unverified. A `switch` for power, `select` for operating mode and power mode (option labels as above), a `number` (box, 1 °C step) per setpoint, and one `climate` entity when power, operating mode, power mode and every setpoint are allowed. Commands go to `fairland/<node>/control/<key>/set` (climate: `control/climate/mode|temperature|preset/set`), are never retained, and a retained one is ignored. `ON`/`OFF` only for the switch. Control state is on `control/<key>/state` and comes from the pump, never from the command: the write's read-back is published at once, and every poll republishes it. There is no optimistic state. Climate hvac modes are `off` (power false), `auto`, `heat`, `cool`; target temperature is the setpoint for the current operating mode; current temperature is `inlet_temp`; presets are the four power modes.
## Modbus

- Addresses are zero-based protocol addresses, as written in the vendor table.
- The pump is unit id 1. The gateway speaks Modbus TCP to the app and RTU to the pump.
- Bus rules and the write policy are in `docs/modbus-map.md`; each board's registers are in `docs/boards/<key>.md`.

## Site

- Timezone is Australia/Perth (UTC+8); `docker-compose.yml` sets `TZ`. Log and persist timestamps in UTC.
