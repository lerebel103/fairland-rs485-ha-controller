# Dual-Mode Modbus Support Specification

## Overview
Add dual-mode Modbus connectivity to the Fairland RS485 HA controller, allowing operation through either:
- **TCP Gateway**: Modbus TCP through a network-connected RS485 gateway (existing behavior, enhanced)
- **USB Serial RTU**: Direct connection via USB-to-RS485 adapter for testing and local deployments

This addresses the need for flexible testing configurations and provides a foundation for multi-unit deployments.

## Requirements

### Functional Requirements

1. **Configuration Mode Selection**
   - New `modbus` config section replaces `gateway` section
   - `mode` field: `tcp` or `serial` (default: `tcp`)
   - Backward compatible with existing TCP gateway configs
   - **Acceptance Criteria:**
     - Config loads with `mode: tcp` and all TCP fields present
     - Config loads with `mode: serial` and all serial fields present
     - Invalid mode raises `ConfigError`

2. **TCP Gateway Mode**
   - Existing behavior preserved
   - Supported fields:
     - `host` (required): Gateway hostname/IP
     - `port` (default: 502): Modbus TCP port
     - `unit_id` (default: 1, range: 1-247)
     - `framing` (default: auto): tcp, RTU_OVER_TCP, or auto
     - `restore_unit_id` (default: true): Enable unit ID byte restoration
     - `timeout` (default: 3.0): Connection timeout in seconds
   - **Acceptance Criteria:**
     - TCP mode validates host and port
     - Framing values are validated
     - Connections work with both standard TCP and RTU-over-TCP framing

3. **Serial RTU Mode**
   - New connection type for USB-to-RS485 adapters
   - Supported fields:
     - `serial_port` (required): Device path (e.g., /dev/ttyUSB0)
     - `unit_id` (default: 1, range: 1-247)
     - `baudrate` (default: 9600): 300, 600, 1200, 2400, 4800, 9600, 19200, 38400, 57600, 115200
     - `parity` (default: N): N (none), E (even), O (odd)
     - `bytesize` (default: 8): 7 or 8
     - `stopbits` (default: 1): 1 or 2
     - `timeout` (default: 3.0): Read timeout in seconds
     - `restore_unit_id` (default: true): Enable unit ID restoration for USB devices
   - **Acceptance Criteria:**
     - Serial device existence validated at config load time
     - Baud rates validated against standard rates
     - Parity values validated (N/E/O)
     - Bytesize and stopbits validated
     - Invalid serial device raises `ConfigError`
     - Invalid baud rate raises `ConfigError`

4. **Connection Routing**
   - `ModbusClient` auto-selects connector based on `mode`
   - TCP mode: `AsyncModbusTcpClient` with optional RTU framing
   - Serial mode: `AsyncModbusSerialClient` with RTU framing (always)
   - **Acceptance Criteria:**
     - TCP config instantiates TCP client
     - Serial config instantiates serial client
     - Both clients connect and handle poll requests

5. **Error Handling**
   - Config validation errors caught at load time
   - Meaningful error messages for:
     - Missing required fields
     - Invalid field values
     - Non-existent serial devices
     - Unsupported baud rates
   - **Acceptance Criteria:**
     - Each invalid config raises appropriate `ConfigError`
     - Error messages are actionable
     - Application exits gracefully with clear diagnostic

6. **Unit ID Restoration (Serial Default)**
   - Serial mode enables `restore_unit_id` by default (can be disabled)
   - Accounts for USB gateway byte-loss issues
   - **Acceptance Criteria:**
     - Serial mode: `restore_unit_id` defaults to true
     - TCP mode: `restore_unit_id` defaults to true (unchanged)
     - Both modes allow override in config

7. **Testing & Validation**
   - All 487 existing unit tests continue passing
   - New config tests validate both modes
   - Docker build succeeds
   - Application connects and polls with both modes
   - **Acceptance Criteria:**
     - `pytest tests/unit/` passes all tests
     - Docker build produces working image
     - Docker container starts with TCP config
     - Modbus poll loop runs successfully

### Non-Functional Requirements

1. **Backward Compatibility**
   - Existing TCP gateway configs work unchanged
   - No breaking changes to APIs or behavior
   - **Acceptance Criteria:**
     - Existing `config.yaml` files load successfully
     - Poll loop behaves identically to before

2. **Configuration Validation**
   - Errors caught early at config load time, not connection time
   - **Acceptance Criteria:**
     - Invalid serial device path fails during `load_config()`
     - Invalid baud rate fails during `load_config()`

3. **Code Quality**
   - Existing test coverage maintained
   - No unrelated refactoring
   - **Acceptance Criteria:**
     - Coverage floor maintained or improved
     - Only changes necessary for dual-mode support

## Files to Modify/Create

### Core Implementation
- **app/config.py**: Rename `GatewayConfig` → `ModbusConfig`, add serial fields, update validation
- **app/modbus/client.py**: Accept serial parameters, auto-select connector
- **app/modbus/readonly_link.py**: Add `open_serial_client()` function
- **app/main.py**: Mode-aware client instantiation
- **app/main_demo.py**: Support both modes

### Documentation & Examples
- **config.yaml.example**: Both TCP and serial mode examples
- **docs/design-decisions.md**: Add dual-mode decision (date: 2026-11-30)

### Tests
- **tests/unit/test_config.py**: Validate both modes
- **tests/unit/test_poll_loop.py**: Update to use new `ModbusConfig`

### Docker
- **docker-compose.yml**: Ensure volumes mount config correctly
- **Dockerfile**: No changes needed (Python 3.14 already in place)

## Verification Commands

```bash
# Config validation tests
pytest tests/unit/test_config.py -v

# Full unit test suite
pytest tests/unit/ -v

# Docker build
docker build -t fairland-rs485-ha-controller:test .

# Docker runtime with TCP config
docker compose up --abort-on-container-exit

# TCP mode verification (manual)
docker run -v $PWD/config.yaml:/etc/fairland-rs485-ha-controller/config.yaml:ro fairland-rs485-ha-controller:test

# Check that application logs connection details
grep "Connecting to Modbus" <docker-logs>
```

## Implementation Notes

1. **Serial Mode RTU Framing**: Always RTU for serial mode (not configurable) for simplicity and safety
2. **Unit ID Restoration**: Enabled by default for both modes due to gateway compatibility issues documented in prior exploration
3. **Validation Order**: Device existence and parameter validation happen at config load, before any connection attempt
4. **Mirror Pattern**: Implementation follows the pattern from reference project (carlo-gavazzi-em540-bridge)

## Success Criteria

✅ Both TCP and serial modes configurable and selectable
✅ Config validation catches errors early with meaningful messages  
✅ All 487 unit tests passing
✅ Docker builds and runs successfully
✅ Application connects and polls with both modes
✅ Backward compatible (existing configs unchanged)
✅ Design decision documented in docs/design-decisions.md
