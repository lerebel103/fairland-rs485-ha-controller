# Tasks

Implement in order, test-first. Tick a task when its verify commands pass; every task ends with `make check` green. Scenario numbers refer to `specs/modbus-client/spec.md`. Start only after `modbus-client` is merged and archived.

Read only `design.md`, the delta spec, this file and the files listed in the design's "Files" section.

## 1. Repair in the client

- [ ] 1.1 `client.py`: `restore_unit_id` argument, `ValueError` with TCP framing, restorer passed to the connector on every (re)connect, `repaired` on blocks, repaired count on `PollSnapshot`. Tests in `tests/unit/test_client.py`. Covers C5.3, C5.4, C6.1–C6.4. Verify: `uv run pytest tests/unit/test_client.py -q`, `make check`.

## 2. Flush after a timeout

- [ ] 2.1 Reopen the socket after a timed-out request under RTU framing, replacing the unconfirmed rule for the client; keep it off for TCP. Covers C7.1–C7.3. Verify: as 1.1, plus `uv run pytest tests/unit/test_readonly_link.py -q` unchanged.

## 3. Live check and docs

- [ ] 3.1 With the user's go-ahead (`live-probe` skill, read-only), poll the reference unit twice with `restore_unit_id=True` and RTU framing; compare repeated values and the repaired count; record the result in `docs/boards/mwh366.md`. Verify: the user confirms the run; nothing written to the pump.
- [ ] 3.2 Update `docs/design-decisions.md` (reversal of the probe-only decision, the live result), `docs/modbus-map.md`, `docs/architecture.md`. Verify: `make check`.

## 4. Final check

- [ ] 4.1 `make check` green; `npx -y @fission-ai/openspec@latest validate client-unit-id-repair`; then `code-reviewer` and `safety-reviewer` once each.
