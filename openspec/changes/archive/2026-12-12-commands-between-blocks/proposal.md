# Proposal

## Why

The controller can reach the pump: this change moves **when** a queued write is sent, from after a whole poll pass to between the blocks of a pass. It adds no write, no new request shape and no new register, and it leaves the write allowlist, the verification status and the request gap unchanged. A write still goes through `ModbusClient.write`, the same lock and the same 60 ms gap.

Today the poll loop runs a pass of 17 reads to the end before it looks at the command queue. A command that arrives mid-pass waits for the rest of the pass. A failed read costs `timeout + 1 s` per attempt, so with the roughly 13 % first-try loss seen in the 2026-12-11 soaks a pass takes about 3 to 6 s, close to the 5 s poll interval. On the real unit the maintainer sees a power toggle and thermostat mode changes in Home Assistant snap back to the old state and take about 5 s to settle. Commands should take precedence over polling.

**Not proven:** the delay may also come from the write's reply timing out at the new 0.5 s default, or from a read-back taken before the pump applies the write. This change removes only the wait behind the pass. It does not touch those two.

## What Changes

- **Commands between blocks.** After each block of a pass except the last, the poll loop applies the commands queued so far (FIFO, as today), then the pass continues. A command now waits for at most the block being read, repeats included, not for the whole pass.
- **No stale value from the same pass.** If a block that covers a written register was already read earlier in the pass, the client reads that block again right after the write and uses the new reading, so the pass-end snapshot never carries a value older than the write and cannot overwrite the write's read-back in Home Assistant. This applies whether the write was confirmed, mismatched or failed.
- **One notification per write.** The pass-end notification no longer repeats writes already notified during the pass (no duplicate "write ended failed" log, no stale read-back published again).
- The first pass after start is unchanged: commands wait for it, as today.
- Out of scope, as before: the 100-command queue limit, the 5 s interval rule, and the retry and timeout settings.

## Capabilities

### New Capabilities

None.

### Modified Capabilities

- `poll-loop`: commands are applied between the blocks of a pass; the queue is drained "after a poll or between its blocks"; scenario 1.7 changes; new requirement for the pass behaviour.
- `modbus-client`: `poll()` can pause between blocks for the caller and re-reads the blocks covering registers written meanwhile.

## Impact

- Code: `app/modbus/client.py` (`poll`), `app/control/poll_loop.py` (`run`, `_apply_commands`), `app/main.py` (`TimedClient.poll`).
- Docs: `docs/design-decisions.md`, `docs/architecture.md` if it describes the loop order.
- Pump traffic: the same requests in a different order, plus one extra read of a block per written register already read in that pass (about 0.1 to 0.3 s). Spacing, shapes and the single master are unchanged.
- A pass that contains writes takes longer by the time of those writes. The start-to-start schedule is unchanged, so an overrunning pass is followed at once by the next one (poll-loop L5.4).

## Out of scope

- Repeating or lengthening the timeout of a write, and re-reading after a read-back mismatch.
- Interrupting a read that is already being repeated: a command waits for the block in progress, up to `(retries + 1) x (timeout + 1 s)` in the worst case (4.5 s with the defaults on a dead block).
- Any change to the probe, the write-check program, the poll plan or the write allowlist.
