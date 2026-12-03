## Decisions

- **`STANDARD_KEYS` in `app/ha/catalogue.py`.** It holds `inlet_temp`, `outlet_temp`, `ambient_temp`, `compressor_current`, `running`, `defrosting`, `power`, `operating_mode`, `power_mode` and the three setpoints. The last six are standard only while they are kept (8.7). A register entity not in the set gets `category="diagnostic"`. The extras `compressor_power_est`, `fault`, `fault_description` and `fault_active` stay standard.
- **`CONTROLLED_KEYS`** holds `power`, `operating_mode`, `power_mode`, the setpoints and `setpoint_by_operating_mode.values()`. `build_catalogue` skips a register in this set when `profile.may_write(key)` is true. This is the same condition `build_controls` uses, so a control exists exactly when the sensor is skipped. `superseded_discovery_topics(profile, node)` returns the discovery topics of the skipped sensors. `HaBridge._publish_discovery` clears them with an empty retained payload, next to the control clearing.
- **Enabled by default:** the existing rule (community evidence, or DIN/OUT, means disabled), except that a key in `STANDARD_KEYS` is always enabled. This only changes `outlet_temp`.
- The catalogue integrity test changes from "every register is catalogued or excluded" to "catalogued, excluded or controlled".

## Files

| Path | Action |
|---|---|
| `app/ha/catalogue.py` | `STANDARD_KEYS`, `CONTROLLED_KEYS`, category and enablement rules, skip controlled keys |
| `app/ha/discovery.py` | `superseded_discovery_topics` |
| `app/ha/bridge.py` | clear the superseded topics in `_publish_discovery` |
| `tests/unit/test_ha_catalogue.py`, `test_ha_discovery.py`, `test_ha_state.py`, `test_ha_bridge.py` | tests |
| `docs/domain-conventions.md`, `README.md` | which entities are standard |
