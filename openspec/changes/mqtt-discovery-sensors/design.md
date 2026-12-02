## Context

`app/modbus/` holds the board profiles, codec and fault decoding; changes 003 to 005 (client, settings store, poll loop) are merged and archived; there is no MQTT code yet. See `proposal.md` for motivation. Findings that shape the design:

- Home Assistant 2026.4 no longer reads `object_id` in MQTT discovery; `default_entity_id` replaces it. The reference project (`lerebel103/gw-charger-controller`) still sends `object_id`.
- The reference project's patterns kept here: one shared availability topic with a retained last will, retained discovery, skipping publishes instead of writing `unavailable`, `expire_after` on sensors, echoing the current value after a rejected command, and `LogThrottle`.
- Deficiencies fixed here: no `origin`, no `enum` device class, number inputs without `mode: box`, discovery cleared on shutdown (entities vanish from Home Assistant), no handling of `homeassistant/status`, inconsistent throttling of error paths, retained commands not guarded.
- Full read pass is about 26 blocks at 60 ms spacing, so about 1.6 s. The 1 s interval minimum therefore means "start the next pass immediately"; passes never overlap. That is the poll loop's rule (change 005); this change only stores and displays the number.

## Goals / Non-Goals

**Goals:** a correct, read-only Home Assistant device; settings editable from the device page; quiet logs under failure; testable with no broker and no hardware.

**Non-Goals:** pump control; a custom component or config flow; broker settings in Home Assistant; deciding how 003 to 005 are built.

## Decisions

- **Settings are MQTT config entities, not a config flow.** `text` and `number` (`mode: box`) with `entity_category: config` appear only on the device page's Configuration section and are never auto-added to dashboards. Alternative: a custom integration with a real Reconfigure menu; rejected because it reverses the decision to stay a standalone service (`docs/design-decisions.md`) and doubles what the maintainer ships.
- **Per-entity discovery, not device-based discovery.** One retained payload per entity at `homeassistant/<component>/<node>_<key>/config`. Device-based discovery (one payload with `components`) was considered; per-entity keeps entities individually removable and matches the reference project.
- **Pure core, thin I/O shell.** Discovery payloads, state messages and validation are pure functions returning data; one small class talks to `aiomqtt`. Tests cover the pure parts exhaustively and the shell against a fake.
- **Two availability topics, `availability_mode: all`.** App-level `fairland/<node>/availability` (last will) and pump-level `fairland/<node>/pump/availability`. Pump entities list both; diagnostics and settings list the app topic only. Pump goes `offline` after 3 consecutive passes with no successful block (`PUMP_OFFLINE_AFTER = 3`) and `online` on the first pass with one.
- **State is not retained; discovery, availability and settings state are.** A retained sensor value outlives the app and looks current. `expire_after = 10 × poll interval` covers a silent app that the broker still shows as connected.
- **Latest-wins publishing slot, not a queue.** While the broker is down only the newest snapshot is kept, so memory is bounded and the first publish after recovery is current.
- **Enum options are slugs of the profile's value names.** `super silence` becomes `super_silence`. HA translates the display. Unknown raw values are dropped and counted, never published.
- **One fault sensor plus a problem binary sensor.** An enum holds one value, so it shows the lowest-address active code as the pump displays it (`E3`, not a slug; `none` if clear); the attributes topic carries the full list. A `fault_description` text sensor lists the short name of every active fault (`No fault` if clear).
- **`default_entity_id` is `<component>.<node>_<key>`.** Stable across restarts, so history survives.
- **Dependency on the poll loop and settings store through two ports.** `app/ha/ports.py` declares what this change consumes; tests use fakes. The merged `PollSnapshot` differs from the port, so an adapter in `app/main.py` converts it; `app/ha/` never imports the poll loop.
- **The gateway can change at runtime (maintainer decision, 2026-12-02).** `ConfigUpdater` accepts `gateway` host and port in TCP mode and `poll_interval_s` (integer 1 to 30, default 5). `ModbusClient.reconnect(host, port)` waits for the in-flight request, closes the link and switches address; the next read reconnects with the existing backoff. Unit id, framing and write rules never change. Serial mode refuses. Alternative: restart the container on change; rejected because the address is expected to change often.
- **Log throttling copied in shape from the reference project, extended.** Injectable clock, escaped and truncated untrusted text, constant keys only, and a test that enforces bounded output for a one-hour outage.

## Files

| Path | Action |
|---|---|
| `app/log_throttle.py` | create: `LogThrottle`, `safe_text` |
| `app/ha/__init__.py` | create |
| `app/ha/ports.py` | create: `PollSnapshot`, `SettingsPort`, `GatewayPort` |
| `app/ha/topics.py` | create: topic and id builders |
| `app/ha/catalogue.py` | create: `EntitySpec`, `build_catalogue(profile)`, `EXCLUDED_KEYS` |
| `app/ha/discovery.py` | create: `build_discovery(...)` |
| `app/ha/state.py` | create: `build_state_messages(...)`, `Diagnostics` |
| `app/ha/settings.py` | create: validators, `SettingsHandler` |
| `app/ha/bridge.py` | create: `HaBridge` (session, run loop, birth handling) |
| `app/config.py` | modify: host, port (TCP) and `poll_interval_s` runtime-updatable and persisted; default 5; `device_id`; `Persistence.flush` |
| `app/modbus/client.py` | modify: `async reconnect(host, port)` |
| `app/main.py`, `config.yaml.example` | modify: `ConfigSettings` (`SettingsPort`), `TimedClient`, `adapt_snapshot`, bridge wiring; the temporary poll logging is removed |
| `tests/unit/test_log_throttle.py`, `test_ha_topics.py`, `test_ha_catalogue.py`, `test_ha_discovery.py`, `test_ha_state.py`, `test_ha_settings.py`, `test_ha_bridge.py`, `test_ha_no_write.py` | create |
| `tests/unit/test_config.py`, `tests/unit/test_client.py`, `tests/unit/test_main.py` | modify |
| `tests/unit/fakes.py` | modify: `FakeMqtt`, `FakeClock`, `FakeSettings`, `FakeGateway` |
| `docs/domain-conventions.md`, `docs/architecture.md`, `docs/design-decisions.md`, `docs/roadmap.md`, `README.md` | modify |

The implementer reads only these files, `app/config.py`, `app/modbus/client.py`, `app/control/poll_loop.py`, the delta specs, `app/modbus/model.py`, `app/modbus/boards/__init__.py`, `app/modbus/boards/mwh366.py`, `app/modbus/faults.py` and `docs/boards/mwh366.md`.

## Interfaces

```python
# app/ha/ports.py
@dataclass(frozen=True, slots=True)
class PollSnapshot:
    taken_at: datetime                       # UTC, tz-aware
    duration_s: float
    blocks_ok: int
    blocks_failed: int
    values: Mapping[str, float | int | bool] # decoded, only keys read this pass
    active_faults: tuple[Fault, ...]         # from decode_faults
    faults_read: bool                        # fault block read this pass

class SettingsPort(Protocol):
    gateway_host: str | None
    gateway_port: int
    poll_interval_s: int
    def update(self, **changes: str | int) -> None: ...   # schedule debounced persistence

class GatewayPort(Protocol):
    async def reconnect(self, host: str, port: int) -> None: ...

# app/modbus/client.py (added)
class ModbusClient:
    async def reconnect(self, host: str, port: int) -> None   # TCP only; serial raises
```

```python
# app/log_throttle.py
class LogThrottle:
    def __init__(self, logger, suppress_seconds: float = 60.0, clock: Callable[[], float] = time.monotonic): ...
    def warning/info/error(self, key: str, msg: str, *args) -> None
    def clear(self, key: str) -> None      # one info line if it was logged
    def reset(self, key: str) -> None      # silent
def safe_text(value: object, limit: int = 64) -> str   # truncate, escape control characters
```

```python
# app/ha/catalogue.py
@dataclass(frozen=True, slots=True)
class EntitySpec:
    key: str                        # register key, or "diag_<name>" for diagnostics
    component: Literal["sensor", "binary_sensor", "text", "number"]
    name: str
    unit: str | None
    device_class: str | None
    state_class: Literal["measurement", "total_increasing"] | None
    category: Literal["diagnostic", "config"] | None
    enabled_by_default: bool
    options: tuple[str, ...] | None  # enum sensors
    pump: bool                       # True: pump availability applies
def build_catalogue(profile: BoardProfile) -> tuple[EntitySpec, ...]
EXCLUDED_KEYS: frozenset[str]       # unit_id, forced_defrost, factory_reset, power_off_memory and service parameters
```

`build_catalogue` maps register keys through a table in the module (device class, state class per key); a profile register that is neither mapped nor in `EXCLUDED_KEYS` raises at call time, and a test calls it for every profile so a new register cannot be forgotten. Rules: unit `°C`, `A`, `V`, `Hz`, `%`, `RPM` from the register; `enabled_by_default=False` for `Evidence.COMMUNITY` and the `din*`/`out*` bits; compressor power (`compressor_power_est`, from `compressor_current × pfc_voltage`) is derived in `state.py` and exists only when both inputs are present.

```python
# app/ha/discovery.py
def build_discovery(profile, node: str, version: str, interval_s: int,
                    settings: SettingsPort) -> list[tuple[str, dict]]   # (topic, payload); caller publishes retained
# app/ha/state.py
@dataclass(frozen=True, slots=True)
class Message: topic: str; payload: str; retain: bool
def build_state_messages(profile, node, snap: PollSnapshot | None, diag: Diagnostics) -> list[Message]
# app/ha/settings.py
def validate_host(raw: str) -> str; validate_port(raw: str) -> int; validate_interval(raw: str) -> int  # raise ValueError
class SettingsHandler:
    async def handle(self, topic: str, payload: bytes, retained: bool) -> list[Message]   # echo messages
```

`validate_*` accept exactly what spec S3 allows, using `str.isascii()` and a fixed regex; no `float()` on port or interval input (it admits `nan`, `inf`, `4196.0`).

## Topic layout

`node` defaults to `pool_heat_pump` (config key `device_id`, validated `[a-z0-9_]{1,32}`).

| Purpose | Topic | Retain |
|---|---|---|
| App availability | `fairland/<node>/availability` | yes |
| Pump availability | `fairland/<node>/pump/availability` | yes |
| Pump state | `fairland/<node>/<component>/<key>/state` | no |
| Fault attributes | `fairland/<node>/sensor/fault/attributes` | no |
| Diagnostics state | `fairland/<node>/diagnostic/<name>/state` | no |
| Setting state | `fairland/<node>/settings/<key>/state` | yes |
| Setting command | `fairland/<node>/settings/<key>/set` | commands never retained |
| Discovery | `homeassistant/<component>/<node>_<key>/config` | yes |

Retained messages use QoS 1; non-retained state and diagnostics use QoS 0, because the next poll replaces a lost reading and QoS 1 would only queue stale ones. The app subscribes to the three `set` topics and `homeassistant/status`. A retained message on a `set` topic is ignored (S5). Birth handling waits a random 0 to 5 s before republishing, so a large installation does not stampede the broker.

## Entity catalogue (mwh366)

| Entities | Class | Unit | State class |
|---|---|---|---|
| `inlet_temp`, `outlet_temp`, `ambient_temp`, `exhaust_temp`, `evaporator_coil_temp`, `suction_temp`, `exchanger_coil_temp`, `cooling_plate_temp` | `temperature` | °C | measurement |
| `target_temp_auto`, `target_temp_heating`, `target_temp_cooling` | `temperature` | °C | measurement |
| `compressor_freq`, `compressor_target_freq` | `frequency` | Hz | measurement |
| `compressor_current` | `current` | A | measurement |
| `pfc_voltage`, `supply_voltage` (disabled) | `voltage` | V | measurement |
| `compressor_speed_pct` | none | % | measurement |
| `eev_opening` | none | none | measurement |
| `fan_speed` | none | RPM | measurement |
| `compressor_power_est` | `apparent_power` | VA | measurement |
| `operating_mode`, `power_mode`, `fault` | `enum` | | |
| `power`, `running`, `fault_active` | `power`, `running`, `problem` | | |
| `defrosting`, `compressor_demand` | none | | |
| `din1`–`din5`, `out1`–`out9`, `auto_temp_min` to `cooling_temp_max` (disabled) | per kind | | |
| Diagnostics (category `diagnostic`) | see spec P9 | | |
| Settings (category `config`) | `text`, `number` box | | |

Unit and class per key live in the catalogue module and are asserted by a table-driven test against the spec scenarios 5.1 to 5.4.

## Error handling

- Every recurring failure goes through one module-level `LogThrottle` with a constant key from a `Keys` namespace (spec L3 and L5). A test greps `app/ha/` and `app/log_throttle.py` for direct `logger.warning`/`error` calls outside `LogThrottle` and fails on any.
- `HaBridge.run()` catches `aiomqtt.MqttError`, clears pump-independent state, and retries with `exponential_backoff` capped at 60 s. Poll handling never awaits a publish while holding the snapshot slot.
- A handler exception on one message is logged through the throttle with `safe_text` and the loop continues.
- The password is never passed to a logger; the `aiomqtt` client is built in one function and exceptions are logged with `safe_text(exc)`.

## Risks / Trade-offs

- [Snapshot shape] The merged `PollSnapshot` is not the port's shape → the adapter in `app/main.py` is tested, and `app/ha/` stays unaware of the poll loop.
- [Reconnect races] A reconnect during a pass could split a read across two addresses → `reconnect` takes the client's request lock, so it waits for the in-flight request.
- [Unverified map] Entity names and classes describe register meanings that are field-plausible but not verified on the AXCR21V → uncertain entities are disabled by default and the verification status is a diagnostic entity.
- [Slug changes] If a profile renames a value name, the enum option changes and history breaks → options are pinned by a test per profile.
- [Poll interval 1 s] A pass can take longer than 1 s → documented; the loop's rule, not this change's.
- [Home Assistant behaviour] `default_entity_id` and `device_class: enum` requirements are version-dependent → payloads are checked against the documented fields in tests, not against a running Home Assistant. The maintainer confirms on a real instance after merge.
