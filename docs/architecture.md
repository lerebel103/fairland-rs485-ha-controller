# Architecture

`app/modbus/` (profiles, codec, faults, client and readonly probe), `app/state.py` and `app/config.py` now exist. The rest is the intended shape.

```
Home Assistant  <--MQTT discovery/state/commands-->  app/ha/        MQTT client, entities, command parsing
                                                       |
                                                    app/state/     AppState (frozen), PollSnapshot, connection state
                                                       |
                                                    app/config.py  Config (frozen, validated at startup), ConfigUpdater, Persistence
                                                       |
                                                    app/control/   poll loop, immutable snapshots
                                                       |
                                                    app/modbus/    board profiles, codec, faults, client
                                                       |  Modbus TCP
                                                 RS485 gateway  --RS485 Modbus RTU-->  heat pump (unit 1)
```

- `app/config.py`: loads and validates configuration from YAML at startup (`load_config()`), held in a frozen `Config` dataclass. `ConfigUpdater` manages runtime config updates via callbacks. `Persistence` debounces writes to `config.yaml` when settings change. Field validation includes port ranges, known board profiles, and temperature ranges from the board.
- `app/state.py`: `AppState` is a frozen dataclass holding the last `PollSnapshot` (or None), current control settings, connection state, last write result, and update timestamp. `PollSnapshot` holds raw register values (by key), block results, and timestamp. `ConnectionState` is an enum (`disconnected`, `connecting`, `connected`, `failed`). `LastWrite` holds the key, attempted value, result, and timestamp.
- `app/modbus/`: each board family is an immutable profile in `app/modbus/boards/` (registers, read rules, mode names, faults, probe plan, write allowlist), built from the types in `model.py` and validated at import. The profile is data; the codec is pure; the client (`app/modbus/client.py`, `ModbusClient`) is the only sender: it owns block reads, polling of the profile's `poll_blocks` into immutable `PollSnapshot`s, request spacing, demand-driven reconnect with backoff, and allowlisted writes confirmed by read-back. No other module builds a Modbus request. The probe keeps its own read-only `ReadOnlyLink`; only reply classification and the connection helper are shared.
- `app/control/`: polls the pump on an interval using settings from `Config`, applies queued commands, builds an immutable snapshot for publishing.
- `app/ha/`: MQTT discovery, state publishing, command validation. A command is validated (type, range, allowed values) before it touches state or the pump. Sends config updates via `ConfigUpdater`.
- Diagnostics (connection state, error counts, last-poll age, raw fault codes, firmware and model) are published as diagnostic entities.
