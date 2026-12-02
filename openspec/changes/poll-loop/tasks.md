# Tasks

Implement in order, test-first. Tick a task when its verify commands pass; every task ends with `make check` green.

Read only `design.md`, `specs/poll-loop.md`, this file, and the files listed in the design's "Files" section.

## 1. Poll loop core: state updates and cycling

- [x] 1.1 `app/control/__init__.py` (empty init) and `app/control/poll_loop.py`: `PollLoop` class with constructor `__init__(client: ModbusClient, config: Config, state: AppState)`, `async def run()` that enters a cycle (sleep `config.poll_interval_s`, call `client.poll()`, update `state.poll_snapshot` and timestamp), and `get_state() -> AppState` that returns a frozen copy of the current state. No command queue yet. Tests in `tests/unit/test_poll_loop.py`: one poll cycle completes, snapshot is updated, `get_state()` returns a copy. Covers P1.1, P1.2, P5.1. Verify: `uv run pytest tests/unit/test_poll_loop.py::test_poll_cycle -q`, `make check`.

- [x] 1.2 State immutability: attempt to modify a returned state from `get_state()` raises `FrozenInstanceError` (from frozen dataclass). Tests: get state, attempt to set a field, verify exception. Covers P5.1, P5.2. Verify: `uv run pytest tests/unit/test_poll_loop.py::test_state_immutability -q`, `make check`.

- [x] 1.3 Partial poll results: `client.poll()` returns `complete=False`, some registers are `None`, the loop updates the state without crashing and continues. Tests: mock a partial snapshot, run one cycle, verify state is updated with the partial results. Covers P1.3. Verify: `uv run pytest tests/unit/test_poll_loop.py::test_partial_poll -q`, `make check`.

## 2. Connection state transitions

- [x] 2.1 Connection state tracking: after a successful poll (`complete=True`), set `state.connection_state=connected`. After a failed poll (`complete=False`), log the failure and leave connection_state as-is (or transition to `failed` if the snapshot indicates a network error). Tests: successful poll transitions to connected, failed poll logs the error. Covers P1.2, P13.1. Verify: `uv run pytest tests/unit/test_poll_loop.py::test_connection_state -q`, `make check`.

## 3. Subscribers and callbacks

- [x] 3.1 Subscriber mechanism: `on_state_changed(callback: Callable[[AppState, AppState], None])` registers a callback. After each poll, invoke all registered callbacks with `(old_state, new_state)` as frozen copies. Tests: register one callback, run a poll, verify callback is invoked with the old and new state; register three callbacks, verify all are invoked in order with the same states. Covers P2.1, P16.1, P16.2. Verify: `uv run pytest tests/unit/test_poll_loop.py::test_subscribers -q`, `make check`.

- [x] 3.2 Callback exception handling: if a callback raises an exception, the loop logs it and continues to the next callback. The exception does not stop the loop or corrupt the state. Tests: one callback raises, verify the next is still invoked, verify the state is correct. Covers P2.2. Verify: `uv run pytest tests/unit/test_poll_loop.py::test_callback_exception -q`, `make check`.

- [x] 3.3 No callbacks: if no callbacks are registered, the loop runs normally without errors. Tests: run the loop without registering any callbacks, verify state is updated. Covers P17.1. Verify: `uv run pytest tests/unit/test_poll_loop.py::test_no_callbacks -q`, `make check`.

## 4. Command queue: enqueueing and capacity

- [x] 4.1 Command queue storage: add a queue to `PollLoop` with capacity 100. `enqueue_command(key: str, value)` adds a command to the queue. Tests: enqueue one command, verify it is in the queue. Covers P3.1. Verify: `uv run pytest tests/unit/test_poll_loop.py::test_enqueue -q`, `make check`.

- [x] 4.2 Queue full rejection: when the queue holds 100 commands, calling `enqueue_command()` raises `QueueFullError` and does not add the new command. Tests: fill the queue with 100 commands, verify the 101st raises `QueueFullError` and the queue size remains 100. Covers P3.2. Verify: `uv run pytest tests/unit/test_poll_loop.py::test_queue_full -q`, `make check`.

## 5. Command execution: writes and state updates

- [x] 5.1 Write application: after each poll, process all queued commands in order. For each command, call `client.write(key, value)`, receive a result (outcome and optionally exception), update `state.last_write` with the key, attempted value, result, and timestamp. Tests: enqueue one command, run one cycle, verify `client.write()` was called with the right arguments, verify `state.last_write` is updated. Covers P4.1, P4.2. Verify: `uv run pytest tests/unit/test_poll_loop.py::test_write_application -q`, `make check`.

- [x] 5.2 Write confirmed: when a write completes with outcome `confirmed`, set `state.last_write.result = "confirmed"`. Tests: mock a write result of `confirmed`, verify the state reflects it. Covers P4.2. Verify: `uv run pytest tests/unit/test_poll_loop.py::test_write_confirmed -q`, `make check`.

- [x] 5.3 Write mismatch: when a write completes with outcome `mismatch` (read-back did not match), set `state.last_write.result = "mismatch"` and do not retry in this cycle. Tests: mock a mismatch result, verify the state reflects it and no retry is attempted. Covers P4.3. Verify: `uv run pytest tests/unit/test_poll_loop.py::test_write_mismatch -q`, `make check`.

- [x] 5.4 Write failure: when a write fails (exception or error result), set `state.last_write.result = "failed"`, log the error, and continue to the next write. The loop does not stop. Tests: mock a write failure, verify the state reflects it, verify the next write is still attempted if there is one. Covers P4.4. Verify: `uv run pytest tests/unit/test_poll_loop.py::test_write_failure -q`, `make check`.

- [x] 5.5 Multiple writes per cycle: enqueue 5 commands, run one cycle, verify all 5 writes are attempted in order, state is updated after each. Tests: enqueue 5 commands with different values, run one cycle, verify the order and final state. Covers P4.5. Verify: `uv run pytest tests/unit/test_poll_loop.py::test_multiple_writes -q`, `make check`.

- [x] 5.6 Queue draining: after all queued commands are processed, the queue is empty. Subsequent `enqueue_command()` calls succeed. Tests: enqueue, run cycle, enqueue again, verify queue is empty after the first cycle and can accept new commands. Covers P4.5. Verify: `uv run pytest tests/unit/test_poll_loop.py::test_queue_draining -q`, `make check`.

## 6. Configuration and poll interval

- [x] 6.1 Fixed interval polling: the loop waits `config.poll_interval_s` between cycles. Tests: measure the time between consecutive polls, verify it is at least the configured interval. Covers P8.1. Verify: `uv run pytest tests/unit/test_poll_loop.py::test_poll_interval -q`, `make check`.

- [x] 6.2 Config callback registration: the loop registers a callback with the `Config` or a passed `ConfigUpdater` to receive interval updates. When a config update with a new `poll_interval_s` arrives, the loop applies it on the next cycle. Tests: start the loop with interval 10, send a config update with interval 5, verify the next cycle uses the new interval. Covers P8.2, P9.1. Verify: `uv run pytest tests/unit/test_poll_loop.py::test_config_update -q`, `make check`.

## 7. Graceful shutdown

- [x] 7.1 Stop method: add `async def stop()` that sets a shutdown flag, finishes the current poll cycle, and exits. Tests: start the loop, let it run for one cycle, call `stop()`, verify the loop exits cleanly without hanging. Covers P10.1, P10.2. Verify: `uv run pytest tests/unit/test_poll_loop.py::test_graceful_shutdown -q`, `make check`.

- [x] 7.2 Queue draining on shutdown: when `stop()` is called and the queue has pending commands, they are discarded without being sent. Tests: enqueue 10 commands, call `stop()` while the loop is running, verify no writes are sent and the queue is empty after shutdown. Covers P10.3. Verify: `uv run pytest tests/unit/test_poll_loop.py::test_shutdown_queue -q`, `make check`.

## 8. Error handling and logging

- [x] 8.1 Poll exception handling: if `client.poll()` raises an exception, catch it, log it with traceback, and continue the next cycle. The state is not corrupted. Tests: mock `client.poll()` to raise an exception, verify the loop continues and logs the error. Covers P12.1. Verify: `uv run pytest tests/unit/test_poll_loop.py::test_poll_exception -q`, `make check`.

- [x] 8.2 Partial poll error logging: if a poll returns `complete=False` with block failures, log the reason for each failed block (e.g., "Timeout", "Connection refused"). Tests: mock a partial snapshot with specific block failures, verify the loop logs each one. Covers P12.2. Verify: `uv run pytest tests/unit/test_poll_loop.py::test_poll_error_logging -q`, `make check`.

- [x] 8.3 Modbus exception logging: if a block result includes a Modbus exception code (e.g., 3 for illegal address), log the code. Tests: mock a block result with exception_code=3, verify the log includes the code. Covers P12.3. Verify: `uv run pytest tests/unit/test_poll_loop.py::test_modbus_exception -q`, `make check`.

- [x] 8.4 Write exception handling: if `client.write()` raises an exception, catch it, log it, and continue. Tests: mock `client.write()` to raise, verify the loop logs and continues. Covers P14.1. Verify: `uv run pytest tests/unit/test_poll_loop.py::test_write_exception -q`, `make check`.

## 9. Initialization and first poll

- [x] 9.1 Constructor and no autostart: `PollLoop` constructor does not start the loop automatically. `run()` must be called explicitly. Tests: construct the loop, verify it is not running yet. Covers P15.1. Verify: `uv run pytest tests/unit/test_poll_loop.py::test_constructor -q`, `make check`.

- [x] 9.2 Initial state: before the first poll, `get_state()` returns `AppState` with `poll_snapshot=None`, `connection_state=disconnected`. Tests: construct and start the loop, immediately call `get_state()` before any poll completes, verify the initial state. Covers P15.2. Verify: `uv run pytest tests/unit/test_poll_loop.py::test_initial_state -q`, `make check`.

- [x] 9.3 First poll completion: after the first successful poll, `get_state()` returns `AppState` with `poll_snapshot` populated and `connection_state=connected`. Tests: construct and start the loop, let it complete the first poll, call `get_state()`, verify the state is fully populated. Covers P15.3. Verify: `uv run pytest tests/unit/test_poll_loop.py::test_first_poll -q`, `make check`.

## 10. Edge cases and integration

- [x] 10.1 Empty queue: a poll cycle with no queued commands skips the write phase. Tests: run a cycle with an empty queue, verify the poll completes without attempting any writes. Covers edge case. Verify: `uv run pytest tests/unit/test_poll_loop.py::test_empty_queue -q`, `make check`.

- [x] 10.2 Full queue at cycle start: if 100 commands were queued during the previous cycle, all are applied and the queue is empty afterward. Tests: (requires previous cycle to have added 100 commands; use state inspection between cycles). Covers edge case. Verify: `uv run pytest tests/unit/test_poll_loop.py::test_full_queue_cycle -q`, `make check`.

- [x] 10.3 Integration test: construct Config, mock ModbusClient, AppState, PollLoop; start the loop in an asyncio task, enqueue a few commands, let it run for 2–3 cycles, verify state is updated, writes are attempted, callbacks are invoked, no unhandled exceptions. Covers P1–P17. Verify: `uv run pytest tests/integration/test_integration.py::test_poll_loop_integration -q`, `make check`.

## 11. Documentation

- [x] 11.1 Update `docs/architecture.md`: add `app/control/` section describing the poll loop, its role in the architecture, interaction with the client and state layers. Update the architecture diagram to include `app/control/`. Verify: `make check`.

- [x] 11.2 Update `docs/roadmap.md`: mark spec-005 `poll-loop` as implemented. Verify: `make check`.

## 12. Final check

- [x] 12.1 `make check` green with the coverage floor unchanged; all poll loop tests passing, no unhandled exceptions, all scenarios in P1–P17 and edge cases are covered by tests. No application code for MQTT or diagnostics (those are spec-006–008). Then `code-reviewer` once before any PR.
