# Implementation Tasks: Demo Poll Loop

## Checklist

- [ ] **Task 1:** Create `app/main_demo.py` with async main() function
  - Load config from `config.yaml`
  - Set up Python logging with INFO level
  - Log startup message with config path and board profile name
  - Requirements: R1 (partial - config loading)
  - Files: `app/main_demo.py` (new)
  - Verification: `uv run python -m app.main_demo` logs startup message

- [ ] **Task 2:** Implement ModbusClient connection with error handling
  - Create `ModbusClient` with config from `app/config.py`
  - Catch connection errors (timeout, host unreachable, etc.)
  - Log connection state: "Connection: DISCONNECTED → CONNECTED" when established
  - Requirements: R1 (full), E1, E4, E5
  - Files: `app/main_demo.py`
  - Verification: With unreachable gateway, logs "Failed to connect: <reason>"

- [ ] **Task 3:** Implement PollLoop integration and polling
  - Create `PollLoop` with the connected client
  - Start poll loop in background task
  - Log "[POLL] Board state: X cycle(s) (complete: <bool>)" after each poll
  - Requirements: R2 (full)
  - Files: `app/main_demo.py`
  - Verification: `uv run python -m app.main_demo` logs poll cycles every 10s

- [ ] **Task 4:** Log all register values after each poll
  - Iterate over `poll_snapshot.values` dict
  - Log each register with key and raw value
  - Decode values using board profile where applicable (e.g., power: 1 → ON)
  - Log "[POLL] <key>: <raw_value> (<decoded>)" for each register
  - Requirements: R3 (full)
  - Files: `app/main_demo.py`
  - Verification: Poll output shows all readable registers with values

- [ ] **Task 5:** Log error counts and partial poll handling
  - After each poll, log "Poll errors: X, Write errors: Y" from `app_state`
  - If poll is incomplete, log which blocks failed: "[POLL] Block failed: <table> <start>-<end> (<reason>)"
  - Requirements: R4 (full), E2
  - Files: `app/main_demo.py`
  - Verification: With failing blocks, see "[POLL] Block failed" messages

- [ ] **Task 6:** Implement signal handling for graceful shutdown
  - Register SIGINT (Ctrl+C) and SIGTERM handlers
  - On signal, call `poll_loop.stop()` and log "Shutting down..."
  - Log final summary: "Poll loop stopped. Final errors: X polls, Y writes"
  - Exit cleanly within 2 seconds
  - Requirements: R5 (full)
  - Files: `app/main_demo.py`
  - Verification: `uv run python -m app.main_demo` → Ctrl+C → logs shutdown and exits

- [ ] **Task 7:** Add "TO BE REMOVED" marker and documentation
  - Add module-level docstring to `app/main_demo.py` explaining temporary nature
  - Add comments: "# TO BE REMOVED once Home Assistant integration is implemented"
  - Document in code that all logging is temporary
  - Requirements: Notes
  - Files: `app/main_demo.py`
  - Verification: `grep -n "TO BE REMOVED" app/main_demo.py` shows multiple hits

- [ ] **Task 8:** Manual test with live gateway
  - Run `uv run python -m app.main_demo` with `config.yaml` pointing to real gateway
  - Wait 2–3 poll cycles (20–30 seconds)
  - Verify either:
    - Successful polls show register values, OR
    - Error logs show why connection/polling failed
  - Ctrl+C to stop and verify graceful shutdown
  - Requirements: R1–R5 (integration test)
  - Files: `config.yaml` (pre-existing), `app/main_demo.py`
  - Verification: Manual observation of live output

- [ ] **Task 9:** Verify all 487 unit tests still pass
  - Run `uv run pytest tests/unit/ -q`
  - Demo code must not break any existing tests
  - Requirements: Code quality baseline
  - Files: All (no changes to existing code)
  - Verification: `487 passed` in test output

## Task Dependencies

None. Tasks 1–7 can be done sequentially (1 → 2 → 3 → 4 → 5 → 6 → 7).  
Task 8 (manual test) requires tasks 1–7 complete.  
Task 9 (verify tests) can run anytime after task 1.

## Implementation Notes

- **Logging:** Use Python `logging` module, not print()
- **Config:** Reuse `app/config.py` Config class (already validates all fields)
- **Board profile:** Get with `get_profile(config.board_profile_key)` from `app/modbus/boards`
- **State snapshots:** `poll_snapshot` from `app_state.poll_snapshot` after each poll
- **Decoding:** Use board profile methods/attributes to decode register values to human-readable form
- **Error messages:** Catch all Exception types, log with traceback on ERROR level
- **Gateway limitation:** If all polls timeout, that's the known USR-WIFI232-610 issue (documented); demo should still run and log the timeouts clearly
