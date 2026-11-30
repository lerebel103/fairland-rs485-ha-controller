# Demo: Poll Loop Reading Live Heat Pump Data

**Status:** Planning  
**Change ID:** demo-poll-loop  
**Related to:** spec-005 (Poll Loop Implementation)

## Overview

Create a temporary demonstration application that proves the poll loop implementation works end-to-end by:
1. Reading live data from the pool heat pump via Modbus TCP gateway
2. Logging all read register values with timestamps
3. Displaying connection state and error tracking
4. Running continuously until manually stopped

This is a **temporary demo app** to validate spec-005 and gateway connectivity before moving to full Home Assistant integration. All logging and demo code will be removed once the next iteration of the roadmap is implemented.

## Requirements

### R1: Connect to Heat Pump via Gateway
- **Description:** Establish connection to the Modbus TCP gateway configured in `config.yaml`
- **Acceptance Criteria:**
  - Application reads `config.yaml` with gateway host, port, unit ID, and board profile
  - Modbus TCP connection establishes (or logs clear error if unreachable)
  - Connection retries with exponential backoff on failure
  - **EARS:** When the application starts with valid `config.yaml`, then it shall connect to the gateway within 5 seconds or log "Failed to connect" with the reason

### R2: Poll Heat Pump Registers Continuously
- **Description:** Execute the poll loop on a 10-second interval (configurable)
- **Acceptance Criteria:**
  - Poll loop starts after connection is established
  - Each poll cycle reads all registers defined by the board profile's `poll_blocks`
  - Polls occur at the configured interval (default 10 seconds)
  - **EARS:** When a poll cycle completes, then the application shall log all register values read with their raw values and decoded meanings

### R3: Log Register Values as INFO
- **Description:** For each successful poll, log all register values with human-readable names and values
- **Acceptance Criteria:**
  - Log level: INFO (not DEBUG)
  - Log format: `[POLL] <register-key>: <raw-value> (<decoded-value>)`
  - Include timestamp from `poll_snapshot.taken_at`
  - Log complete/partial poll status
  - Log error count and write error count after each poll
  - **EARS:** When a poll cycle reads a register, then the application shall log "[POLL] <key>: <value>" to stdout/stderr at INFO level

### R4: Track and Report State Changes
- **Description:** Log connection state changes and poll/write errors
- **Acceptance Criteria:**
  - Log when connection changes: DISCONNECTED → CONNECTED or vice versa
  - Log accumulated error counts after each cycle: "Poll errors: X, Write errors: Y"
  - Log any exception during polling with full traceback
  - **EARS:** When connection state changes, then the application shall log "Connection: <OLD_STATE> → <NEW_STATE>"

### R5: Graceful Shutdown
- **Description:** Clean shutdown on SIGINT/SIGTERM
- **Acceptance Criteria:**
  - Application responds to Ctrl+C (SIGINT) and system signals (SIGTERM)
  - Closes Modbus connection cleanly
  - Logs "Shutting down..." before exit
  - **EARS:** When the user sends SIGINT (Ctrl+C), then the application shall complete the current poll cycle and exit within 2 seconds

## Implementation

### Files to Create/Modify

**New File:** `app/main_demo.py`
- Temporary demo entry point
- Purpose: Read `config.yaml`, create `ModbusClient`, run `PollLoop`, log all poll results
- **TO BE REMOVED** once the next iteration (home assistant integration) is implemented
- ~100 lines

**Modified File:** `app/main.py`
- Current stub logs "not implemented yet"
- Keep as-is; don't use for demo
- Demo app is `app/main_demo.py`

### Function Signatures

```python
# app/main_demo.py

async def main(config_path: str = "config.yaml") -> None:
    """
    Load config, connect to heat pump, run poll loop, log all poll results.
    
    Args:
        config_path: Path to config.yaml (default: "config.yaml")
    
    Raises:
        FileNotFoundError: If config_path does not exist
        ValueError: If config is invalid
    
    Returns: Never (runs until SIGINT/SIGTERM)
    """
    ...

async def run_demo() -> None:
    """Main demo coroutine with signal handling."""
    ...
```

### Exact Commands to Verify

```bash
# Start demo (will run until Ctrl+C)
uv run python -m app.main_demo

# Example output:
# 2026-11-30 12:30:00 INFO app.main_demo: Fairland RS485 HA controller demo (config: config.yaml)
# 2026-11-30 12:30:00 INFO app.main_demo: Board profile: mwh366 (MWH366-V9)
# 2026-11-30 12:30:01 INFO app.main_demo: Connection: DISCONNECTED → CONNECTED
# 2026-11-30 12:30:11 INFO app.main_demo: [POLL] Board state: 1 cycle (complete: True)
# 2026-11-30 12:30:11 INFO app.main_demo: [POLL] power: 1 (ON)
# 2026-11-30 12:30:11 INFO app.main_demo: [POLL] operating_mode: 1 (Heating)
# 2026-11-30 12:30:11 INFO app.main_demo: [POLL] power_mode: 2 (Full power)
# 2026-11-30 12:30:11 INFO app.main_demo: [POLL] heating_setpoint: 2800 (28.0°C)
# 2026-11-30 12:30:11 INFO app.main_demo: [POLL] cooling_setpoint: 2000 (20.0°C)
# 2026-11-30 12:30:11 INFO app.main_demo: Poll errors: 0, Write errors: 0
# 2026-11-30 12:30:21 INFO app.main_demo: [POLL] Board state: 1 cycle (complete: True)
# ... (repeats every 10 seconds)
# 2026-11-30 12:30:45 INFO app.main_demo: Shutting down...
# 2026-11-30 12:30:45 INFO app.main_demo: Poll loop stopped. Final errors: 0 polls, 0 writes
```

## Edge Cases & Error Handling

### E1: Gateway Unreachable
- Poll loop times out waiting for response
- Error is logged: `[POLL] Timeout: no response from gateway`
- Poll error counter increments
- Loop continues to next cycle

### E2: Partial Poll (Some Blocks Fail)
- Some read blocks succeed, others timeout
- Log successful registers
- Log failed blocks: `[POLL] Block failed: <table> <start>-<end> (<reason>)`
- Mark poll as incomplete: `(complete: False)`

### E3: Malformed Response
- Gateway sends invalid Modbus reply
- Error is caught and logged: `[POLL] Malformed reply: <error>`
- Poll error counter increments
- Next cycle retries

### E4: Config File Not Found
- Catch `FileNotFoundError` on startup
- Log: `Error: config.yaml not found`
- Exit with code 1

### E5: Invalid Config
- Catch `ValueError` on config parsing
- Log: `Error: Invalid config - <reason>`
- Exit with code 1

## Logging Strategy

All logs use Python `logging` module with:
- **Logger name:** `app.main_demo`
- **Level:** INFO (not DEBUG)
- **Format:** `%(asctime)s %(levelname)s %(name)s: %(message)s`
- **Timestamp format:** ISO 8601 with milliseconds

**Messages to output:**
1. App startup: `"Fairland RS485 HA controller demo (config: <path>)"`
2. Board loaded: `"Board profile: <key> (<name>)"`
3. Connection changes: `"Connection: <old> → <new>"`
4. Poll cycle results: `"[POLL] <key>: <value> [(<decoded>)]"`
5. Poll status: `"[POLL] Board state: <count> cycle(s) (complete: <bool>)"`
6. Block failures: `"[POLL] Block failed: <table> <start>-<end> (<reason>)"`
7. Error counts: `"Poll errors: <count>, Write errors: <count>"`
8. Shutdown: `"Shutting down..."`
9. Final summary: `"Poll loop stopped. Final errors: <poll_count> polls, <write_count> writes"`

**Messages NOT to output (use DEBUG if needed):**
- Raw Modbus frames
- Low-level connection state
- Retry attempts

## Blocking Issues

None. The poll loop implementation is complete and all tests pass. This demo only needs to wire it up to the config and add logging.

## Notes

- **Temporary code:** All `main_demo.py` and its logging are marked "TO BE REMOVED once the next iteration of the plan is implemented" (Home Assistant integration)
- **Gateway limitation known:** If the gateway times out on all polls, that's the known USR-WIFI232-610 hardware issue (unit ID byte loss) documented in `docs/design-decisions.md` and `AGENTS.md`
- **Config validation:** Reuse the existing `Config` class from `app/config.py` (already validates all fields)
- **No MQTT:** Demo does NOT connect to Home Assistant or publish MQTT; it only logs to stdout/stderr
- **Signal handling:** Use `signal.signal()` for SIGINT/SIGTERM cleanup

## Done Criteria

✅ All acceptance criteria met (R1–R5)  
✅ All edge cases handled (E1–E5)  
✅ Demo runs `uv run python -m app.main_demo`  
✅ Logs show live register reads with timestamps  
✅ Manual test with real gateway shows either:  
   - Successful polls with register values, OR  
   - Clear error logs (timeout, malformed reply, etc.)  
✅ Graceful shutdown on Ctrl+C  
✅ Code marked "TO BE REMOVED once next iteration implemented"
