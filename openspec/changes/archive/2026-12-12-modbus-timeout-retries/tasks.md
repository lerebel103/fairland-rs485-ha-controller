# Tasks

Scenario numbers: `C` is `specs/modbus-client/spec.md`, `R` is `specs/modbus-connection/spec.md`, `CS` is `specs/config-and-state/spec.md`, `S` is `specs/connection-settings/spec.md`. Design decisions are `D1` to `D5` in `design.md`. Every task is test-first and leaves `make check` green.

## 1. Modbus client: retries, timeout and their setters

- [x] 1.1 In `app/modbus/client.py` add `import logging` and `logger`, the constants `DEFAULT_TIMEOUT_S = 0.5`, `DEFAULT_RETRIES = 2`, `TIMEOUT_RANGE_S`, `RETRIES_RANGE`, the `retries` constructor argument, and the repeat loop of D1 (`_read_once`, `_read_locked`, `_repeatable`). The connector lambdas read `self._timeout`. Tests in `tests/unit/test_client.py` with the existing fake link and clock:
  - no reply then a reply: `ok`, two requests, pass `complete`;
  - three misses with retries 2: `failed` `no_reply` after exactly three requests, next block still read;
  - retries 0: one request;
  - gateway exception and wrong length are repeated; a Modbus exception (`refused`) and a lost connection are not;
  - each repeat waits the gap plus the quiet period and asks for the same block;
  - RTU framing reopens the connection before the repeat and the repeat is not `unconfirmed`; TCP framing does not reopen;
  - the read-back after a write is repeated, the write is sent once whatever the retries;
  - a `reconnect` requested during a repeat waits until the read, repeats included, is done.
  Covers C7.1 to C7.9. Verify: `uv run pytest tests/unit/test_client.py -q`, `make check`.
- [x] 1.2 Add the `timeout` and `retries` properties, `set_retries` and `set_timeout` (D2). Tests in `tests/unit/test_client.py`:
  - `set_retries` takes effect on the next read and leaves the link open;
  - `set_timeout` waits for a request in flight, closes the link, and the next connect receives the new timeout (assert the connector is called with it), with no backoff wait and without voiding a poll pass;
  - values outside 0.2 to 30 or 0 to 5, non-finite, non-integer retries and booleans raise `ValueError` and change nothing;
  - a client built with no arguments has 0.5 s and 2 retries.
  Update any existing test that relied on the old 3.0 s default. Covers C8.1 to C8.4. Verify: `uv run pytest tests/unit/test_client.py -q`, `make check`.

## 2. Config: options, validation, update and persistence

- [x] 2.1 In `app/config.py` add `ModbusConfig.retries`, the new default and range in `_parse_timeout`, `_parse_retries`, and the `load_config` reads (D3). Update `config.yaml.example`. Tests in `tests/unit/test_config.py`:
  - defaults 0.5 and 2 when omitted, including in a legacy `gateway`-only file;
  - `timeout: 0.2` and `30` accepted; `0`, `0.1`, `31`, `-1`, `nan`, `inf`, `"abc"`, `true` raise `ConfigError` naming `timeout`;
  - `retries: 0` and `5` accepted, `"3"` accepted; `-1`, `6`, `1.5`, `true`, `"x"` raise `ConfigError` naming `retries`;
  - `config.yaml.example` loads and documents both options.
  Covers R4.1 to R4.4, R8.1 to R8.5. Verify: `uv run pytest tests/unit/test_config.py -q`, `make check`.
- [x] 2.2 In `merge_config_update` add the two updatable keys and the apply branches; in `Persistence._write` write `timeout` and `retries` for both modes into the right section (D3). Tests in `tests/unit/test_config.py`:
  - a valid timeout or retries update applies, calls the callbacks and keeps every other field, in TCP and serial mode;
  - out-of-range or wrong-type values raise `ConfigError` naming the field and change nothing;
  - a host or port update in serial mode is still refused;
  - the saved file holds both values in the `modbus` section, in the `gateway` section of a legacy file, keeps other keys, and leaves serial fields as they were.
  Covers R5.1 to R5.4, CS5.6, CS7.1 to CS7.5. Verify: `uv run pytest tests/unit/test_config.py -q`, `make check`.

## 3. Home Assistant settings and wiring

- [x] 3.1 In `app/ha/ports.py`, `keys.py` and `settings.py` add the port members, keys, `validate_timeout`, `validate_retries`, the handler state, echo, startup messages and apply calls (D4). Extend `FakeSettings` and `FakeGateway` in `tests/unit/fakes.py`. Tests in `tests/unit/test_ha_settings.py`:
  - accepted timeouts `0.2`, `0.5`, `1`, `2.5`, `30`, `30.0`; rejected `0.1`, `31`, `0.25`, `-1`, `1e1`, ` 1`, `abc`, `nan`, `inf`, empty, invalid UTF-8;
  - accepted retries `0` to `5`; rejected `6`, `-1`, `1.5`, `abc`, `nan`, empty;
  - a rejected payload leaves the setting, the store and the gateway untouched, echoes the old value and logs one throttled warning with the payload escaped and truncated;
  - a valid change updates the store, publishes the echo retained, and calls `set_timeout` or `set_retries` once; an equal value only republishes;
  - a store refusal keeps the old value and logs once; a persist failure keeps the new value; a failing gateway call logs once through `Keys.APPLY_FAILED`;
  - a retained command is ignored and republished;
  - stored values out of range fall back to 0.5 and 2 with one warning; startup publishes all five settings; the timeout echoes as `0.5`.
  - a handler cancelled while `set_timeout` waits still delivers the timeout to the gateway once it is free, and `aclose` abandons a change still waiting (PR #17 review).
  Covers S7.1 to S7.3, S8.1 to S8.5, S9.1 to S9.8. Verify: `uv run pytest tests/unit/test_ha_settings.py -q`, `make check`.
- [x] 3.2 In `app/ha/catalogue.py`, `discovery.py` and `bridge.py` add the two entities, their `SETTING_FIELDS` and the command subscriptions (D4). Update the entity-count assertions. Tests in `tests/unit/test_ha_discovery.py`, `test_ha_catalogue.py` and `test_ha_bridge.py`:
  - both entities are `number`, `mode: box`, `entity_category: config`, with min, max, step and unit as specified, named `Modbus timeout` and `Modbus retries`, present in TCP and serial mode;
  - they list only the app availability topic, and no command topic sets `retain`;
  - the bridge subscribes to both command topics and routes a message to the handler;
  - the bounds in `config.py`, `client.py`, `settings.py` and `discovery.py` agree.
  Covers S1.1 to S1.6, S5.2. Verify: `uv run pytest tests/unit/test_ha_discovery.py tests/unit/test_ha_catalogue.py tests/unit/test_ha_bridge.py -q`, `make check`.
- [x] 3.3 In `app/main.py` pass `retries` in `build_client` and add the `ConfigSettings` properties and widened `update` (D4). Tests in `tests/unit/test_main.py`:
  - `build_client` gives the client the configured timeout and retries in TCP and serial mode;
  - an end-to-end settings command (fake MQTT message through the handler, real `ConfigSettings`, `ConfigUpdater`, `Persistence` on a temp file and a real `ModbusClient` with a fake connector) changes the client's retries and timeout, queues the save, and a refused value changes nothing;
  - `tests/unit/test_ha_no_write.py` still passes: no settings command reaches a Modbus write.
  Covers S9.1 to S9.4, S9.6, R5.4. Verify: `uv run pytest tests/unit/test_main.py tests/unit/test_ha_no_write.py -q`, `make check`.

- [x] 3.4 In `app/main.py` add `configure_logging(env=None)` (D6) and call it from `main()` in place of the `basicConfig` line. Tests in `tests/unit/test_main.py` with the real `logging` module (a handler on the `pymodbus.logging` logger, root and `pymodbus` levels restored after each test), driving the library's own `Log.error` and `Log.debug`:
  - default level: no record on the handler, for an error and for a debug trace (R9.1);
  - `LOG_LEVEL=DEBUG` (and `debug`): both records arrive (R9.2);
  - default level: an app warning through a `LogThrottle` on an `app.*` logger is still emitted (R9.3);
  - `LOG_LEVEL=loud` falls back to INFO, with one warning naming the variable, and the pymodbus loggers are silent (R9.4); `WARNING` and `ERROR` set the root level.
  Covers R9.1 to R9.4. Verify: `uv run pytest tests/unit/test_main.py -q`, `make check`.

## 4. Docs and review

- [x] 4.1 Update `docs/modbus-map.md`, `docs/design-decisions.md` (dated entry, including the untested 0.5 s default) and `docs/config-updates.md` (updatable table and non-updatable list), document `LOG_LEVEL` in `README.md` (where the setup is described; `docs/dev-workflow.md` lists no environment variables), and grep `README.md` and `docs/` for any other mention of the 3 s timeout or the three settings and fix it. Edit the Purpose of `openspec/specs/connection-settings/spec.md` to name the five settings. Verify: `make check` (includes the Modbus map doc check) and `grep -rn "timeout" docs/config-updates.md` shows the new rows.
- [x] 4.2 Run `make check` and `npx -y @fission-ai/openspec@latest validate modbus-timeout-retries --strict`, then `code-reviewer` and `safety-reviewer` once each from `.claude/agents/`, and fix what they find in at most one follow-up round. Verify: both commands succeed and the reviews report no blocking finding.

## Workflow follow-up

- Archive the change after merge (`openspec-archive-change`).
- The maintainer verifies the 0.5 s default and the retries against the real pump with a soak (the probe's `--timeout` option, no retries) and adjusts them from Home Assistant; no task here can prove them.
- The unmerged trial branch `chore/probe-retries` and its worktree can be deleted: the probe keeps its no-retry rule.
