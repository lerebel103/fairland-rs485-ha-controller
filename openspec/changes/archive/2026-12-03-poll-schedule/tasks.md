# Tasks

- [x] 1.1 Change `app/control/poll_loop.py` to schedule start-to-start (`_cycle_start`, `next_start`). Add `_interval_changed`, set by `_on_config_update` only when the interval changes, and make `_idle_wait` report why it ended (timeout, commands or reschedule). Yield before a poll that is already due. Tests in `tests/unit/test_poll_loop.py` (`TestStartToStart`):
  - the poll time is not added to the cycle;
  - an overrun polls at once and does not catch up;
  - a shorter interval during the wait applies at once, or polls at once if already due;
  - a longer interval extends the wait;
  - an unchanged interval does not interrupt it.

  Covers L5.1, L5.3 to L5.5. Verify: `uv run pytest tests/unit/test_poll_loop.py -q`, `make check`.
- [x] 1.2 Correct `docs/design-decisions.md` (poll interval). Verify: `make check`, `npx -y @fission-ai/openspec@latest validate poll-schedule --strict`.
- [x] 1.3 Safety review fixes: re-plan `next_start` after every wake (a change during a command write was lost); tests for a change during a poll (L5.1), during a command write, a setpoint-only update (L5.5) and a raising poll that overruns; note continuous-polling command latency in `docs/design-decisions.md`. Verify: `make check`.
