# Design: poll-loop

## Context

The poll loop is the heartbeat of the application. It sits between the state layer (spec-004: config-and-state) and the Modbus client (spec-003: modbus-client), and will coordinate with MQTT (spec-006–008) and diagnostics (spec-008). It must run asynchronously, handle partial failures gracefully (the reference setup has 4–13 successful blocks out of 26 per poll), and ensure that every snapshot published is immutable and timestamped. Config changes must not interrupt the poll cycle or lose state.

## Decisions

1. **`PollLoop` owns mutable state; snapshots are frozen.** The loop holds a mutable `AppState` instance that it updates on each poll. Every access via `get_state()` returns a copy of the current frozen snapshot. Subscribers are notified of changes with (old_state, new_state) immutable copies. This ensures that MQTT and other consumers always see a consistent, immutable view.

2. **Polling is on a fixed interval from the Config.** The loop reads `poll_interval_s` from the initial `Config` and waits that long between cycles. When a config update arrives via `ConfigUpdater`, the loop registers a callback to receive the updated interval and applies it without stopping the current cycle; if a cycle is in progress, it uses the old interval and picks up the new one on the next cycle. The interval cannot be changed to 0 or negative; validation happens at the Config level (spec-004).

3. **The command queue holds up to 100 entries; a full queue rejects new commands.** Commands are applied in FIFO order on each poll cycle, one per cycle (or all in one pass, depending on implementation choice). If the queue reaches capacity (100 commands), `enqueue_command()` raises `QueueFullError` and returns without enqueuing. The capacity is a constant; tuning it is out of scope. Commands are stored as (key, value) tuples.

4. **Writes are applied sequentially in the same poll cycle after the read.** After `client.poll()` completes, the loop processes up to N pending commands: for each command, it calls `client.write(key, value)`, receives the result (confirmed/mismatch/failed), and updates `AppState.last_write`. If a write fails, the loop logs it and continues to the next write; it does not stop the cycle. Failed writes remain in the app's state for diagnostics (last_write records the failure).

5. **State is published to subscribers after every poll, even if no changes.** Subscribers are callbacks registered with `on_state_changed(callback)`. The loop invokes all callbacks with (old_state, new_state) after the poll and all writes are complete. Callbacks are synchronous and must complete quickly (latency expectations: < 100 ms). If a callback raises an exception, the loop logs it and continues to the next callback (exceptions do not stop the loop or affect state).

6. **Connection loss is handled by the client's reconnect logic.** The `ModbusClient` owns reconnection with exponential backoff. If `poll()` fails (returns a snapshot with `complete=False`), the loop logs the failure, records the connection state in `AppState`, and continues the next cycle. The client will attempt to reconnect on its own schedule.

7. **Error counts are updated but not persisted per-cycle.** The loop maintains counters for poll failures, write failures, and timeouts in `AppState`. These are transient; they reset when the app restarts. The last error is logged with its timestamp and reason (from the snapshot's block results).

8. **Graceful shutdown: `stop()` drains the queue and waits for the current poll.** When `stop()` is called, the loop sets a shutdown flag, finishes the current poll cycle, then exits. All queued commands are discarded without being sent. The queue is not drained; it is emptied. After `stop()` returns, the loop is no longer running and no new state changes will occur.

9. **Config updates are applied atomically via callbacks.** When a config update arrives, the `ConfigUpdater` (spec-004) invokes the loop's callback with (old_config, new_config). The loop reads `new_config.poll_interval_s` and applies it without stopping or restarting the cycle. If the update is invalid (validation failed at the Config level), the callback is not invoked; the loop is never affected by invalid updates.

10. **Stateful retry: if a write's read-back reports mismatch, the loop does not retry in the current cycle.** It records the mismatch in `last_write` and the client's read-back comparison already detected the mismatch. Retry logic (whether to send the write again on the next cycle) is out of scope for this change and will be added in later changes (command queue retry policy, decision 4). For now, the loop records what happened and continues.

11. **Connection state transitions are logged.** When `AppState.connection_state` changes (e.g., from `connected` to `failed`), the loop logs the transition with the reason (from the client, e.g., "gateway unreachable"). Transitions are detected by comparing the state before and after the poll.

12. **Initial state: on startup, `AppState` has no poll snapshot yet, connection is `disconnected`.** The loop starts with `AppState(poll_snapshot=None, connection_state=ConnectionState.disconnected, ...)` and immediately attempts the first poll. After the first successful poll, `connection_state` transitions to `connected` and the snapshot is populated.

## Risks

- **Config updates mid-cycle:** if the interval is changed from 60s to 5s while a 60s cycle is in progress, the loop will apply the new interval on the *next* cycle, not mid-cycle. This is acceptable because polls are independent and the user can tolerate a 60s delay before the new interval takes effect.
- **Callback latency:** slow callbacks will block the entire loop and delay the next poll. Expectations are documented (< 100 ms). If a callback takes longer, the next poll starts late, which may accumulate delay. The solution is to move slow operations (e.g., network I/O in the MQTT callback) to the callback's own thread or task.
- **Command queue overflow:** if the queue fills, commands are rejected. The user will see an error from the MQTT handler (spec-007). The solution is to increase the capacity (tuning, out of scope) or to drain commands faster (more commands per cycle, out of scope).
- **Partial poll results:** a poll may succeed for some blocks and fail for others. `PollSnapshot.complete=False` signals this. Downstream modules must handle `None` values in the snapshot gracefully. The loop does not retry; it reports what it got.

## Files

Read: `app/modbus/client.py` (ModbusClient interface), `app/modbus/model.py` (BoardProfile), `app/config.py` (Config interface), `app/state.py` (AppState, PollSnapshot, ConnectionState, LastWrite), existing `app/main.py` if present.

Change: new `app/control/__init__.py`, `app/control/poll_loop.py`; `app/main.py` orchestration (new or existing); `tests/unit/test_poll_loop.py`; `tests/integration/test_integration.py` (new); `docs/architecture.md`, `docs/roadmap.md`.

## Test strategy

- Unit tests in `tests/unit/test_poll_loop.py` with fake `ModbusClient` and `Config`:
  - Poll cycle: `PollLoop` calls `client.poll()`, receives a snapshot, updates `AppState.poll_snapshot`, invokes callbacks.
  - Command queue: enqueue a command, run a poll cycle, verify `client.write()` was called with the right key and value.
  - Write failure: write fails, state records the failure in `last_write`, loop continues.
  - Connection transitions: poll results show the connection lost, state changes, callbacks are invoked with old and new state.
  - Queue full: enqueue 100 commands, verify the 101st raises `QueueFullError`.
  - Graceful shutdown: call `stop()` while a poll is in progress, verify the loop finishes the current cycle and exits.
  - Config update: register a callback, trigger a config update, verify the loop receives it and applies the new interval.
  - Multiple subscribers: register 3 callbacks, trigger a poll, verify all 3 are invoked in order with the same old/new state.
  - Callback exception: a callback raises an exception, verify the loop logs it and continues to the next callback.

- Integration test in `tests/integration/test_integration.py`:
  - Full end-to-end: create Config, ModbusClient (with a fake Modbus server or mock), AppState, PollLoop, start it in an asyncio task, enqueue a few commands, let it run for 2–3 cycles, verify state is updated, calls were made, verify no unhandled exceptions.

- Error cases (all with fake client):
  - Gateway unreachable: `client.poll()` returns `complete=False` with a block result showing `failed="Connection refused"`. Loop logs the error, state transitions to `failed`, callbacks are invoked.
  - Timeout: `client.poll()` returns quickly with `complete=False` (the client raised a timeout, caught, and returned the partial result). Loop continues.
  - Short reply: `client.poll()` returns `complete=False`. Loop continues.
  - Modbus exception: `client.poll()` returns a block with `exception_code=3` (illegal address). Loop logs it, continues.

## Open questions

- **Commands per cycle:** should the loop apply all queued commands in one poll cycle, or one per cycle? Recommendation: apply all queued commands in one cycle (after the poll), to clear the queue as fast as possible. If that is too many (e.g., 100 writes in 10 seconds would each take 1 second, clogging the cycle), limit to N per cycle (e.g., 10) and retry the rest next cycle.
- **Interval jitter:** should polling happen at a fixed interval (e.g., every 10 seconds at wall-clock times 0, 10, 20, ...) or at a fixed delay between cycles (e.g., 10 seconds after each poll ends)? Recommendation: fixed delay (10 seconds after each poll ends), so that slow polls do not cause cycles to be skipped or delayed.
- **Write retry:** should a failed write be retried on the next cycle, or discarded? Recommendation: out of scope; decision 10 records the current behavior (record and continue). A later change (spec-007 or a dedicated command-retry spec) will add retry logic.
