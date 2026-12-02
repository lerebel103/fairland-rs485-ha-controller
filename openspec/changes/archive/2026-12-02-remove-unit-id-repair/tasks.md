# Tasks: remove-unit-id-repair

Each task leaves `make check` green.

1. - [x] Remove the restorer and the `repaired` field
   - Scenarios: readonly-probe 3.9 and 3.10 removed, 8.1 (version 3)
   - Files: `app/modbus/rtu_repair.py` (deleted), `app/modbus/readonly_link.py`, `app/modbus/probe.py`, `app/modbus/probe_report.py`, tests
   - Verify: `uv run pytest tests/unit/test_probe.py tests/unit/test_probe_report.py tests/unit/test_readonly_link.py`
2. - [x] Remove `restore_unit_id` from the client, config and example
   - Scenarios: modbus-connection R1 to R5
   - Files: `app/modbus/client.py`, `app/config.py`, `app/main.py`, `config.yaml.example`, tests
   - Verify: `uv run pytest tests/unit/test_client.py tests/unit/test_config.py tests/unit/test_main.py`
3. - [x] Remove old-gateway text and decisions
   - Files: `AGENTS.md`, `README.md`, `docs/`, `bin/serial-bridge.sh`, `openspec/changes/`
   - Verify: `git grep -n "USR-WIFI" -- . ':!openspec/changes/archive'` finds nothing
4. - [x] Whole-change check
   - Verify: `make check`

## Left to the maintainer

Comparing the probe values with the pump's display, and marking the profile verified.
