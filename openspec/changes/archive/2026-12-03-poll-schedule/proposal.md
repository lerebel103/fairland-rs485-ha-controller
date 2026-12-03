## Why

In live use, a 10 s interval gave a poll about every 11.5 s. The loop waited the full interval after the previous poll and its writes ended, and a poll takes about 1.5 s on the RS485 bus. A change of interval from Home Assistant also only applied once the wait already running had ended. `docs/design-decisions.md` described the interval as a start-to-start target, while the poll-loop spec (L5.1) and the code were end-to-start.

This change affects when polls reach the pump, not what is sent. Reads, spacing, the single master and writes are unchanged.

## What Changes

- **Start-to-start schedule:** each poll is due one interval after the previous poll started. If a poll overruns, the next one starts at once, and missed periods are not caught up.
- **Live interval changes:** a changed interval re-plans the wait in progress, from the previous poll's start. 10 s to 5 s takes effect straight away.
- **The loop yields before a poll that is already due,** so back-to-back polls never starve the event loop.
- The design-decision text is corrected to match.

## Capabilities

### Modified Capabilities
- `poll-loop`: L5 (poll interval changes).

## Out of Scope

- Polling at start-up before the first interval.
- Changing the read plan or bus timing.
