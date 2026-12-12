# Architecture

`app/modbus/` (profiles, codec, faults, client and readonly probe), `app/state.py`, `app/config.py`, `app/control/` and, for Home Assistant, `app/ha/` with `app/log_throttle.py` now exist. The rest is the intended shape.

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
- `app/control/`: polls the pump on an interval using settings from `Config`, applies queued commands (straight away between polls, or between the blocks of a poll that is running, once a first poll has completed), builds an immutable snapshot for publishing, and records each write's read-back in `LastWrite`, which `app/main.py` hands to the bridge (`HaBridge.offer_values`) so a confirmed value is published without waiting for the next poll.
- `app/ha/`: MQTT discovery, state publishing, setting validation. A setting command is validated (type, range) before it touches state; valid changes go to `ConfigUpdater`. Built: `catalogue.py` (entities derived from a board profile), `discovery.py` (payloads), `state.py` (state messages and diagnostics), `settings.py` (validation and the settings handler), `bridge.py` (the MQTT session, run loop and a latest-wins snapshot slot), plus `topics.py`, `keys.py` (log-throttle keys) and `ports.py` (what it consumes from the poll loop and settings store). Logic is in pure modules; `bridge.py` is the only one that talks to the broker. `controls.py` builds the control entities from the profile (`build_controls`) and validates commands (`ControlHandler`); accepted ones leave through `CommandPort.enqueue_all`, which `app/main.py` implements over `PollLoop.enqueue_commands` (all or none). `app/ha/` imports no codec, client or `write_*`; the poll loop applies the write through `ModbusClient.write`, which checks the allowlist and verification again and reads the value back.
- `app/log_throttle.py`: rate-limited logging for recurring failures.
- Diagnostics (connection state, error counts, last-poll age, raw fault codes, firmware and model) are published as diagnostic entities.
