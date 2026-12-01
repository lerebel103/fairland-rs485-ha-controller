# Proposal: dual-modbus-support

## Why

The reference setup's wifi gateway (USR-WIFI232-610) is an unreliable link: replies lose their first byte and many arrive bit-shifted (`docs/design-decisions.md`). A USB-to-RS485 adapter on the host removes the gateway from the path. The controller therefore needs to talk to a serial RTU device directly, as well as to a TCP gateway.

**This change can reach the pump.** The controller's poll loop sends read requests over either connection, and the serial connection is a new path to the bus. It widens no write allowlist and marks no profile verified: writes stay refused while a profile is unverified.

## What Changes

- Config section `gateway` becomes `modbus` with `mode: tcp|serial`. A configuration that still has `gateway:` and no `modbus:` is read as TCP with the old defaults (port 4196, no unit-id restoration).
- Serial parameters: `serial_port`, `baudrate`, `parity`, `bytesize`, `stopbits`. `timeout` and `restore_unit_id` apply to both modes.
- `ModbusClient` selects a TCP or serial connector. A serial client always uses RTU framing, so its stale-stream handling and unconfirmed-reply marking are the RTU ones.
- `open_serial_client()` in `app/modbus/readonly_link.py`, with retries and reconnection off. The unit-id restorer is attached through `trace_packet`.
- `pymodbus[serial]` replaces `pymodbus` as the dependency, so `pyserial` is installed.
- `docker-compose.serial.yml`: an optional override that passes the adapter into the container.
- `bin/serial-bridge.sh`: a manually run socat relay from a USB RS485 adapter to a TCP port (default 9600 8N1, port 502), for clients that speak RTU over TCP, such as the probe with `--framing rtu`. No Docker.
- `app/main_demo.py` becomes a thin wrapper around `app/main.py`.
- Entry points `app/main.py` and `app/main_demo.py` are measured by the coverage gate again.

## Capabilities

### New Capabilities

- `modbus-connection`: how the controller reaches the pump, by TCP gateway or serial device, and how that is configured.

## Impact

- Code: `app/config.py`, `app/main.py`, `app/main_demo.py`, `app/modbus/client.py`, `app/modbus/readonly_link.py`, `pyproject.toml`, `uv.lock`.
- Docs and examples: `config.yaml.example`, `docker-compose.serial.yml`, `docs/design-decisions.md`.
- Tests: `tests/unit/test_config.py`, `test_main.py`, `test_client.py`, `test_readonly_link.py`.

## Out of scope

- Running the relay script from Docker or Compose.
- Auto-detecting the serial device or its parameters.
- Changing any write allowlist or verification status.
