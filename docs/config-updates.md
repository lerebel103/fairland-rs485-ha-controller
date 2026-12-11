# Config Updates

Runtime configuration updates allow Home Assistant to change the application's behavior without restarting. This document describes how config updates flow through the system, which fields can be updated, and how errors are handled.

## Overview

The application starts with a frozen `Config` object, loaded and validated from `config.yaml`. At runtime, modules (primarily the MQTT layer) can request config changes via `ConfigUpdater.update_config()`. The updater validates the change, applies it atomically to all subscribers via registered callbacks, and persists the change to `config.yaml` with a debounce delay.

## Flow

```
Home Assistant (command)
  ↓
app/ha/ (MQTT handler, 006–008)
  ↓
ConfigUpdater.update_config(merged_config)
  ↓
Validation (same rules as startup)
  ↓
Atomic application + all callbacks invoked
  ↓
Persistence.queue_save() (debounced, 5s default)
```

1. Home Assistant publishes a config update message to the MQTT topic (defined in future change 006–008).
2. The MQTT handler in `app/ha/` parses the message and calls `ConfigUpdater.update_config()` with a new `Config` object.
3. `ConfigUpdater` validates the config using the same rules as startup (`load_config()`). If validation fails, an error is returned and nothing is changed.
4. If validation succeeds, the updater invokes all registered callbacks with (old_config, new_config). Callbacks must complete within 100 ms.
5. The updated config is immediately available via `ConfigUpdater.get_config()`.
6. `Persistence.queue_save()` is called to write the change to `config.yaml` on a debounce timer (5 seconds default). Multiple updates within the window restart the timer; only one write occurs after the quiet period.

## Updatable Fields

Only user-configurable fields that do not affect startup topology are updatable:

| Field | Type | Range | Note |
|---|---|---|---|
| `control.poll_interval_s` | int | 1 to 30 (default 5) | Polling frequency in seconds |
| `control.heating_target_c` | float | board-dependent | Heating setpoint in °C |
| `control.cooling_target_c` | float | board-dependent | Cooling setpoint in °C |
| `gateway_host` (`modbus.host`) | str | non-empty, TCP mode only | Gateway address; the client switches to it live |
| `gateway_port` (`modbus.port`) | int | 1 to 65535, TCP mode only | Gateway port; the client switches to it live |
| `modbus_timeout` (`modbus.timeout`) | float | 0.2 to 30 s (default 0.5), both modes | Reply timeout; the client closes the link and the next read uses the new value |
| `modbus_retries` (`modbus.retries`) | int | 0 to 5 (default 2), both modes | Times a failed read is repeated; applies from the next read, the link stays open |

Non-updatable (require restart):
- `broker.*`: connection to MQTT would need re-establishment
- `modbus.unit_id`, `modbus.framing` and every serial field
- `board.profile`: register map is loaded at startup

## Update Message Format

Updates are sent as a JSON object containing only the fields to change. Fields not present retain their current values.

```json
{
  "poll_interval_s": 15,
  "heating_target_c": 28,
  "cooling_target_c": 20
}
```

## Example Requests

### Change poll interval
```json
{
  "poll_interval_s": 20
}
```

### Change heating setpoint
```json
{
  "heating_target_c": 30
}
```

### Change all three
```json
{
  "poll_interval_s": 30,
  "heating_target_c": 28,
  "cooling_target_c": 18
}
```

## Validation and Error Handling

Updates are validated using the same rules as startup config loading:

- `poll_interval_s` must be an integer from 1 to 30
- `gateway_host` and `gateway_port` are rejected in serial mode
- Temperature setpoints must be within the board's allowed range
- Out-of-range values raise `ConfigError`

If validation fails:
1. No fields are changed (atomic failure)
2. The error is logged (at WARN level in `Persistence`, or INFO in validation)
3. An error response is sent back to Home Assistant (details in MQTT layer, 006–008)
4. Registered callbacks are **not** invoked

## Atomicity

Either all fields in an update are applied or none are. There is no partial update.

```python
# Example: if one field is invalid, nothing changes
old_config = Config(poll_interval_s=10, heating_target_c=28, cooling_target_c=20)
update = {"poll_interval_s": 20, "heating_target_c": 100}  # 100°C is out of range

try:
    new_config = ConfigUpdater.update_config(update)
    # Raises ConfigError; old_config is unchanged
except ConfigError:
    # Both poll_interval_s and heating_target_c retain their old values
    pass
```

## Persistence and Durability

Changes are persisted to `config.yaml` after a 5-second quiet period. The write includes only the persistent fields: `control.poll_interval_s`, `control.heating_target_c`, `control.cooling_target_c` and, in TCP mode, `host` and `port` of the `modbus` section (or of the `gateway` section in a file that has no `modbus` section).

**Timing**:
- Change received at `t=0`
- Write scheduled for `t=5`
- Another change at `t=4` → timer restarts; write now scheduled for `t=9`
- After `t=9` with no new changes, file is written

**Failure handling**:
If `config.yaml` write fails (permissions, disk full, file locked):
- Error is logged at WARN level
- In-memory config is retained
- **On pod restart, the change is lost** (design risk)

The MQTT layer should log the successful update to Home Assistant; the user can manually reapply if the pod restarts before the write completes.

## Callback Registration and Invocation

Modules register callbacks to react to config changes:

```python
from app.config import ConfigUpdater

updater = ConfigUpdater()

def on_config_change(old_config, new_config):
    # react to changes
    if old_config.control.poll_interval_s != new_config.control.poll_interval_s:
        # reschedule poll loop
        pass

updater.register_callback(on_config_change)
```

**Guarantees**:
- All registered callbacks are invoked synchronously on a successful update
- Callbacks receive (old_config, new_config) with the full objects
- Callbacks must complete within 100 ms
- If a callback raises an exception, the updater catches it and logs a WARNING; other callbacks still run
- Concurrent updates are serialized; callbacks are never invoked concurrently

## Thread Safety

`ConfigUpdater` uses a lock to serialize all updates and callback invocations. If multiple threads or tasks call `update_config()` concurrently, they are queued and processed one at a time.

## Related Documentation

- [Architecture](./architecture.md): system diagram and module roles
- [Domain Conventions](./domain-conventions.md): naming and units
- [Design Decisions](./design-decisions.md): reasoning behind config architecture decisions (decisions 2, 3, 7, 8, 9)
