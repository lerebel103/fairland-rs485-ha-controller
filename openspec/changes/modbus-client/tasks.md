# Tasks

Implement in order, test-first. Tick a task when its verify commands pass; every task ends with `make check` green. Scenario numbers: `C` refers to `specs/modbus-client/spec.md`, `B` to `specs/board-profiles/spec.md`.

Read only `design.md`, the delta specs, this file and the files listed in the design's "Files" section.

## 1. Poll plan in the profiles

- [x] 1.1 `model.py`: `Register.poll` (default true) and `BoardProfile.poll_blocks` with the B7 checks. Tests in `tests/unit/test_model.py`: one failing construction per B7.1 to B7.3 case. Covers B7.1–B7.3. Verify: `uv run pytest tests/unit/test_model.py -q`, `make check`.
- [x] 1.2 `boards/mwh298.py` and `boards/mwh366.py`: define `poll_blocks` (design decision 5; `mwh366` from the probe observations in `docs/boards/mwh366.md`, ask the user if ambiguous) and any `poll=False`. Tests in `test_boards.py`: plans satisfy read rules, cover every pollable register and every intended writable register. Verify: `uv run pytest tests/unit/test_boards.py -q`, `make check`.
- [x] 1.3 `scripts/render_modbus_map.py`: poll plan row in the read-rules table; run `make modbus-map`. Covers B7.4. Verify: `uv run pytest tests/unit/test_modbus_map_doc.py -q`, `make check`.

## 2. Shared classification

- [x] 2.1 Extract `classify_reply(spec, reply)` from `ReadOnlyLink._request` in `readonly_link.py`; no behaviour change. Verify: `uv run pytest tests/unit/test_readonly_link.py tests/unit/test_probe.py -q` unchanged and green, `make check`.

## 3. Client

- [x] 3.1 `client.py`: `ModbusClient` construction (profile, host, port, unit id, framing, injected clock), `read_block` restricted to poll-plan blocks, one lock, gap and quiet period. Tests in `tests/unit/test_client.py` with fakes. Covers C1.1–C1.3, C5.1, C5.2. Verify: `uv run pytest tests/unit/test_client.py -q`, `make check`.
- [x] 3.2 `PollSnapshot` and `poll()`: partial results, no stale values, connection loss mid-poll, RTU unconfirmed handling; the hypothesis property from the design. Covers C2.1–C2.4. Verify: as 3.1.
- [x] 3.3 Reconnect and backoff, demand-driven, with the disconnect counter disabled. Covers C3.1–C3.7. Verify: as 3.1.
- [x] 3.4 `write()` and `WriteResult`: gate, 05 or 06, read-back, no retry. Tests use verified copies; shipped profiles refuse everything and make no connection attempt. Covers C4.1–C4.6. Verify: as 3.1.

## 4. Documentation

- [x] 4.1 Update `docs/architecture.md` (client), `docs/modbus-map.md` (poll plan, writes with read-back), `docs/design-decisions.md` (decisions 1, 6, 7, 9 of the design), `docs/roadmap.md` (003 status). Verify: `make check`.

## 5. Final check

- [x] 5.1 `make check` green with the coverage floor unchanged; `npx -y @fission-ai/openspec@latest validate modbus-client` succeeds. Then `code-reviewer` and `safety-reviewer` once each, before any PR.
