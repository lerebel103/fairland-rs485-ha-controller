# Design: dual-modbus-support

## Context

The reference setup uses a transparent gateway with unreliable replies. The pymodbus serial client with RTU framing is the replacement path. Files the implementer needs to read, and no others:

- `app/config.py`, `app/main.py`, `app/modbus/client.py`, `app/modbus/readonly_link.py`, `app/modbus/rtu_repair.py`
- `config.yaml.example`, `docker-compose.yml`, `pyproject.toml`
- `tests/unit/fakes.py`

## Decisions

1. **One config section, two modes.** `modbus.mode` is `tcp` (default) or `serial`. Fields are validated per mode at load time; the serial device must exist.
2. **Legacy section.** `load_config` reads `gateway:` when `modbus:` is absent, as TCP with port default 4196 and `restore_unit_id: false`. Errors name the section that was read.
3. **`restore_unit_id` default.** It repairs RTU replies, so it needs RTU frames. Default: true for serial, true for TCP with `framing: RTU_OVER_TCP`, false otherwise. An explicit `true` with TCP framing `auto` or `TCP` is a `ConfigError`. `ModbusConfig.restore_unit_id` defaults to false.
4. **`timeout`** is parsed for both modes: a finite number above zero.
5. **Serial is always RTU.** `ModbusClient` sets its internal framing to RTU whenever `serial_port` is given, whatever `framing` says.
6. **Restorer on serial.** `open_serial_client(port, baudrate, parity, bytesize, stopbits, timeout, trace_packet=None)`. `ModbusClient` passes a `UnitIdRestorer` when `restore_unit_id` is true. The unused `restore_unit_id` parameter is removed.
7. **Runtime config merge** (`merge_config_update`) carries every modbus field of the current config, so a control-only update keeps serial settings and an explicit `restore_unit_id: false`.
8. **Entry point.** `app/main.py` has `build_client(modbus, board_profile)` and `describe_value(profile, key, value)`. Mode names and units come from the profile's `value_names`, `codec.decode` and `Register.unit`. `ConfigError` is caught with the other config errors. The periodic log is due when `poll_interval_s` seconds have elapsed on the monotonic clock. Final error counts are read from `poll_loop.get_state()`.
9. **Docker.** The base compose file passes no device. `docker-compose.serial.yml` adds `devices` and `group_add` and is used only for serial installs.
10. **Coverage.** `app/main.py` and `app/main_demo.py` are measured. `main_demo` delegates to `main`.

## Risks

- `group_add` takes a numeric group id that varies by host. The override file says how to find it.
- Serial connection loss is handled by the same reconnect backoff as TCP; it is not exercised against a real adapter by the tests.
