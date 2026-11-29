# Architecture

Only `app/modbus/` (`model.py`, `boards/`, `codec.py`, `faults.py` and the read-only probe) exists today. The rest is the intended shape, to be confirmed by each change's design.

```
Home Assistant  <--MQTT discovery/state/commands-->  app/ha/        MQTT client, entities, command parsing
                                                       |
                                                    app/state/     AppState (mutable), persisted fields
                                                       |
                                                    app/control/   poll loop, immutable snapshots
                                                       |
                                                    app/modbus/    board profiles, codec, faults, client
                                                       |  Modbus TCP
                                                 RS485 gateway  --RS485 Modbus RTU-->  heat pump (unit 1)
```

- `app/modbus/`: each board family is an immutable profile in `app/modbus/boards/` (registers, read rules, mode names, faults, probe plan, write allowlist), built from the types in `model.py` and validated at import. The profile is data; the codec is pure; the client (`app/modbus/client.py`, `ModbusClient`) is the only sender: it owns block reads, polling of the profile's `poll_blocks` into immutable `PollSnapshot`s, request spacing, demand-driven reconnect with backoff, and allowlisted writes confirmed by read-back. No other module builds a Modbus request. The probe keeps its own read-only `ReadOnlyLink`; only reply classification and the connection helper are shared.
- `app/control/`: polls the pump on an interval, applies queued commands, builds an immutable snapshot for publishing.
- `app/ha/`: MQTT discovery, state publishing, command validation. A command is validated (type, range, allowed values) before it touches state or the pump.
- `app/state/` and `app/config.py`: runtime state; settings changed from Home Assistant are persisted to `config.yaml` and exposed as entities.
- Diagnostics (connection state, error counts, last-poll age, raw fault codes, firmware and model) are published as diagnostic entities.
