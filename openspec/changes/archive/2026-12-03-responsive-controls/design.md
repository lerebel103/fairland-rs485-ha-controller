## Context

`PollLoop.run` (`app/control/poll_loop.py`) loops `_idle_wait()` → `client.poll()` → `_apply_commands()` → notify. `_idle_wait` ends only on the interval or `stop()` (`self._wake`). `_apply_commands` stores a `LastWrite` per command and notifies subscribers. `feed_bridge` (`app/main.py`) offers the bridge a snapshot only when `poll_snapshot` changes. `HaBridge.offer` advances link and diagnostics, calls `ControlHandler.observe`, and puts the snapshot in the latest-wins slot.

## Decisions

- **A separate event for commands.** `self._commands_ready: asyncio.Event` is set by `enqueue_command` and `enqueue_commands`. `_idle_wait(duration)` also races it, but only if `self._state.poll_snapshot is not None` (L1.6). On a command wake the loop calls `_apply_commands()` and waits again for `deadline - monotonic()`, where `deadline` is the time the interval started plus `poll_interval_s`. With no command wake, `_idle_wait` is called with exactly `poll_interval_s`, so the existing timing (L1.8, L5) is unchanged. `monotonic` is injectable (default `time.monotonic`). The event is cleared before each wait, and a non-empty queue at that point ends the wait at once.
- **No poll before a command write.** The client's write reads back through the covering poll block, so the write is still confirmed. The setpoint routing uses the latest values, which B keeps current.
- **The read-back travels in `LastWrite`.** `LastWrite.read_back: int | None = None` (raw) is set from `WriteResult.read_back` for `confirmed` and `mismatch`.
- **`HaBridge.offer_values(values)` publishes without counting a pass.** It merges decoded values into the latest offered snapshot (`dataclasses.replace(snapshot, values={**snapshot.values, **values})`), calls `ControlHandler.observe` with the merged values, and puts the result in the slot. It does not call `advance_link` or `advance_diagnostics`. It is ignored if no snapshot was offered yet (K8.4). `offer` stores the latest snapshot for it.
- **`feed_bridge` decodes.** On a new `last_write` with `read_back` set and result `confirmed` or `mismatch`, it calls `bridge.offer_values(_decoded_values(profile, {key: read_back}))`.

## Files

| Path | Action |
|---|---|
| `app/state.py` | `LastWrite.read_back` |
| `app/control/poll_loop.py` | `_commands_ready`, `_idle_wait(duration)`, the command wake, `monotonic` param, `read_back` in `LastWrite` |
| `app/ha/bridge.py` | `offer_values`, keep the latest offered snapshot |
| `app/main.py` | `feed_bridge` read-back path |
| `tests/unit/test_poll_loop.py`, `tests/unit/test_ha_bridge.py`, `tests/unit/test_main.py` | tests |
| `docs/architecture.md`, `docs/design-decisions.md`, `README.md` | how fast a change shows |

## Risks

- **More writes sooner.** These are the same writes as before, only earlier. The queue bound (100), client lock and 60 ms spacing are unchanged. A burst of commands is written back to back at bus speed instead of being held for the next poll. That is the queue's existing behaviour after a poll.
- **The slot holds merged values.** If a poll is published at the same moment, the newest offer wins. The poll's values are newer or equal, because a poll runs after the write.
