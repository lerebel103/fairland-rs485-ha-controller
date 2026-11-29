# Design: client-unit-id-repair

## Context

On the reference setup every reply loses its unit-id byte and many arrive bit-shifted; 4 to 13 of 26 blocks answered per probe run. `UnitIdRestorer` (a pymodbus `trace_packet` hook) already repairs the clean ones safely and is tested. `open_client` already accepts `trace_packet`. The client currently marks every block after a timeout `unconfirmed` and drops it from the snapshot, which on this link would leave almost nothing.

## Decisions

1. **Reuse, don't copy.** `ModbusClient(restore_unit_id=True)` builds a `UnitIdRestorer`, passes it as `trace_packet` to `open_client` (also on every reconnect), and reads `restorer.restored` to set `repaired` per block, as `ReadOnlyLink` does. No change to `rtu_repair.py`.
2. **Opt-in, RTU only.** Default false; with TCP framing it is a `ValueError`. A healthy gateway never needs it.
3. **Reads only.** The restorer handles read replies; write echoes are not repaired. A write whose ack is lost is `failed`, not retried, as C4.5. Whether to read back anyway to report the real state after a lost ack is left to a later change (open question).
4. **Flush instead of distrusting.** Reopening the socket after a timeout (after the 1 s quiet period) discards bytes the gateway had buffered for the old request, so the next reply is for the next request. This replaces "unconfirmed for the rest of the run" for the client; `ReadOnlyLink` keeps its rule (probe behaviour unchanged). A reply later than timeout plus quiet period (4 s) could still cross over; the repair's checks (function code, length, CRC) do not bind the address. Accepted risk, to be measured in the live run (task 3.1) by comparing repeated polls.
5. **Repair is workaround, not fix.** Documented as such; the root cause stays an open question.

## Evidence so far

Probe, five runs on 2026-11-30 with the repair: 10 to 14 of 26 blocks answered per run; 23 of 24 repeatedly answered blocks identical across runs, the other a live voltage (316 to 317 V). See `docs/boards/mwh366.md`. This shows no misattribution in a small idle-pump sample; it does not prove it cannot happen.

## Risks

- A repaired block is validated by CRC and shape, not by address; a stray reply of the same shape could be taken for another block. The flush in decision 4 narrows this; values from repaired blocks should still be treated as lower-confidence by later layers (the `repaired` flag is exposed).
- Reopening after each timeout adds connect latency; on this link a poll may take tens of seconds.
- Reverses a recorded decision; needs the user's approval, given by asking for this plan.

## Files

Read: `app/modbus/client.py`, `app/modbus/rtu_repair.py`, `app/modbus/readonly_link.py` (`open_client`, `ReadOnlyLink` repair wiring), `tests/unit/test_client.py`, `tests/unit/fakes.py`, `docs/design-decisions.md`.

Change: `app/modbus/client.py`, `tests/unit/test_client.py`; `docs/design-decisions.md`, `docs/modbus-map.md`, `docs/architecture.md`.

## Test strategy

Fakes feed truncated and intact replies through a real `UnitIdRestorer`; cases for restored ok, CRC mismatch, wrong length, write ack not repaired, flush after timeout (reconnect count) and no flush under TCP framing. A hypothesis property: the snapshot never contains a register from a block that was not ok.

## Open questions

- After a lost write ack, read back to report the real state?
- Should later layers expose `repaired` as a diagnostic entity (change 008)?
