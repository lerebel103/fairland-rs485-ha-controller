## Why

The app can read the pump (probe, board profiles) but nothing yet reaches Home Assistant. The goal of this change is a complete, read-only integration: a heat pump bound to a real Home Assistant device, every readable value exposed as a correctly typed entity, and the app's own health visible. Connection settings (gateway host, port, poll interval) must be changeable from Home Assistant, because the RS485 gateway's address will change, and must not appear on ordinary dashboards. Diagnostics (formerly roadmap 008) are merged in because they matter most while the link to the pump is still unreliable (`docs/design-decisions.md`, link note).

This change adds no write path. `HaBridge` issues no Modbus request itself; it can ask the client to switch to a new gateway address (`reconnect`), which changes which address the client reads from. It consumes snapshots from the poll loop and a settings store. The one thing it can influence on the pump side is the read cadence: the poll interval setting (1 to 30 s, default 5 s, down from 10 s) is read by the poll loop and the client's 60 ms request spacing still applies.

## What Changes

- Add the MQTT client (`aiomqtt`): connection with an app-level availability topic and a retained last will, reconnect with backoff, and republish of discovery when Home Assistant restarts.
- Publish **read-only** entities by MQTT discovery for one device: temperatures, compressor and fan values, setpoints, pump state, operating mode, power mode and the active fault. Each uses the right `device_class`, `state_class` and unit; states are `enum` sensors with defined options, not free strings.
- Define the **retention and unavailability policy**: discovery and config state retained; sensor state not retained; a pump-level availability topic combined with the app-level one; no stale value is ever presented as current.
- Publish **diagnostic entities**: gateway link state, consecutive and total read failures, decode errors, last successful poll, poll duration, app version, board profile and its verification status.
- Add **connection settings entities** in Home Assistant: gateway host (`text`), gateway port and poll interval (`number`, `mode: box`), all `entity_category: config`. Changes are validated, persisted and applied live.
- Add **log throttling** to every recurring error path so an outage produces a bounded number of log lines and one recovery line.
- Change the default poll interval from 10 s to 5 s.
- Use `default_entity_id`, not `object_id`, in discovery (Home Assistant 2026.4 ignores `object_id`).

### Out of scope

- Any control of the pump (power, mode, setpoints, climate entity): that is `mqtt-controls` (007) and needs a verified profile.
- A Home Assistant custom component or config flow. "Configure" is delivered as config entities on the device page (decided with the maintainer).
- Broker host and credentials as entities. They stay in `config.yaml` or the environment.
- The poll loop and the board profiles. Changes 003 to 005 are merged and archived. This change tests `app/ha/` against fakes and wires it into `app/main.py` in group 8.
- Pump firmware or model readout: the MWH366 board exposes neither.

## Capabilities

### New Capabilities

- `mqtt-publishing`: broker connection, availability, retention, discovery, the read-only entity set with its schemas, and the diagnostic entities.
- `connection-settings`: the Home Assistant config entities for gateway host, port and poll interval, with validation, persistence and live apply.
- `log-throttling`: bounded, recoverable logging of recurring error conditions.

### Modified Capabilities

- `modbus-connection`: gateway host and port (TCP mode) become runtime-updatable and persisted; they were static. Serial mode still rejects them. Startup and logging no longer log each poll result.
- `modbus-client`: a TCP client reconnects to a new address on request (new requirement C6).
`readonly-probe` and `board-profiles` are unchanged.

## Impact

- Code: the poll loop's failure logs go through `LogThrottle` (`app/control/poll_loop.py`); the per-poll logging in `app/main.py` is removed; new `app/ha/` (client, entity catalogue, discovery builder, settings handler, ports), new `app/log_throttle.py`, changes to `app/config.py` (runtime-updatable gateway and poll interval), `app/modbus/client.py` (`reconnect`), `app/main.py` and `config.yaml.example`.
- Dependencies: none new (`aiomqtt` is already pinned).
- Docs: `docs/domain-conventions.md` (MQTT conventions), `docs/architecture.md`, `docs/design-decisions.md`, `docs/roadmap.md` (008 merged, poll default), `README.md`.
- Write allowlist: not touched. No `command_topic` exists on any pump entity. Safety rules 1 to 4 are unaffected; the safety review is still run because the change publishes pump state.
