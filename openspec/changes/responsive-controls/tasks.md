# Tasks

Scenario numbers: `L` is `specs/poll-loop/spec.md`, `K` is `specs/mqtt-controls/spec.md`.

## 1. Commands wake the loop

- [x] 1.1 Add `LastWrite.read_back`. In `app/control/poll_loop.py`, add `_commands_ready`, the `monotonic` parameter, `_idle_wait(duration)` racing the command event once a snapshot exists, and the command wake that applies the queue and resumes the remaining wait. Set `read_back` from the write result. Tests in `tests/unit/test_poll_loop.py`:
  - a command during the wait is written with no poll before it, and the next poll comes when the interval ends;
  - a command before the first poll waits for it;
  - a command during a poll is applied right after it;
  - no command gives exactly one `sleep_fn(poll_interval_s)` per cycle;
  - `stop()` still wakes the wait.

  Covers L1.5 to L1.8. Verify: `uv run pytest tests/unit/test_poll_loop.py -q`, `make check`.

## 2. Publish the read-back

- [x] 2.1 Add `HaBridge.offer_values`, and the `feed_bridge` path for `confirmed` and `mismatch`. Tests in `tests/unit/test_ha_bridge.py` and `tests/unit/test_main.py`:
  - a confirmed write publishes the new control state without a poll;
  - a mismatch publishes the pump's value (turbo shows smart);
  - a failed write publishes nothing;
  - diagnostics and availability are unchanged;
  - a read-back before any poll is ignored;
  - the control handler routes the next setpoint by the new operating mode.

  Covers K8.1 to K8.5. Verify: `uv run pytest tests/unit/test_ha_bridge.py tests/unit/test_main.py -q`, `make check`.

## 3. Docs and review

- [x] 3.1 Update `docs/architecture.md`, `docs/design-decisions.md` and `README.md`. Run `make check` and `npx -y @fission-ai/openspec@latest validate responsive-controls --strict`, then `safety-reviewer` once. Verify: both commands succeed.
