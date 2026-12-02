# Spec: config-and-state

## Overview

Configuration loading and runtime state management for the controller. Settings are loaded from `config.yaml` at startup, validated, and held in an immutable `Config` object. Runtime state (poll snapshots, connection state, last write result) is held in a frozen `AppState` dataclass that the poll loop updates and the MQTT layer publishes from. Control setpoints and poll interval can be changed from Home Assistant and are persisted to `config.yaml` on change, debounced to avoid write storms.

## Requirements

### Configuration

#### R1: Config file format and location
- Settings are in a YAML file at `/app/config.yaml` (or path set by `CONFIG_PATH` environment variable for testing).
- File is required; missing file raises `FileNotFoundError` before the app starts.

#### R2: Required config fields
- Broker section: `host` (required, string)
- Broker section: `port` (optional, int, default 1883, range 1–65535)
- Broker section: `username` (optional, string)
- Broker section: `password` (optional, string)
- Gateway section: `host` (required, string)
- Gateway section: `port` (optional, int, default 4196, range 1–65535)
- Gateway section: `unit_id` (optional, int, default 1, range 1–247)
- Gateway section: `framing` (optional, enum `RTU_OVER_TCP` or `TCP`, default auto-detect)
- Board section: `profile` (optional, string, one of the keys in `app/modbus/boards/`, default `mwh366`)
- Control section: `poll_interval_s` (optional, float, default 10, must be > 0)
- Control section: `heating_target_c` (optional, float, default from board profile)
- Control section: `cooling_target_c` (optional, float, default from board profile)

#### R3: Config validation
- Required fields (broker host, gateway host) are present and non-empty strings.
- Port numbers are integers in range 1–65535.
- Board profile key is a known profile in `app/modbus/boards/`.
- Framing is a valid enum value.
- Poll interval is a positive number.
- Temperature setpoints are within the board's allowed range (from `BoardProfile`).
- If any validation fails, raise `ConfigError` with the field name and reason; the error message must be clear enough for the user to fix the config and restart.

#### R4: Config defaults
- Broker port: 1883
- Gateway port: 4196
- Gateway unit_id: 1
- Gateway framing: auto-detect (try RTU_OVER_TCP first, fall back to TCP)
- Board profile: `mwh366`
- Poll interval: 10 seconds
- Temperature setpoints: board defaults

### Runtime State

#### R5: AppState immutability
- `AppState` is a frozen dataclass. After creation, its fields cannot be changed.
- Changing a setting (e.g., user updates a setpoint) creates a new `AppState` instance with the new value.

#### R6: Poll snapshot
- `PollSnapshot` holds the last poll result: raw register values by key (or omitted if the block failed), block results, timestamp in UTC, and a `complete` flag.
- Timestamps are in UTC.
- Register values are raw (not scaled or decoded).
- A failed block's registers are absent from `values`.

#### R7: Connection diagnostics
- `ConnectionState` enum: `disconnected`, `connecting`, `connected`, `failed`.
- `AppState` holds the current connection state and updates on each connection attempt or state change.

#### R8: Last write result
- `LastWrite` holds the register key, attempted value, result (`confirmed | mismatch | failed | none`), and timestamp.
- `AppState.last_write` is `None` if no write has been attempted.

### Persistence

#### R9: Debounced persistence
- When a setting changes (e.g., user sets a temperature in Home Assistant), it is queued for persistence.
- The debounce delay is 5 seconds (configurable in `Persistence` constructor).
- If another setting changes within the delay, the timer restarts.
- After the delay expires with no new changes, the updated `config.yaml` is written.
- The write includes only the persistent fields: broker credentials (if changed), control setpoints, poll interval. Static settings (profile, gateway) are not re-written.

#### R10: Persistence error handling
- If the write to `config.yaml` fails (permissions, disk full, file locked), the error is logged at WARN level.
- The error does not raise an exception; the in-memory state is retained.
- On pod restart, the lost change is gone (design risk).

#### R11: YAML validity
- Written config is valid YAML and parses without error.
- Existing keys and structure are preserved; only the persistent fields are updated.

### Runtime Config Updates

#### R12: Config update validation
- Config updates are validated using the same rules as startup config loading (R3).
- Updates are provided as a partial dict: only fields to be changed need to be present.
- Unspecified fields are retained from the current config.
- If validation fails (invalid port, unknown board, out-of-range setpoint), the update is rejected and no fields are changed (atomic failure).
- A `ConfigError` is raised on validation failure.

#### R13: Config update atomicity
- Either all fields in an update are applied together or none are applied.
- Callbacks are invoked only when an update succeeds; on failure, callbacks are not called.

#### R14: Config update callbacks
- Modules can register callbacks via `ConfigUpdater.register_callback(callback)`.
- Callback signature: `callback(old_config: Config, new_config: Config) -> None`
- When a config update succeeds, all registered callbacks are invoked synchronously with the old and new config.
- Callbacks must complete synchronously within reasonable time (< 100 ms).
- Callbacks are invoked in registration order.

#### R15: Config update concurrency
- Multiple config updates can be queued.
- Updates are processed serially in the order received.
- Concurrent `update_config()` calls are protected by a lock; they block until the previous update completes.
- No two updates are applied simultaneously.

#### R16: Updatable fields
- The following fields can be updated at runtime: `poll_interval_s`, `heating_target_c`, `cooling_target_c`.
- Static fields that cannot be changed: `broker` host (blocked; see design risk), `gateway`, `board` profile.
- Future versions may allow selective field updates; for now, all specified fields must be in the updatable set.

## Acceptance Criteria

### Configuration loading
- **A1:** Load a valid `config.yaml` with all required fields → `Config` object is created with all values set.
- **A2:** Load a valid `config.yaml` missing optional fields → defaults are applied, `Config` object is valid.
- **A3:** Load an invalid `config.yaml` (missing required field, malformed YAML, invalid port number) → `ConfigError` is raised with a message naming the field and reason.
- **A4:** Load a `config.yaml` with an unknown board profile → `ConfigError` is raised.
- **A5:** Load a `config.yaml` with a temperature setpoint outside the board's range → `ConfigError` is raised.

### State management
- **A6:** Create an `AppState` with a `Config` and an empty poll snapshot → state is frozen and all fields are readable.
- **A7:** Attempt to modify a field of `AppState` after creation → `AttributeError` or `FrozenInstanceError` is raised.
- **A8:** Create a new `AppState` with one setting changed (e.g., heating setpoint) → the new state has the changed value, the old state is unchanged.
- **A9:** Create a `PollSnapshot` with partial results (some blocks succeeded, some failed) → `values` contains only the keys of successful blocks, `complete` is `False`.

### Persistence
- **A10:** Call `Persistence.queue_save(config)` once → after 5 seconds (or configurable delay), `config.yaml` is updated with the new values.
- **A11:** Call `Persistence.queue_save(config)` three times within 5 seconds → `config.yaml` is written exactly once, 5 seconds after the last call.
- **A12:** Call `Persistence.queue_save(config)` with a read-only `config.yaml` → no exception is raised; the error is logged at WARN and the in-memory state is retained.

### Runtime Config Updates
- **A13:** Call `ConfigUpdater.update_config()` with a valid partial update (e.g., new poll interval) → the update is applied atomically, all callbacks are invoked with old and new config, and the method returns `True`.
- **A14:** Call `ConfigUpdater.update_config()` with an invalid update (e.g., poll interval = 0 or unknown board) → the update is rejected, no fields change, callbacks are not invoked, and the method returns `False`.
- **A15:** Register two callbacks, then call `ConfigUpdater.update_config()` with valid data → both callbacks are invoked in registration order with the same old and new config.
- **A16:** Call `ConfigUpdater.update_config()` with an updatable field (poll interval) → the field is updated and persisted on the next debounce write.
- **A17:** Call `ConfigUpdater.update_config()` with a non-updatable field (board profile) → the update fails with `ConfigError`, citing that the field is static.

## Error Handling

- **Config loading errors** are fatal: the app stops before starting any service.
- **Config.yaml write errors** are logged at WARN: the app continues; the user must fix the config manually or accept the loss on restart.
- **Config update errors** (validation failure) are logged at WARN and do not change state; the calling handler (future MQTT layer) sends an error response.
- **Invalid command values** (e.g., setpoint out of range) are rejected before changing state; that is change 007.

## Notes

- This spec covers config loading at startup, debounced persistence to disk, and runtime config updates via the `ConfigUpdater` callback mechanism.
- MQTT command parsing and integration (which calls `ConfigUpdater.update_config()`) is out of scope; that is change 006–008.
- Settings take effect after a successful update; the poll loop and other modules react via callbacks.
- Validation of gateway connectivity is out of scope; it happens when the client connects (change 003).
