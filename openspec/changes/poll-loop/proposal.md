# Proposal: poll-loop

## Why

The controller needs a background task that polls the heat pump on a regular interval, applies queued commands from Home Assistant, and publishes immutable snapshots to downstream modules (MQTT, diagnostics). This is the heartbeat that keeps the app connected and the state current. The poll loop orchestrates the client (spec-003: modbus-client), state management (spec-004: config-and-state), and later the MQTT publisher (spec-006–008). Until this change, there is no way to run the app end-to-end, and every later change depends on this one.

**This change can reach the pump** (polls on every cycle). Polling is read-only but requires the user's go-ahead in the current session per AGENTS.md's live-hardware rule, even for reads. Writes use the client's allowlist and are subject to spec-003 and the pump's verification status.

## What Changes

- New `app/control/poll_loop.py`: an async `PollLoop` class with
  - constructor takes a `ModbusClient`, a `Config` (read-only), and an `AppState` to mutate.
  - `run()` starts the polling cycle: on the configured interval, call `client.poll()`, receive a `PollSnapshot`, apply any pending commands from the queue, build a new frozen `AppState`, notify subscribers of state changes, repeat.
  - `enqueue_command(key: str, value)`: add a command to a queue; the loop picks it up and applies it on the next cycle via `client.write()`. If the queue is full (capacity > 100 commands), reject the new command and raise `QueueFullError`.
  - `get_state() -> AppState`: return the current immutable state snapshot for publishing.
  - Subscribers: modules can register callbacks via `on_state_changed(callback)` to be notified when the state changes (poll result, write succeeded/failed, connection lost). Callbacks are invoked synchronously with (old_state, new_state).
  - Graceful shutdown: `stop()` stops the loop, waits for the current poll to finish, drains the queue (all queued writes are discarded), and returns.
  - Config changes: re-read the poll interval from `Config` when a config update arrives; handle the update gracefully by updating the interval mid-cycle without losing a poll.
- Extend `app/main.py` or create `app/app.py` to orchestrate: create `Config` (from env or file), create `AppState`, create `ModbusClient`, create `PollLoop`, subscribe MQTT and diagnostic modules, start the loop, and handle shutdown.
- Error handling: gateway unreachable (reconnect and backoff via client), timeout (count and continue), short or malformed reply (log and retry), Modbus exception (log the exception code, increment error counter, retry on next cycle).
- Tests: poll cycle with successful snapshot, write command queued and applied, write fails and state reflects the failure, connection lost and reconnect, queue full rejects command, graceful shutdown drains queue, config update changes poll interval.

## Capabilities

### New Capabilities
- Poll loop with configurable interval and command queue
- State change notifications via callbacks
- Graceful shutdown with queue draining
- Mutable AppState with immutable snapshots published to downstream modules
- Error counting and retry logic

## Impact

- Code: new `app/control/__init__.py` and `app/control/poll_loop.py`; `app/main.py` or `app/app.py` orchestration; `tests/unit/test_poll_loop.py` and `tests/integration/test_integration.py`; `config.yaml` already has `poll_interval_s` from spec-004.
- Docs: `docs/architecture.md` (control module, poll loop), `docs/roadmap.md` (spec-005 status).
- No new dependencies.

## Out of scope

- MQTT publishing (spec-006–008).
- Home Assistant integration of commands (spec-007).
- Diagnostics entities (spec-008).
- Live hardware runs (need the user's go-ahead per `live-probe`).
