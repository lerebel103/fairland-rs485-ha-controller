# Proposal: client-unit-id-repair

## Why

A live read-only check of `ModbusClient.poll()` on the reference unit (2026-11-29, PR 6) timed out on all 17 blocks. The transparent USR-WIFI232-610 drops the first byte of every reply, the unit id, so pymodbus never sees a valid frame. The probe survives this with `--restore-unit-id`; the client does not have it, so the controller cannot read this unit at all. Without this change nothing after 003 can be run on the reference setup.

**This change can reach the pump** (reads on every poll). It adds no write path and does not touch any allowlist or verification state.

## What Changes

- **Reverses a recorded decision** (`docs/design-decisions.md`, "Probe may restore a lost unit-id byte ... not for the controller"): the controller client may restore the lost byte, opt-in, reusing `UnitIdRestorer` from `rtu_repair.py`, under the same rule (only when function code, byte count and CRC of the restored frame match the request).
- `ModbusClient` gains `restore_unit_id: bool = False`, allowed only with RTU framing. Repaired blocks carry `repaired=True` through `BlockResult`.
- Reads only. A write acknowledgement that loses its unit id is not repaired: the write is reported `failed` as today and never retried.
- With RTU framing the client reopens the socket after any timed-out request, before the next one, so a late reply cannot be matched to the wrong request. This replaces the current rule where every later block of a poll is `unconfirmed` (which, on this link, would discard most of each snapshot).
- The snapshot reports how many blocks were repaired.

## Capabilities

### New Capabilities
None.

### Modified Capabilities
- `modbus-client`: C5 (transport options) allows opt-in unit-id repair; new C6 (repaired reads) and C7 (stream flush after a timeout). Requires `modbus-client` to be archived first.

## Impact

- Code: `app/modbus/client.py`, `app/modbus/rtu_repair.py` (reuse only), tests.
- Docs: `docs/design-decisions.md` (the reversal, and the live finding), `docs/modbus-map.md`, `docs/architecture.md`.
- No new dependencies.

## Out of scope

- Fixing the link itself (bus bias, another gateway). The repair is a workaround and stays opt-in.
- Repairing write acknowledgements, and any write or verification change.
- Config loading of the option (change 004); here it is a constructor argument.
- The live run needs the user's go-ahead in that session (`live-probe`).
