# Design

## Context

See `proposal.md` for the reason. Current state, read from the code:

- `ModbusClient._read_locked` (`app/modbus/client.py`) sends one request per call. After a failed read it sleeps `QUIET_AFTER_FAILURE_S` (1.0 s, `app/modbus/readonly_link.py`). `poll()`, `read_block()` and the read-back inside `write()` all go through it, under `self._lock`. `_wait_gap()` enforces the board's `min_gap_s` before every request.
- pymodbus' own retries are off (`retries=0` in `open_client` and `open_serial_client`) and stay off. The probe also uses `open_client`; it must not change behaviour.
- `modbus.timeout` already exists in config (`ModbusConfig.timeout`, default 3.0, any finite number above zero), reaches the client through `build_client` in `app/main.py`, and is captured by the connector lambdas at construction. `merge_config_update` refuses it as static.
- Runtime settings follow one pattern: `SettingsHandler` (`app/ha/settings.py`) validates the payload, calls `SettingsPort.update` (implemented by `ConfigSettings` in `app/main.py`, which runs `merge_config_update`, `ConfigUpdater.update_config` and `Persistence.queue_save`), then applies the effect through `GatewayPort` (today only `reconnect`). Entities come from `app/ha/catalogue.py` and their bounds from `SETTING_FIELDS` in `app/ha/discovery.py`.

No rule in `AGENTS.md` or `docs/design-decisions.md` is contradicted. "Writes are confirmed and never retried" stays true; the doc sentence about reads is extended, not reversed.

## Goals / Non-Goals

**Goals:**
- A failed read is repeated up to `retries` times with the same request, inside the existing lock, gap and quiet period.
- `timeout` and `retries` are config options, runtime-editable from Home Assistant, persisted, with defaults 0.5 s and 2.

**Non-Goals:**
- No change to the write path, the probe, the poll plan, the gap, the quiet period or the backoff.
- No retry counter or diagnostic entity.
- No use of pymodbus' retry or timeout internals.

## Decisions

**D1. Retry inside `ModbusClient`, around the single-request body.** Rename the body of `_read_locked` to `_read_once(spec)` (unchanged). The new `_read_locked(spec)`:

```python
async def _read_locked(self, spec: BlockSpec) -> BlockResult:
    result = await self._read_once(spec)
    repeats = 0
    while repeats < self._retries and _repeatable(result):
        repeats += 1
        if self._framing is Framing.RTU:
            self._drop()          # flush: a late reply to the failed attempt cannot match the repeat
        logger.debug("repeating %s %d (%d of %d)", spec.table, spec.start, repeats, self._retries)
        result = await self._read_once(spec)
    return result

def _repeatable(result: BlockResult) -> bool:
    return result.outcome is Outcome.FAILED and result.reason in (
        FailReason.NO_REPLY, FailReason.GATEWAY_EXCEPTION, FailReason.WRONG_LENGTH)
```

`app/modbus/client.py` has no logger yet: add `import logging` and `logger = logging.getLogger(__name__)`.

Why here: `poll`, `read_block` and the write's read-back all call `_read_locked`, so one change covers them; the whole read, repeats included, runs under `self._lock`, so there is one master and `reconnect` waits (spec C7 Scenario 7.9). `_read_once` already waits the gap before sending and sleeps the quiet period after a failure (7.6). `write()` calls `self._client.write_*` directly and has no loop, so a write is never repeated (7.8). `CONNECTION_LOST` and `REFUSED` are not repeatable (7.5).

On RTU framing `_drop()` resets `_timed_out`, and `_read_once` reconnects through `_ensure_connected`, so the repeat is not marked `unconfirmed` (7.7). Alternatives rejected: pymodbus `retries=N` (no gap, no quiet period, no RTU flush; it also hides the attempt count); a retry in `PollLoop` (misses the write read-back and duplicates the gap logic); repeating the whole pass (multiplies traffic).

**D2. Constants and setters in `app/modbus/client.py`.**

```python
DEFAULT_TIMEOUT_S = 0.5
DEFAULT_RETRIES = 2
TIMEOUT_RANGE_S = (0.2, 30.0)
RETRIES_RANGE = (0, 5)

ModbusClient.__init__(..., timeout: float = DEFAULT_TIMEOUT_S, retries: int = DEFAULT_RETRIES, ...)
ModbusClient.timeout -> float       # property
ModbusClient.retries -> int         # property
async def set_timeout(self, seconds: float) -> None
def set_retries(self, retries: int) -> None
```

The constructor stores `self._timeout`, `self._retries` without range checks (config already validated; existing tests pass 1.5 and 2.0). The connector lambdas read `self._timeout` at each connect: `open_serial_client(..., self._timeout)` and `open_client(self._host, self._port, self._timeout, framing)`. Both setters raise `ValueError` first (finite number, not a bool, in range / int, not a bool, in range) and change nothing (8.3). `set_retries` assigns and returns. `set_timeout`:

```python
async with self._lock:        # waits for the request in flight
    self._timeout = float(seconds)
    self._drop()
    self._next_attempt_at = 0.0
    self._backoff_s = BACKOFF_START_S
    self._unproven = False
```

It mirrors `reconnect` but does not touch `_address_changes`, so a poll pass is not voided. Applying by closing the link is chosen because pymodbus 3.16.2 takes the timeout when the client is created and its per-request attribute has not been verified; closing needs no library internals. Cost: one reconnect per timeout change.

**D3. Config (`app/config.py`).**
- `ModbusConfig`: `timeout: float = DEFAULT_TIMEOUT_S`, new `retries: int = DEFAULT_RETRIES` (import the constants from `app.modbus.client`).
- `_parse_timeout(value, field_name)`: keep the string and bool handling; also require `TIMEOUT_RANGE_S[0] <= value <= TIMEOUT_RANGE_S[1]`; message `"{field_name}: must be a number from 0.2 to 30 seconds, got {value!r}"`.
- New `_parse_retries(value, field_name) -> int`: integer strings accepted (as `_parse_poll_interval`), bool and float refused, range 0 to 5.
- `load_config`: read `modbus_dict.get("timeout", DEFAULT_TIMEOUT_S)` and `modbus_dict.get("retries", DEFAULT_RETRIES)`; pass `retries=` to `ModbusConfig`. The legacy `gateway` section works because `modbus_dict` is already the chosen section (modbus-connection 8.4).
- `merge_config_update`: add `"modbus_timeout"` and `"modbus_retries"` to `updatable_fields`; add `"retries": old.modbus.retries` to `full_dict["modbus"]`; in the apply loop add `elif key == "modbus_timeout": full_dict["modbus"]["timeout"] = value` and `elif key == "modbus_retries": full_dict["modbus"]["retries"] = value` before the `else`. Out-of-range values then fail in `load_config` as a `ConfigError`, which `ConfigSettings.update` turns into `SettingRejectedError` (S9.6). The serial-mode refusal stays for host and port only.
- `Persistence._write`: after the control fields, compute `section = "gateway" if "modbus" not in data and "gateway" in data else "modbus"` for **both** modes (today only TCP does), ensure it is a dict, write `timeout` and `retries` into it; keep writing host and port only in TCP mode (config-and-state 5.6).
- `config.yaml.example`: `timeout: 0.5   # optional, default 0.5 (seconds, 0.2 to 30)` and `retries: 2   # optional, default 2 (0 to 5; failed reads are repeated, writes never)`; extend the comment above `host` to name them as editable from Home Assistant.

**D4. Home Assistant.**
- `app/ha/ports.py`: `SettingsPort` gains `modbus_timeout: float` and `modbus_retries: int`; `update(self, **changes: str | int | float)`. `GatewayPort` gains `async def set_timeout(self, seconds: float) -> None` and `def set_retries(self, retries: int) -> None`.
- `app/ha/keys.py`: `TIMEOUT_RANGE = "modbus_timeout_out_of_range"`, `RETRIES_RANGE = "modbus_retries_out_of_range"`, `APPLY_FAILED = "settings_apply_failed"`.
- `app/ha/settings.py`: `TIMEOUT, RETRIES = "modbus_timeout", "modbus_retries"`; `validate_timeout(raw) -> float`: decode as UTF-8 (reuse `_decode`), `re.fullmatch(r"[0-9]{1,2}(\.[0-9])?", s)` on an ASCII string, `float(s)`, range 0.2 to 30 else `ValueError`; `validate_retries(raw) -> int = _validate_int(raw, 0, 5)`. Extend `_STORE_NAME` (`TIMEOUT: "modbus_timeout"`, `RETRIES: "modbus_retries"`) and `_VALIDATORS`. `SettingsHandler.__init__` reads `settings.modbus_timeout` and `settings.modbus_retries`, falling back to 0.5 and 2 with a throttled warning (S7.3). `_value` and `_echo` cover both; the timeout state payload is `f"{value:g}"` (`0.5`, `3`, `2.5`). `startup_messages` publishes all five. In `handle`, after a successful update: for `TIMEOUT`, `await self._gateway.set_timeout(value)`; for `RETRIES`, `self._gateway.set_retries(value)`; each inside `try/except Exception` that logs once through `Keys.APPLY_FAILED` and leaves the setting as entered. `last_change` is set as for the others. No debounce. The `set_timeout` call waits for the client's lock, and the config and the handler already hold the new value by then, so it runs as a task tracked in `self._apply_tasks` and awaited through `asyncio.shield`: a cancelled handler (the bridge cancels it when the MQTT session fails) does not strand the client on the old timeout (S9.8). `aclose` cancels tasks still waiting. Retries need no task: `set_retries` is synchronous.
- `app/ha/catalogue.py`: two `_extra(..., "number", ..., category=cfg)` entries, `modbus_timeout` ("Modbus timeout", unit `s`) and `modbus_retries` ("Modbus retries"), after `poll_interval`.
- `app/ha/discovery.py`: `SETTING_FIELDS["modbus_timeout"] = {"mode": "box", "min": 0.2, "max": 30, "step": 0.1}` and `["modbus_retries"] = {"mode": "box", "min": 0, "max": 5, "step": 1}`.
- `app/ha/bridge.py`: add the two keys to the `self._commands` set (line 224).
- `app/main.py`: `build_client` passes `retries=modbus.retries` in both modes; `ConfigSettings` gets `modbus_timeout` and `modbus_retries` properties (`self._config().modbus.timeout` / `.retries`) and a `str | int | float` `update`. The `SettingsHandler` already receives the client as its `GatewayPort`.
- The bounds appear in `config.py`/`client.py` (via the constants), `ha/settings.py` and `ha/discovery.py` (literals, as for the existing settings). One unit test asserts the three agree.

**D5. Docs.** `docs/modbus-map.md` (the "Writes are confirmed and never retried" paragraph gets a sibling: reads are repeated, same request, same gap, never a write); `docs/design-decisions.md` (a dated entry for this decision, including the untested 0.5 s); `docs/config-updates.md` (add the two rows to the updatable table and drop `modbus.timeout` from the non-updatable list). At archive, `openspec/specs/connection-settings/spec.md` Purpose is edited to name the five settings.

**D6. Library logging (`app/main.py`).** pymodbus 3.16.2 writes every log record through one logger, `pymodbus.logging` (`pymodbus/logging.py`, `logging.getLogger(__name__)`), a child of `pymodbus`. `Log.error` appends the last packet frames (`>>>>> send:` / `recv:`) to the message unless the logger is at DEBUG; this is the "No response received after 0 retries" line. The package also registers a `pymodbus_internal` logger with a null handler. Nothing in the app configures logging except `logging.basicConfig(level=logging.INFO, ...)` in `main()`.

```python
def configure_logging(env: Mapping[str, str] | None = None) -> None:
```

It reads `LOG_LEVEL` from `env` (default `os.environ`), strips and upper-cases it, and accepts `DEBUG`, `INFO`, `WARNING`, `ERROR`; anything else uses `INFO` and, after the set-up, logs one warning through `logger` (`LOG_LEVEL=%r is not one of DEBUG, INFO, WARNING, ERROR; using INFO`, escaped with `safe_text`). It calls `logging.basicConfig(level=..., format=<the current format>)` and also `logging.getLogger().setLevel(level)`, so a repeat call or a pre-configured root takes the level too. For the `pymodbus` and `pymodbus_internal` loggers it sets the level to `logging.CRITICAL + 1` (nothing passes, `Log.critical` included) unless the level is `DEBUG`, where it sets `NOTSET` so they follow the root. `main()` calls `configure_logging()` in place of the `basicConfig` line, before anything is logged. The app's throttled read-failure warnings come from `app.control.poll_loop` and are not touched.

## Risks / Trade-offs

- **0.5 s is untested** → proposal flags it; a live soak after merge (maintainer) decides; the value is editable from Home Assistant without a restart. If it is too short, healthy replies are discarded and the first-try loss rises.
- **A lost read now costs `timeout + 1 s` per attempt.** Worst case for a dead pump behind a live gateway is 76.5 s a pass at the defaults (68 s today). The poll loop already handles a pass longer than the interval (`poll-loop` Scenario 5.4: the next poll starts at once, missed periods are not caught up).
- **RTU framing flushes by reconnecting before each repeat.** On a gateway that tends to drop the first request after connecting, repeats can fail more often there → the maintainer can set retries to 0 in RTU mode; the reference setup in TCP framing is unaffected.
- **A timeout change closes the link** → one reconnect; with retries on, a lost first read after it is recovered.
- **Breaking config validation** (`timeout` below 0.2 now refuses to start) → named in the proposal and in the error text.
- **A real pymodbus fault is hidden at the default level.** The app still reports failed reads and a lost connection through its own throttled logs; `LOG_LEVEL=DEBUG` brings the library output back.
- **Extra traffic** only follows a failed read, uses the same block shape, and goes through the gap, so the bus rules in `docs/modbus-map.md` hold.

## Files to read for apply

`app/modbus/client.py`, `app/modbus/readonly_link.py` (constants only), `app/config.py` (sections named in D3), `app/main.py` (`build_client`, `ConfigSettings`), `app/ha/settings.py`, `app/ha/ports.py`, `app/ha/keys.py`, `app/ha/catalogue.py` (the `cfg` block), `app/ha/discovery.py` (`SETTING_FIELDS`), `app/ha/bridge.py` (line 224), `app/main.py` (`main`, logging), `config.yaml.example`, `tests/unit/fakes.py` (`FakeSettings`, `FakeGateway`, `FakeClient`), `tests/unit/test_client.py`, `test_config.py`, `test_ha_settings.py`, `test_ha_discovery.py`, `test_ha_catalogue.py`, `test_main.py`, and the four delta specs in this change.
