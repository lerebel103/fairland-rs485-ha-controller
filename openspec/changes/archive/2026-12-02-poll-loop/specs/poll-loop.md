# Spec: poll-loop

## Overview

The poll loop is an async task that orchestrates periodic reads from the heat pump, applies queued commands, maintains an immutable `AppState` snapshot, and notifies subscribers of state changes. It bridges the state layer (spec-004) and the Modbus client (spec-003), and will be used by MQTT (spec-006–008) and diagnostics (spec-008) to stay current with the pump's state.

## Requirements

### Core Polling (P1–P4)

- **P1.1 GIVEN** a `PollLoop` created with a `ModbusClient`, `Config`, and `AppState`
  **WHEN** `run()` is called
  **THEN** the loop shall enter a cycle: sleep for `Config.poll_interval_s` seconds, call `client.poll()`, receive a `PollSnapshot`, update `AppState.poll_snapshot` to the new snapshot, and repeat.

- **P1.2 GIVEN** a poll cycle completes with a `PollSnapshot` where `complete=True`
  **THEN** `AppState.connection_state` shall transition to `connected` (if not already), and the timestamp shall be updated to the snapshot's `taken_at`.

- **P1.3 GIVEN** a poll cycle where `client.poll()` returns `complete=False` (partial results)
  **THEN** `AppState.poll_snapshot` shall still be updated with the partial `PollSnapshot` (registers from failed blocks shall be `None`), and `AppState.connection_state` shall remain as-is or transition to `failed` if reconnection is happening; the loop shall continue to the next cycle without stopping.

- **P2.1 GIVEN** a poll cycle completes
  **THEN** the loop shall invoke all registered subscribers with `callback(old_state, new_state)` where both are immutable frozen copies of `AppState` *before* and *after* the poll and writes. Callbacks are synchronous; each must complete before the next is invoked.

- **P2.2 GIVEN** a subscriber callback raises an exception
  **THEN** the loop shall log the exception and invoke the next subscriber; the exception shall not stop the loop or affect the new state.

- **P3.1 GIVEN** a command is enqueued via `enqueue_command(key, value)` and the queue has space (< 100 entries)
  **THEN** the command shall be added to the queue and the method shall return successfully.

- **P3.2 GIVEN** `enqueue_command(key, value)` is called and the queue already holds 100 commands
  **THEN** the method shall raise `QueueFullError` and the new command shall not be enqueued.

- **P4.1 GIVEN** a poll cycle completes and the queue is not empty
  **THEN** the loop shall apply all queued commands in order: for each command, call `client.write(key, value)`, receive the result (outcome: `confirmed | mismatch | failed`), update `AppState.last_write` with the key, attempted value, result, and current timestamp, and move to the next command.

- **P4.2 GIVEN** `client.write()` returns with outcome `confirmed`
  **THEN** `AppState.last_write.result` shall be `confirmed`.

- **P4.3 GIVEN** `client.write()` returns with outcome `mismatch`
  **THEN** `AppState.last_write.result` shall be `mismatch` and the loop shall not retry the write in this cycle (retry is out of scope).

- **P4.4 GIVEN** `client.write()` raises an exception or returns an error outcome
  **THEN** `AppState.last_write.result` shall be `failed`, the error shall be logged with the exception or reason, and the loop shall continue to the next write.

- **P4.5 GIVEN** multiple writes are queued
  **THEN** all writes shall be attempted in one poll cycle (after the poll completes), in FIFO order. The state is updated after each write's result is known, so subscribers see the latest `last_write` state.

### State Snapshots and Immutability (P5–P7)

- **P5.1 GIVEN** `get_state()` is called
  **THEN** it shall return a frozen copy of the current `AppState` as it was at the time of the call. Mutations to the returned object shall raise an error (frozen dataclass).

- **P5.2 GIVEN** the internal `AppState` is updated (poll, write, config change)
  **THEN** `get_state()` shall return a different frozen copy on the next call; previous copies shall be unaffected.

- **P6.1 GIVEN** a subscriber callback receives `(old_state, new_state)`
  **THEN** both shall be frozen and independent. Mutations to either shall raise. The callback shall not modify the states.

- **P7.1 GIVEN** `AppState.poll_snapshot` holds raw register values by key
  **THEN** no scaling or decoding shall occur in the state layer; raw values shall be stored as-is from the snapshot. Scaling and decoding happen in the codec (input) and presentation layer (MQTT output).

### Configuration (P8–P9)

- **P8.1 GIVEN** the loop is running with `poll_interval_s=10`
  **THEN** each poll cycle shall take at least 10 seconds from the start of one poll to the start of the next (accounting for the time the poll itself takes). The interval is measured as delay *after* the previous poll and writes are complete.

- **P8.2 GIVEN** `Config.poll_interval_s` is updated via a config update (spec-004: ConfigUpdater)
  **THEN** the loop shall register a callback to receive the update, extract the new interval, and apply it on the next cycle. The current cycle shall not be interrupted.

- **P8.3 GIVEN** a config update is received with an invalid `poll_interval_s` (e.g., 0, negative)
  **THEN** the update shall fail at the Config validation level (spec-004) and the loop shall not receive a callback; the old interval shall persist.

- **P9.1 GIVEN** `Config.poll_interval_s` is changed from 10 to 5 while a poll cycle is in progress
  **THEN** the cycle shall complete with the old interval, and the next cycle shall begin 5 seconds after the previous poll ends.

### Graceful Shutdown (P10–P11)

- **P10.1 GIVEN** `stop()` is called while the loop is running
  **THEN** the loop shall set a shutdown flag, finish the current poll cycle (if one is in progress), and exit. No new poll cycles shall start.

- **P10.2 GIVEN** `stop()` is called and a poll cycle is in progress
  **THEN** `stop()` shall wait for the cycle to complete (not block indefinitely; use a timeout if necessary) and then return.

- **P10.3 GIVEN** `stop()` is called and the command queue has pending commands
  **THEN** those commands shall be discarded without being sent. The queue shall be empty after shutdown.

- **P11.1 GIVEN** `run()` is awaited and completes (via `stop()` or exception)
  **THEN** the coroutine shall complete and the loop shall no longer run. Calling `run()` again shall start a fresh loop.

### Error Handling (P12–P14)

- **P12.1 GIVEN** `client.poll()` raises an exception (e.g., connection error)
  **THEN** the exception shall be caught, logged with its traceback, and the loop shall continue to the next cycle. The state shall not be corrupted.

- **P12.2 GIVEN** `client.poll()` returns a `PollSnapshot` where `complete=False` and one or more blocks have a `failed` result with a reason (e.g., "Connection refused", "Timeout", "Short reply")
  **THEN** the loop shall log the reason, update error counters in `AppState`, and continue.

- **P12.3 GIVEN** a Modbus exception is received in a block result (e.g., exception_code=3, illegal address)
  **THEN** the exception code shall be logged, the loop shall not crash, and the cycle shall continue.

- **P13.1 GIVEN** `AppState.connection_state` changes from `connected` to `failed`
  **THEN** the loop shall log the transition with the reason (from the client, e.g., "gateway unreachable").

- **P13.2 GIVEN** `AppState.connection_state` changes from `failed` to `connected`
  **THEN** the loop shall log the transition.

- **P14.1 GIVEN** a write fails with an exception
  **THEN** the exception shall be caught, logged, and the next write (if any) shall still be attempted.

### Initialization (P15)

- **P15.1 GIVEN** `PollLoop` is constructed
  **THEN** it shall not start running automatically. `run()` must be called explicitly.

- **P15.2 GIVEN** the loop is started and no poll has completed yet
  **THEN** `get_state()` shall return an `AppState` with `poll_snapshot=None`, `connection_state=disconnected`.

- **P15.3 GIVEN** the first poll cycle completes successfully
  **THEN** `get_state()` shall return a state with `poll_snapshot` populated and `connection_state=connected`.

### Subscribers and Callbacks (P16–P17)

- **P16.1 GIVEN** `on_state_changed(callback)` is called with a callback function
  **THEN** the callback shall be registered. When the state changes (after a poll or write), the callback shall be invoked with `(old_state, new_state)`.

- **P16.2 GIVEN** multiple callbacks are registered
  **THEN** all callbacks shall be invoked on each state change, in the order they were registered. Each callback shall receive the same `(old_state, new_state)`.

- **P17.1 GIVEN** no callbacks are registered
  **THEN** the loop shall still run and update the state normally; no errors shall occur.

## Verification Commands

```bash
# Unit tests for poll loop logic (fake client and config)
uv run pytest tests/unit/test_poll_loop.py -q

# Integration test (fake Modbus server)
uv run pytest tests/integration/test_integration.py -q

# Full suite with coverage
make check
```

## Edge Cases

- **Empty queue:** a poll cycle with no queued commands shall skip the write phase and proceed directly to the next sleep.
- **Full queue at the start of a cycle:** if 100 commands were queued during the previous cycle, they are all applied in this cycle (and the queue is empty afterward), and new commands can be enqueued again.
- **Config update during poll:** the new interval is applied on the next cycle, not mid-cycle.
- **Callback timeout:** if a callback is very slow (> 1 second), the next poll starts late. The loop does not enforce a timeout; the expectation is documented (< 100 ms).
- **Partial poll results:** a poll may succeed for some registers and fail for others. The state reflects this accurately (None for failed registers, actual values for succeeded ones).
