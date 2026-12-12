# Design

## Context

See `proposal.md` for the reason. Current state, read from the code:

- `PollLoop.run` (`app/control/poll_loop.py`) calls `await self._client.poll()` once per cycle. `poll()` is atomic from the loop's point of view, and only after it returns does the loop store the snapshot, notify subscribers and call `_apply_commands()`. `_apply_commands` writes at most the commands queued when it starts (`pending = len(queue)`), publishes each result to the subscribers, and has a `between_polls` flag that stops the burst when the next poll is due.
- `ModbusClient.poll` (`app/modbus/client.py`) takes `self._lock` once per block, not for the whole pass, so a write can already take the lock between two blocks. `write()` reads the block covering the register back through `_read_locked`.
- `run` captures `old_state = self._state` **before** `poll()` and passes it to `_notify_subscribers(old_state, self._state)` after the snapshot is stored. `feed_bridge` (`app/main.py`) reports a write when `new.last_write is not old.last_write`, and `HaBridge.offer_values` merges a read-back onto the latest snapshot; `HaBridge.offer` replaces it.
- `TimedClient.poll(self)` in `app/main.py` takes no argument.

If writes were simply allowed mid-pass, two things would go wrong: the pass-end snapshot would hold a reading of the written register taken before the write and would overwrite the fresh read-back in Home Assistant; and `old_state`, captured before the pass, would make the pass-end notification report the same write a second time (duplicate log, read-back offered again).

No rule in `AGENTS.md` or `docs/design-decisions.md` is contradicted. Writes still go through `ModbusClient.write` (codec gate, lock, gap, read-back).

## Goals / Non-Goals

**Goals:**
- A queued command waits for at most the block in progress.
- The pass-end snapshot never holds a reading older than a write made during the pass.
- Each write is notified once.

**Non-Goals:** see `proposal.md` (Out of scope). No concurrent writer task: the loop stays sequential.

## Decisions

**D1. A pause callback on `poll()`, in the loop's own task.** Alternatives rejected: a separate writer task racing the poll for the lock (two coroutines mutate `_state`, `last_write` and the notify order; the loop's single-task model is what keeps writes ordered and the result merging simple); splitting the pass into per-block calls from the loop (moves the snapshot assembly out of the client).

```python
# app/modbus/client.py
BetweenBlocks = Callable[[], Awaitable[Collection[str]]]   # returns the register keys it wrote

async def poll(self, between_blocks: BetweenBlocks | None = None) -> PollSnapshot: ...
```

Inside the existing block loop, after a block's result is appended (index `i`, `blocks = self._profile.poll_blocks`):

```python
if between_blocks is None or lost or i == len(blocks) - 1 or self._address_changes != changes:
    continue
written = await between_blocks()          # outside self._lock
for j in sorted({blocks.index(b) for key in written
                 if (b := self._profile.poll_block_for(self._profile.register(key))) is not None
                 and blocks.index(b) <= i}):          # already read in this pass
    async with self._lock:
        if self._address_changes != changes:
            break
        results[j] = await self._read_locked(_spec(blocks[j]))
    lost = lost or results[j].reason is FailReason.CONNECTION_LOST
```

`register(key)` raises `KeyError` for an unknown key and `poll_block_for` returns `None` for a register outside the plan: skip both (wrap the lookup in a small helper `_covering_index(key) -> int | None`). A block with index greater than `i` is left alone, because it is read later in its place and so already comes after the write (C9.4). The re-read goes through `_read_locked`, so it keeps the gap, the quiet period and the retries (C9.3). An exception from the callback propagates (C9.7); `PollLoop` already handles an exception from `poll()`.

**D2. The loop's callback applies the queue.** In `app/control/poll_loop.py`:

```python
async def _apply_commands(self, between_polls: bool = False) -> list[str]:   # returns the keys it attempted

async def _between_blocks(self) -> list[str]:
    if self._shutdown or not self._command_queue or self._state.poll_snapshot is None:
        return []                    # stop() requested, nothing queued, or the first pass (L8.2, L8.7)
    return await self._apply_commands()
```

`_apply_commands()` is called with `between_polls=False`, so the "next poll is due" cut-off does not apply inside a pass; its `pending = len(queue)` rule already bounds a burst to what was queued when the gap began (L8.3). The keys list is `command.key` of every command taken from the queue, including a command whose write raised (the client ignores keys it cannot map). `run` calls `self._client.poll(self._between_blocks)`. Connection loss: the client does not call the callback for the remaining blocks (C9.6), so the queued commands wait for the end of the pass (L8.9).

**D3. One notification per write.** In `run`, move `old_state = self._state` to **after** `poll()` returns (and into the `except` path, before the `POLL_RAISED` notification), so it already holds the writes made during the pass. The existing `_update_state_from_poll(self._state, snapshot)` already reads `self._state` after the await. Result: the pass-end notification differs from `old_state` only by the new snapshot (L8.6). `feed_bridge` and `HaBridge` need no change: during the pass the subscriber's `offer_values` merges the read-back onto the previous snapshot (it is ignored until a first pass has been offered, K8.4, which matches L8.2), and the pass-end snapshot then replaces it with one that already holds the post-write reading (D1).

**D4. `TimedClient.poll` forwards the callback.** `async def poll(self, between_blocks: BetweenBlocks | None = None)` in `app/main.py`, passes it on, and still records the pass duration. The scripted-block fake client in `tests/unit/test_poll_loop.py` accepts the argument and, when given one, calls it between its scripted blocks (so loop tests need no real client). `tests/unit/fakes.py` is unchanged.

**D5. Worst-case wait.** A command waits for the block in progress including its repeats: typically under 0.3 s, up to `(retries + 1) x (timeout + 1 s)` (4.5 s with the defaults) when a block is dead. Cutting a repeat short would need the retry loop to look at the queue; not done here (Out of scope).

**D6. Docs.** `docs/design-decisions.md`: a dated entry (commands between blocks, why the re-read, why the notification fix). `docs/architecture.md`: update the loop order if it describes it. No change to `docs/modbus-map.md`: the bus rules are the same.

## Risks / Trade-offs

- **The delay may not come from the pass wait alone** (write reply timing out at 0.5 s, read-back taken before the pump applies the write) → stated in the proposal; the maintainer re-tests on the pump after merge, and the other two causes stay open.
- **A write between blocks mixes pass times** (blocks before it predate the write) → only the written register's block is re-read; other registers may be one pass out of date, as they already are within a pass.
- **An extra read per written register already read in the pass** → one block (about 0.1 to 0.3 s), only when a command arrives.
- **A steady stream of commands lengthens a pass** → each gap writes only what was queued when it began; commands come from a person in Home Assistant; an overrunning pass follows the L5.4 rule.
- **A callback exception drops the pass** → same as any exception from `poll()` today (`POLL_RAISED`), and `_apply_commands` already catches write exceptions.

## Files to read for apply

`app/modbus/client.py` (`poll`, `_read_locked`, `_spec`), `app/modbus/model.py` (`poll_blocks`, `register`, `poll_block_for`), `app/control/poll_loop.py` (`run`, `_apply_commands`, `_update_state_from_poll`, `_notify_subscribers`), `app/main.py` (`TimedClient`, `feed_bridge`), `tests/unit/test_poll_loop.py` (the scripted-block fake client), `tests/unit/test_client.py`, `tests/unit/test_poll_loop.py`, `tests/unit/test_main.py`, and the two delta specs in this change.
