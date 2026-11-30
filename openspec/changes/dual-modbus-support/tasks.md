# Implementation Tasks: Dual-Mode Modbus Support

## Overview
Implement dual-mode Modbus support (TCP gateway + USB serial RTU) with full validation, testing, and documentation.

## Tasks

1. - [x] Rename `GatewayConfig` to `ModbusConfig` with new `mode` field
   - Requirements: 1, 2, 3
   - Files: app/config.py
   - Add `mode: str` field with validation for 'tcp' or 'serial'
   - Add all TCP fields (host, port, unit_id, framing, restore_unit_id, timeout)
   - Add all serial fields (serial_port, baudrate, parity, bytesize, stopbits, timeout, unit_id, restore_unit_id)
   - Update Config dataclass to use ModbusConfig instead of GatewayConfig

2. - [x] Implement config validation for TCP mode
   - Requirements: 2, 5
   - Files: app/config.py
   - Validate host is non-empty string when mode='tcp'
   - Validate port is valid (1-65535)
   - Validate framing values (tcp, RTU_OVER_TCP, auto)
   - Validate unit_id range (1-247)
   - Validate timeout is positive

3. - [x] Implement config validation for serial mode
   - Requirements: 3, 5
   - Files: app/config.py
   - Validate serial_port exists on filesystem
   - Validate serial_port is non-empty string
   - Validate baudrate against allowed rates (300-115200)
   - Validate parity is N, E, or O
   - Validate bytesize is 7 or 8
   - Validate stopbits is 1 or 2
   - Validate unit_id range (1-247)
   - Validate timeout is positive

4. - [x] Create `open_serial_client()` function
   - Requirements: 4, 7
   - Files: app/modbus/readonly_link.py
   - Accept parameters: port, baudrate, parity, bytesize, stopbits, timeout, restore_unit_id
   - Instantiate AsyncModbusSerialClient with RTU framing
   - Disable pymodbus auto-reconnect
   - Return ReadClient compatible with existing code
   - Handle restore_unit_id wrapper if needed

5. - [x] Update ModbusClient to auto-select connector
   - Requirements: 4, 7
   - Files: app/modbus/client.py
   - Add serial parameters to __init__ signature
   - Determine mode: serial_port presence → serial mode, else TCP mode
   - Instantiate appropriate connector (open_client or open_serial_client)
   - Both paths set up timeout and backoff handling identically

6. - [x] Update app/main.py for mode-aware client instantiation
   - Requirements: 4, 7
   - Files: app/main.py
   - Check config.modbus.mode
   - TCP path: instantiate ModbusClient with host, port, framing, etc.
   - Serial path: instantiate ModbusClient with serial_port, baudrate, parity, bytesize, stopbits
   - Add appropriate logging for each mode

7. - [x] Update app/main_demo.py for mode-aware client instantiation
   - Requirements: 4
   - Files: app/main_demo.py
   - Check config.modbus.mode
   - Instantiate correct client type based on mode
   - Add logging for connection details

8. - [x] Update config.yaml.example with both modes
   - Requirements: 2, 3, 7
   - Files: config.yaml.example
   - Document TCP mode with all optional fields and defaults
   - Document serial mode with all optional fields and defaults
   - Include helpful comments about gateway requirements
   - Show commented example of serial mode

9. - [x] Update tests for new ModbusConfig
   - Requirements: 1, 2, 3, 7
   - Files: tests/unit/test_config.py, tests/unit/test_poll_loop.py
   - Rename all GatewayConfig references to ModbusConfig
   - Update test instantiations to include mode and all required fields
   - Fix merge_config_update() to use modbus instead of gateway
   - Ensure all 32 config tests pass
   - Update test_poll_loop.py fixture to use ModbusConfig

10. - [x] Add design decision to documentation
    - Requirements: 2, 3, 6, 7
    - Files: docs/design-decisions.md
    - Add entry explaining dual-mode support rationale
    - Explain TCP vs. serial trade-offs
    - Document default values for each mode
    - Date: 2026-11-30

11. - [x] Verify all tests pass
    - Requirements: 7
    - Run: `pytest tests/unit/ -v`
    - Expected: 487 tests passing
    - No skipped or failed tests

12. - [x] Build and test Docker image
    - Requirements: 1, 4, 7
    - Run: `docker build -t fairland-rs485-ha-controller:test .`
    - Verify: `docker compose up --abort-on-container-exit`
    - Expected: Container starts, connects to live pump, polls successfully

13. - [x] Verify backward compatibility
    - Requirements: 1
    - Existing TCP config (config.yaml) loads and works
    - Poll loop runs with existing configuration
    - No changes to behavior or poll interval

## Completion Criteria

- All 13 tasks completed
- All 487 unit tests passing  
- Docker image builds successfully
- Application runs with both TCP and serial modes
- No breaking changes to existing TCP configs
- Design decision documented

## Notes

- Implementation mirrors carlo-gavazzi-em540-bridge pattern
- Serial mode enforces RTU framing (not user-configurable)
- Both modes default restore_unit_id to true for compatibility
- Config validation catches errors early at load time
