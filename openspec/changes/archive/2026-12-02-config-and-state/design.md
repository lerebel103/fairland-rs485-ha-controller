# Design: config-and-state

## Context

The app starts with read-only probe logic and grows a poll loop (005) that needs settings to fetch from somewhere and state to hold poll results. MQTT (006–008) needs to know what to publish. Commands (007) need to persist setpoints to survive restarts. All of this requires a source of truth for config (never changing after startup) and mutable state (snapshots, writes in flight, current settings).

## Decisions

1. **`AppState` is a frozen dataclass, immutable for the poll loop and publishing.** It holds a read-only snapshot taken at a point in time (poll result, timestamp), the current settings that may be changed by commands (mutable; a fresh frozen copy is created when any changes), and diagnostics (last write, connection state). The poll loop (005) reads it, the control layer writes it. The MQTT layer (006) reads and publishes from it. The command handler (007) enqueues changes; the control layer applies them and creates a new frozen state.

2. **Config is loaded once at startup, validated, with defaults for optional fields.** `Config` is a frozen dataclass: broker (host, port, username, password), gateway (host, port, unit id, framing), board (profile key), poll interval in seconds, control setpoints (default temperature targets). Missing required fields (broker host, gateway host) raise `ConfigError` before anything starts. Optional fields have sensible defaults: broker port 1883, gateway port 4196, unit id 1, RTU framing auto-detect, `mwh366` board, poll interval 10 s, temperature setpoints from the board default range.

3. **Settings are persisted to `config.yaml` on change, debounced to avoid write storms.** A `Persistence` helper keeps a 5-second timer; when a setting changes (e.g., user sets a setpoint in Home Assistant), it queues the write, restarts the timer, and after 5 seconds with no new changes it writes the YAML file. If the write fails (permissions, disk full), the error is logged and the in-memory state stays. Settings that never change between restarts (profile, board) are not persisted; control setpoints and poll interval are.

4. **`PollSnapshot` is a frozen view of the last poll.** It is owned by `AppState` and updated by the poll loop (005). It includes raw register values per key (or `None` if the register's block failed), the block results and timestamp. The control layer reads this to decide whether to retry a write that may have failed, and publishes it to MQTT.

5. **Connection state and last-write diagnostics are held by AppState.** `ConnectionState` enum: `disconnected`, `connecting`, `connected`, `failed` (with reason). `LastWrite` holds the key, attempted value, result (`confirmed | mismatch | failed | none`) and timestamp.

6. **Values are never scaled or decoded in state.** `AppState` and `PollSnapshot` hold raw values and block results only; scaling and decoding happen in the codec (input) and presentation (output to MQTT). The snapshot is the single source of truth for what the pump last reported.

7. **Config updates are signaled via MQTT and validated before application.** When Home Assistant sends a config update (e.g., new poll interval, new setpoint defaults), the MQTT handler parses and validates it against the same rules as startup config (port ranges, board profile, temperature ranges, etc.). If valid, a callback mechanism notifies all interested modules (poll loop, state manager) so they can re-read or re-apply the config. If invalid, an error response is sent back and the in-memory config is unchanged. Config updates are atomic: either all fields succeed or none are applied.

8. **Modules register callbacks to react to config changes.** The `ConfigUpdater` class maintains a list of callback functions registered by other modules. When a valid update is applied, all callbacks are invoked with the old and new config, allowing the poll loop to adjust its interval, the state manager to update defaults, etc. Callbacks are synchronous and must complete quickly.

9. **Config updates are queued and applied serially to avoid race conditions.** If multiple updates arrive via MQTT before one is applied, they are queued and processed in order. A lock prevents concurrent state corruption.

## Risks

- Config must be valid at startup or the pod fails to start. Validation errors must be clear (line number, missing field name, reason) so the user can fix `config.yaml` quickly.
- Debounce timing: too short and `config.yaml` thrashes; too long and a setpoint change is not persisted if the pod restarts within the window. 5 seconds is a reasonable default; it can be tuned if needed.
- If `config.yaml` write fails (e.g., read-only volume in Kubernetes), the user won't know and a pod restart will lose the setting. Errors are logged at WARN; consider the deployment's logging setup.
- If a config update is applied while the poll loop is running, the loop may see inconsistent state; callbacks handle re-reading config atomically.
- The MQTT topic for config commands must be clearly documented so users do not send invalid commands.

## Files

Read: `config.yaml.example`, `app/modbus/boards/mwh298.py`, `app/modbus/boards/mwh366.py`, `app/modbus/model.py` (BoardProfile schema).

Change: new `app/config.py`, `app/state.py`, `config.yaml` (updated with all settings); `tests/unit/test_config.py`, `tests/unit/test_state.py`; `docs/architecture.md`, `docs/config-updates.md` (new), `docs/roadmap.md`.

## Test strategy

- Config loading: missing file, malformed YAML, missing required field, invalid port number, invalid board profile, invalid framing type, invalid poll interval. Each raises `ConfigError` with a clear message.
- Validation: hostname and port parsing (pymodbus connectivity is not tested; that is integration scope).
- Defaults: all optional fields present with the documented defaults when omitted from the file.
- State snapshots: state is immutable after creation; a new state with changed settings is a fresh frozen copy.
- Persistence: a setting change triggers the debounce timer, multiple changes within the window restart it, the write happens exactly once after the quiet period, YAML is valid and contains the new value.
- Error handling: a failed write is logged but does not raise; the in-memory state persists.

## Open questions

- Should config updates be persisted to disk immediately (write on update) or only via the debounce model (current default)? *Recommendation: persist immediately on successful validation for safety.*
