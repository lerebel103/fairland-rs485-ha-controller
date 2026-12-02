# Design: remove-unit-id-repair

## Decisions

1. **Remove, don't deprecate.** The project is pre-release and the flag was a diagnostic. `--restore-unit-id` is an unknown argument after this change, and argparse reports it.
2. **`trace_packet` goes with it.** Its only user was the restorer, so `open_client` and `open_serial_client` lose the parameter rather than keep an unused hook.
3. **Transcript version 3.** The `repaired` key is removed, so the format version is bumped from 2 to 3 (`TRANSCRIPT_FORMAT_VERSION`).
4. **Unconfirmed stays.** With RTU framing replies are matched by order, so a block after a timeout can be misattributed whatever the link. `unconfirmed` and its handling are unchanged.
5. **Config key ignored.** `modbus.restore_unit_id` is not validated any more. A leftover key in a user's file is ignored, like any unknown key.
6. **Spec numbering.** Scenarios 3.9 and 3.10 are removed and not reused, because other scenarios refer to 3.11.

## Files

Read: `app/modbus/probe.py`, `app/modbus/probe_report.py`, `app/modbus/readonly_link.py`, `app/modbus/client.py`, `app/config.py`, `app/main.py`, the matching tests, `openspec/specs/readonly-probe/spec.md`.

## Verification

`make check`, then (with the maintainer's go-ahead, `live-probe` skill) two read-only probe runs with `--framing rtu` and no repair flag, and a container poll with no warnings.
