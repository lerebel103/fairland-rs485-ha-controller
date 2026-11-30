# Design: modbus-client

## Context

The probe's `ReadOnlyLink` already holds the hard-won pymodbus handling (connection without library retries, disabled disconnect counter, reply classification, gap, quiet period after failure). It is read-only by construction and its guarantee (R2) must stay. The controller needs reads plus gated writes, reconnect and a profile-driven poll plan. Link behaviour on the reference setup is poor (many blocks fail), so partial results are the normal case.

## Decisions

1. **New `ModbusClient`; `ReadOnlyLink` is untouched in behaviour.** The probe's "no write method reachable" guarantee is easier to keep by not growing that class. Shared code is extracted, not inherited: `classify_reply(spec, reply) -> BlockResult` and `open_client`, `Framing`, `BlockResult`, `Outcome`, `FailReason` are imported by `client.py` from `readonly_link.py`. `ReadOnlyLink._request` calls `classify_reply`; its tests pass unchanged.
2. **One lock, one clock.** A single `asyncio.Lock` serialises every request; the gap is measured from the end of the previous request, reads and writes alike. Injected `sleep` and `monotonic` as in the link, so tests run without waiting.
3. **Reads are checked against the profile.** `read_block(BlockDef)` accepts only blocks of `profile.poll_blocks` (all of which satisfy the read rules, B7.1) and raises `ValueError` otherwise. No allowed-set object: the profile is the allowed set. `poll()` and `write()` read plan blocks too.
4. **Snapshots never carry stale data.** `PollSnapshot` (frozen) holds `values: Mapping[str, int | bool]` raw by register key, `blocks: tuple[BlockResult, ...]`, `taken_at: datetime` (UTC), `complete: bool`. A register in a failed block is absent. Decoding stays with the codec; the snapshot is raw so the poll loop (005) decides presentation.
5. **Poll plan is profile data.** `BoardProfile.poll_blocks` is validated at construction (B7). `Register.poll: bool = True` lets a profile exclude registers the unit is known not to serve. For `mwh366` the initial plan is the probe plan minus blocks the recorded probe observations (`docs/boards/mwh366.md`) show refused on the reference unit, in blocks of 3 (8-register reads never answered). No refusals are recorded there, so the plan follows the mapped registers instead: the smallest ordered set of 3-register blocks covering every mapped register except `unit_id` (holding 200, a service parameter, `poll=False`), not the 0-32 probe sweep. Anything uncertain stays in and simply fails softly. For `mwh298`, the vendor's fixed shapes.
6. **Reconnect is demand-driven, not a background task.** `poll()` and `write()` call `_ensure_connected()`, which attempts a connect only when `now >= next_attempt_at`; on failure the delay doubles from 1 s to 60 s, on success it resets. No task to cancel or leak; the poll loop's interval drives retries. Disabled library reconnect (`reconnect_delay=0`) is kept. The backoff resets only when a request is answered on the new connection, not on connecting; a connection lost before that keeps growing it, and one lost after it waits the 1 s quiet period before the next attempt. Any exception from the connector counts as a failed attempt.
7. **Writes: gate first, send once, confirm by read.** Order: `codec.encode` (raises `PermissionError` or `ValueError` before any I/O, including connecting) → write (05 coil / 06 holding) → read back via the first `poll_blocks` entry covering the register → compare. Never retried: a repeated write after a timeout can double-apply, and with one master a mismatch is reported instead. `WriteResult` is `confirmed | mismatch | failed` with raw values and reason.
8. **No unit-id repair in the client.** Per the earlier decision it is a probe diagnostic. A repaired-free link means many failed reads; accepted and tolerated by decision 4.
9. **Unconfirmed order-matched replies.** With RTU framing, after a timeout later "ok" replies may be offset. The client carries the link's `unconfirmed` flag on `BlockResult`; the snapshot excludes unconfirmed blocks from `values` and marks `complete` false until a reconnect resets the stream (the client closes and reopens the socket after a timeout in RTU framing, which flushes it; `poll()`, `write()` and `read_block()` all do this before their first request). Settled here because it affects correctness of published data.

## Risks

- Reads on a lossy link cost time: a failed block adds a 1 s quiet period; a full poll of a bad run may take tens of seconds. The poll loop (005) must not overlap polls.
- `poll_blocks` for `mwh366` is provisional until verification; a wrong block only fails softly.
- Writes are untested against hardware by design. The first live write needs its own approved change (verification).

## Files

Read: `app/modbus/readonly_link.py`, `app/modbus/model.py`, `app/modbus/codec.py`, `app/modbus/boards/mwh298.py`, `app/modbus/boards/mwh366.py`, `tests/unit/fakes.py`, `tests/unit/test_readonly_link.py`, `docs/boards/mwh366.md` (probe observations), `scripts/render_modbus_map.py`.

Change: new `app/modbus/client.py`, `tests/unit/test_client.py`; `app/modbus/readonly_link.py` (extract `classify_reply`); `app/modbus/model.py`, both profiles, `tests/unit/test_model.py`, `test_boards.py`; `scripts/render_modbus_map.py` and the generated board pages; `docs/architecture.md`, `docs/modbus-map.md`, `docs/roadmap.md`, `docs/design-decisions.md`.

## Test strategy

Fakes for the pymodbus client (extend `tests/unit/fakes.py` with write methods and scripted replies); injected `sleep` and `monotonic`. Hypothesis property: for any scripted mix of ok/refused/failed blocks, the snapshot contains exactly the registers of ok blocks, and request starts are at least `min_gap_s` apart. Write tests use a verified copy of each profile (`dataclasses.replace`), as `test_codec.py` does; shipped profiles must refuse every write.

## Open questions

- Which blocks to drop from the `mwh366` plan: settled in task 2.2 from the recorded observations; ask the user if they are ambiguous.
