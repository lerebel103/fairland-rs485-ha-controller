## Context

The evidence is on `docs/boards/mwh366.md` (Verification on the AXCR21V). `app/modbus/boards/mwh366.py` sets `_INTENDED_WRITABLE = {"power", "power_mode"}` and `verification=Verification.UNVERIFIED`. `BoardProfile.may_write` and `codec.encode` already implement the gate. Nothing in the app calls `PollLoop.enqueue_command` or `ModbusClient.write` today (checked with grep, 2026-12-03).

## Decisions

- **Keep the gate code.** Only the data changes, so the safety logic stays the same and unverified profiles (`mwh298`) still refuse every write.
- **Use the `mwh298` allowlist.** `_from_mwh298` keeps `app_writable` for keys in `_INTENDED_WRITABLE`. Widening the set to the six keys gives the same flags as `mwh298`.
- **Tests stay pinned, with new values.** The `mwh366` pins name the six keys exactly. The "unverified refuses everything" tests move to `mwh298` and to an unverified copy of `mwh366` made with `dataclasses.replace`.

## Files

| Path | Action |
|---|---|
| `app/modbus/boards/mwh366.py` | `_INTENDED_WRITABLE` with six keys; `verification=Verification.VERIFIED`; module docstring |
| `tests/unit/test_boards.py`, `tests/unit/test_model.py`, `tests/unit/test_codec.py`, `tests/unit/test_client.py` | update pins |
| `docs/boards/mwh366.md` | status line, Verification table; tables re-rendered by `make modbus-map` |
| `AGENTS.md`, `docs/modbus-map.md`, `docs/design-decisions.md`, `README.md`, `docs/roadmap.md` | state the new facts |

## Risks

- **Writes become reachable.** Only through `ModbusClient.write`, which encodes, checks the allowlist, writes once and reads back. The first caller is 007, which carries its own safety review.
- **Turbo** may be accepted and ignored without flow. 007 shows the read-back state, so Home Assistant shows smart.
