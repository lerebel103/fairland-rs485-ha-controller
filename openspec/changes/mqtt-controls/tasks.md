# Tasks

Implement in order, test-first. Tick a task when its verify commands pass; every task ends with `make check` green. Scenario numbers: `K` is `specs/mqtt-controls/spec.md`, `P` is `specs/mqtt-publishing/spec.md`, `L` is `specs/poll-loop/spec.md`.

Read only `design.md`, the delta specs, this file and the files listed in the design's "Files" section. Do not mark any profile verified and do not change an allowlist. `mwh366` is already verified (change `verify-mwh366`); `mwh298` is not, so tests use `dataclasses.replace(..., verification=VERIFIED)` for it and an unverified copy of `mwh366` for K1.1.

## 1. Poll loop value type

- [x] 1.1 Widen `Command.value` and `PollLoop.enqueue_command` to `int | float | bool` in `app/control/poll_loop.py`. Tests in `tests/unit/test_poll_loop.py`: a float reaches a fake client unchanged, and a `ValueError` from the client is recorded as a failed write while later commands still run. Covers L3.4. Verify: `uv run pytest tests/unit/test_poll_loop.py -q`, `make check`.

## 2. Ports and topics

- [x] 2.1 Add `CommandPort` and `CommandRejectedError` to `app/ha/ports.py`, `control_command` and `control_state` to `app/ha/topics.py`, `FakeCommands` to `tests/unit/fakes.py`. Tests in `tests/unit/test_ha_topics.py`. Verify: `uv run pytest tests/unit/test_ha_topics.py -q`, `make check`.

## 3. Control catalogue

- [x] 3.1 Create `app/ha/controls.py` with `ControlSpec` and `build_controls(profile)`. Tests in `tests/unit/test_ha_controls.py`: an unverified profile gives `()`; shipped `mwh366` and a verified `mwh298` give the full set in K1.2 including `climate`; a verified profile with `operating_mode` removed from its allowlist gives no `climate` and no operating-mode select; every spec's key satisfies `profile.may_write`. Covers K1.1–K1.3. Verify: `uv run pytest tests/unit/test_ha_controls.py -q`, `make check`.

## 4. Discovery and state

- [x] 4.1 Add control discovery to `app/ha/discovery.py` (`switch`, `select`, `number` with `mode: box`, min, max, step, unit; both availability topics; no command `retain`). Cases in `tests/unit/test_ha_discovery.py`. Covers K1.2, K1.3, K4.2. Verify: `uv run pytest tests/unit/test_ha_discovery.py -q`, `make check`.
- [x] 4.2 Add control state messages to `app/ha/state.py` (`ON`/`OFF`, option slug, decimal), published only for values present in the snapshot. Cases in `tests/unit/test_ha_state.py`. Covers K3.1, K3.3. Verify: `uv run pytest tests/unit/test_ha_state.py -q`, `make check`.

## 5. Command handling

- [x] 5.1 Add `ControlHandler.handle` in `app/ha/controls.py`: validation tables for switch, select and number (`ON`, `on`, empty, `1`; unknown option; `nan`, `inf`, `-1`, `1e1`, off-step, out of range, non-UTF-8), hypothesis property that a handler never raises and queues only values inside range, rejection echoes current state, retained messages ignored, queue-full handling, offline pump rejection, second gate on `may_write`. Covers K2.1–K2.4, K3.1, K3.2, K3.4, K4.1. Verify: `uv run pytest tests/unit/test_ha_controls.py -q`, `make check`.
- [x] 5.2 Wire throttle keys in `app/ha/keys.py`; test that 1000 invalid commands give at most 2 log lines and no password appears in logs. Covers K6.1. Verify: `uv run pytest tests/unit/test_ha_controls.py tests/unit/test_log_throttle.py -q`, `make check`.

## 6. Bridge

- [x] 6.1 In `app/ha/bridge.py` subscribe to control command topics, route them to `ControlHandler`, republish discovery on `homeassistant/status` `online`, and clear retained discovery of control entities when `build_controls` is empty. Cases in `tests/unit/test_ha_bridge.py` with `FakeMqtt`. Covers K1.1, K1.4, K4.1. Verify: `uv run pytest tests/unit/test_ha_bridge.py -q`, `make check`.

## 7. No direct pump access

- [ ] 7.1 Update `tests/unit/test_ha_no_write.py`: the fake `CommandPort` records calls; random topics and payloads through the bridge must give only `enqueue` calls whose key passes `may_write`; the AST scan still forbids `pymodbus`, `codec`, the client and `write_*` in `app/ha/`. Covers P10.1, P10.2. Verify: `uv run pytest tests/unit/test_ha_no_write.py -q`, `make check`.

## 8. Wiring

- [ ] 8.1 In `app/main.py` implement `CommandPort` over `PollLoop.enqueue_command` (map `QueueFullError` to `CommandRejectedError`) and pass it to `HaBridge`; in `feed_bridge`, log a new `mismatch` or `failed` `last_write` once through the throttle. Test in `tests/unit/test_main.py`: with an unverified profile no control topic is subscribed; with the shipped `mwh366`, a valid command reaches the poll loop queue; a failed write logs one warning and repeated failures stay bounded. Covers K1.1, K3.1, K7.1, K7.2. Verify: `uv run pytest tests/unit/test_main.py -q`, `make check`.

## 9. Climate

- [ ] 9.1 Add the `climate` entity (when K1.3 allows it) to controls, discovery and state: hvac modes `off`, `auto`, `heat`, `cool`; target temperature from the active setpoint with its min, max and 1 °C step; current temperature from `inlet_temp`; presets from `power_mode`. Command handling per K5.1–K5.4, including power before mode. Tests in `test_ha_controls.py` and `test_ha_discovery.py`. Verify: `uv run pytest tests/unit/test_ha_controls.py tests/unit/test_ha_discovery.py -q`, `make check`.

## 10. Documentation and close

- [ ] 10.1 Update `docs/domain-conventions.md` (control topics, no retain, state from read-back), `docs/architecture.md`, `docs/design-decisions.md` (double gating, climate mapping), `docs/roadmap.md` (007 done), `README.md` (the controls and climate entity, that state follows the pump, and that turbo needs water flow). Verify: `make check`.
- [ ] 10.2 Run `make check` and `npx -y @fission-ai/openspec@latest validate mqtt-controls --strict`. Then run `code-reviewer` and `safety-reviewer` once each. Verify: both commands succeed.
