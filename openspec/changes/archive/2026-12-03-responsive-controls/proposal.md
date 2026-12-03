## Why

In live use, a Home Assistant command takes about 12 to 25 s to show up on the device page. That's too slow to use. Two things in the design cause it.
1. A queued command waits until the poll loop's next poll (up to `poll_interval_s`, 10 s in the reference config), and then for that poll to run (about 2 to 3 s), before it is written.
2. The write's read-back confirms the new value, but that value is not published. Home Assistant only sees it after a further idle wait and poll.

On top of this, Home Assistant entities without optimistic mode snap back to the old value until the state topic changes, so the command looks as if it was rejected.

**This change affects when writes reach the pump.** A command is written as soon as it is queued instead of after the next poll. It does not change what can be written: the allowlist, validation, single master, 60 ms spacing and read-back are unchanged.

## What Changes

- **A. Commands wake the poll loop.** A command queued while the loop is idle, once a first poll has completed, is applied straight away with no poll before it. The next poll keeps its schedule. A command queued during a poll is applied when that poll ends. The interval wait is unchanged when no command arrives.
- **B. Confirmed values are published at once.** When a write ends `confirmed` or `mismatch`, the read-back raw value (what the pump reports) is merged into the values the bridge publishes. Home Assistant updates about 0.2 s after the write, and the control handler routes the next command from the new value. Diagnostics, pump availability and poll counters are not advanced by this.
- `LastWrite` gains `read_back`.

## Capabilities

### Modified Capabilities
- `poll-loop`: L1 (polling cycle): commands are applied between polls.
- `mqtt-controls`: new K8 (read-back published straight away).

## Out of Scope

- Cutting a command into a poll that is already running (decided 2026-12-03: commands wait for a running poll to finish).
- Optimistic state in Home Assistant.
- Changing the poll interval.
