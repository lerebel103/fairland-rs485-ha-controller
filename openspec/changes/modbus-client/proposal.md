# Proposal: modbus-client

## Why

Everything after the probe (poll loop, MQTT, controls) needs one component that talks to the pump: reads the selected board's blocks, keeps the bus rules, survives a bad link, and is the only place a write can leave the app. The probe's link is read-only by construction and stops at the first lost connection; the controller must keep going. On the reference setup 4 to 13 of 26 blocks succeed per run, so tolerating failed reads is a requirement, not an edge case.

**This change can reach the pump** (reads on every poll, and writes in code). No write can happen in practice: both shipped profiles are unverified, so every write is refused. Verifying a profile is out of scope and stays its own decision.

## What Changes

- New `app/modbus/client.py`: an async `ModbusClient` with
  - connect, reconnect with exponential backoff and a cap, and a `connected` state;
  - one request at a time, spaced by the board's minimum gap, shared by reads and writes;
  - `poll()`: reads the board's poll plan and returns an immutable `PollSnapshot` (raw values per register, a result per block, timestamp); a failed block leaves its registers `None`, never stale;
  - `write(key, value)`: encodes through the codec (so unverified or off-allowlist is refused before any I/O), sends function 05 or 06, then reads the value back and reports confirmed or mismatch.
- `BoardProfile` gains `poll_blocks`, the blocks the controller reads each cycle (a subset of what the probe tries, only addresses the unit serves). Modifies `board-profiles`.
- Extract the reply classification from `readonly_link.py` so the client and the probe share it. The probe's behaviour does not change.
- No unit-id repair in the client (probe-only workaround, see `docs/design-decisions.md`). RTU framing over TCP is supported, as in the probe.

## Capabilities

### New Capabilities
- `modbus-client`: block reads, request spacing, reconnect and backoff, allowlisted writes with read-back.

### Modified Capabilities
- `board-profiles`: a profile defines `poll_blocks`, validated against its read rules and register map.

## Impact

- Code: new `client.py`; `model.py` (`poll_blocks`); both profiles; `readonly_link.py` (extract only); tests.
- Docs: `docs/architecture.md`, `docs/modbus-map.md` (poll plan in the read-rules table), `docs/boards/*.md` (regenerated), `docs/roadmap.md`.
- No new dependencies.

## Out of scope

- Marking any profile verified, widening an allowlist, or writing to a real pump.
- Config loading, the poll loop schedule, command queue, MQTT (changes 004 to 006).
- Restoring the lost unit-id byte in the controller; fixing the gateway link.
- Live hardware runs (need the user's go-ahead per `live-probe`).
