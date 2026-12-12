# Tasks

Scenario numbers: `L` is `specs/poll-loop/spec.md`, `C` is `specs/modbus-client/spec.md`. Design decisions are `D1` to `D6` in `design.md`. Every task is test-first and leaves `make check` green.

## 1. Client: pause between blocks and re-read written blocks

- [x] 1.1 In `app/modbus/client.py` add the `BetweenBlocks` alias, the optional `between_blocks` argument of `poll()`, the callback call, the covering-block lookup helper and the re-read (D1). Tests in `tests/unit/test_client.py` with the existing fake link:
  - without a callback the requests, snapshot and `complete` are exactly as before;
  - the callback is awaited after every block but the last, and a `write()` issued from it takes the lock and is sent between two blocks with the gap kept;
  - a returned key whose block was already read: that block is read again, the snapshot holds the second reading (also after a failed or mismatched write), and a failed re-read leaves its registers out and `complete` false;
  - a key whose block comes later is read once in its place; several keys in one block cause one re-read; an unknown key and a key outside the plan are ignored;
  - the re-read is repeated like any read (retries apply);
  - after a lost connection or an address change the callback is not called again;
  - an exception from the callback propagates and no further block is read.
  Covers C9.1 to C9.7. Verify: `uv run pytest tests/unit/test_client.py -q`, `make check`.

## 2. Poll loop: commands between blocks, one notification per write

- [x] 2.1 In `app/control/poll_loop.py` make `_apply_commands` return the keys it attempted, add `_between_blocks`, call `self._client.poll(self._between_blocks)`, and capture `old_state` after `poll()` returns and in the exception path (D2, D3). In `app/main.py` make `TimedClient.poll` accept and forward the callback, and in `tests/unit/test_poll_loop.py` make the scripted-block fake client's `poll` accept it and call it between its scripted blocks (D4). Tests in `tests/unit/test_poll_loop.py` and `tests/unit/test_main.py`:
  - a command queued while block 3 is being read is written before block 4 and its read-back reaches the subscribers before the poll ends; the remaining blocks are still read;
  - a command queued during the first poll waits for it (no write in the first poll);
  - three commands queued before a gap are written in FIFO order in that gap, and one queued during those writes waits for the next gap;
  - a `mismatch`, a `failed` result and a raising write are recorded as before and the poll goes on;
  - the snapshot stored at the end of a poll that contained a write holds the post-write reading, and the pass-end notification does not report the write again (no second failure log, no second `offer_values`), checked through `feed_bridge` with a fake bridge;
  - `stop()` during the poll starts no further command; a lost connection applies no command between the remaining blocks and the queue is drained after the poll;
  - a poll lengthened by writes is followed at once by the next poll;
  - existing tests for 1.5, 1.6, 1.8 and the queue limit pass unchanged; update the one for Scenario 1.7 to the new text.
  Covers L1.7, L3.3, L8.1 to L8.9. Verify: `uv run pytest tests/unit/test_poll_loop.py tests/unit/test_main.py -q`, `make check`.
- [x] 2.2 End-to-end test in `tests/unit/test_main.py`: a real `ModbusClient` on a fake connector, a real `PollLoop` and `feed_bridge` with a fake bridge; a power command arrives mid-pass; assert the write is sent between two blocks, the read-back is offered before the pass ends, and the final snapshot offered for that pass shows the new power state, never the old one. Covers L8.1, L8.5, L8.6. Verify: `uv run pytest tests/unit/test_main.py -q`, `make check`.

## 3. Docs and review

- [x] 3.1 Update `docs/design-decisions.md` (dated entry) and `docs/architecture.md` if it describes the loop order (D6). Verify: `make check` (includes the Modbus map doc check) and `grep -n "between" docs/design-decisions.md` shows the entry.
- [x] 3.2 Run `make check` and `npx -y @fission-ai/openspec@latest validate commands-between-blocks --strict`, then `code-reviewer` and `safety-reviewer` once each from `.claude/agents/` (the change can reach the pump: it changes when writes are sent), and fix what they find in at most one follow-up round. Verify: both commands succeed and the reviews report no blocking finding.

## Workflow follow-up

- Archive the change after merge (`openspec-archive-change`).
- The maintainer re-tests the power switch and the thermostat modes against the real pump and reads the `Poll duration` sensor. If commands are still slow, the cause is a write reply timing out at the 0.5 s timeout or a read-back taken before the pump applies the write; no task here can prove it.
