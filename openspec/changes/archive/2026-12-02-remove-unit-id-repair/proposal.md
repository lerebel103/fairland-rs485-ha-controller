# Proposal: remove-unit-id-repair

## Why

The reference setup's earlier gateway dropped the first byte (the unit id) of every reply, and the probe had an opt-in workaround for it. The gateway has been replaced by a bridge that passes RTU frames through intact. A read-only probe on 2026-12-02 read all 26 standard blocks in two runs with no repair, no retry and no unconfirmed block, and the controller container polled 17 of 17 blocks on every cycle. The workaround and its plumbing no longer have a purpose.

**This change can reach the pump** only in the sense that it touches the code that sends reads (the probe and the client). It adds no request, widens no write allowlist and marks no profile verified.

## What Changes

- Remove the probe's `--restore-unit-id` flag and `app/modbus/rtu_repair.py` (`UnitIdRestorer`).
- Remove the `repaired` field from `BlockResult`, the report and the transcript. Transcript format version 2 becomes 3.
- Remove `restore_unit_id` from `ModbusClient`, `open_client`, `open_serial_client` (with its `trace_packet` hook), the `modbus` config section and `config.yaml.example`.
- Remove the old gateway (USR-WIFI232-610) limitation text from `AGENTS.md`, `README.md`, `docs/` and the board page, and the decisions that only existed for it.
- Delete the unstarted `client-unit-id-repair` change, which proposed to add the repair to the client.
- Spec `readonly-probe`: scenarios 3.9 and 3.10 removed, 1.2 and 8.1 amended. Scenario numbers stay as they are.

## Capabilities

### Modified Capabilities

- `readonly-probe`: R1 (arguments), R3 (bus rules), R8 (transcript).

## Impact

- Code: `app/config.py`, `app/main.py`, `app/modbus/client.py`, `app/modbus/probe.py`, `app/modbus/probe_report.py`, `app/modbus/readonly_link.py`; `app/modbus/rtu_repair.py` deleted.
- Tests: the repair tests are removed; the rest are updated.
- A `config.yaml` that still sets `restore_unit_id` keeps loading; the key is ignored.
- Transcripts written by the probe lose the `repaired` key.

## Out of scope

- RTU-over-TCP framing, `--keep-going` and the unconfirmed-block marking stay. They are protocol properties, not workarounds for the old gateway.
- The legacy `gateway:` config section and the probe's default port 4196 stay.
- Marking the `mwh366` profile verified or widening its write allowlist.
