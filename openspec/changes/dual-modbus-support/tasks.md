# Tasks: dual-modbus-support

Each task leaves `make check` green. Scenarios refer to `specs/modbus-connection/spec.md`.

1. - [x] `ModbusConfig` and mode-aware config loading
   - Scenarios: 1.1 to 1.4, 4.1, 4.2
   - Files: `app/config.py`, `tests/unit/test_config.py`
   - Verify: `uv run pytest tests/unit/test_config.py`
2. - [x] Legacy `gateway` section and `restore_unit_id` default
   - Scenarios: 2.1 to 2.3, 3.1, 3.2
   - Files: `app/config.py`, `config.yaml.example`, `tests/unit/test_config.py`, `tests/unit/test_main.py`
   - Verify: `uv run pytest tests/unit/test_config.py tests/unit/test_main.py`
3. - [x] Runtime merge keeps connection settings
   - Scenarios: 5.1, 5.2
   - Files: `app/config.py`, `tests/unit/test_config.py`
   - Verify: `uv run pytest tests/unit/test_config.py -k merge`
4. - [x] Serial connector, RTU framing and restorer
   - Scenarios: 1.5, 3.3
   - Files: `app/modbus/readonly_link.py`, `app/modbus/client.py`, `pyproject.toml`, `uv.lock`, `tests/unit/test_readonly_link.py`, `tests/unit/test_client.py`
   - Verify: `uv run pytest tests/unit/test_readonly_link.py tests/unit/test_client.py`
5. - [x] Entry point: config errors, profile-based decoding, interval, final counters
   - Scenarios: 6.1 to 6.4
   - Files: `app/main.py`, `app/main_demo.py`, `pyproject.toml`, `tests/unit/test_main.py`
   - Verify: `uv run pytest tests/unit/test_main.py`
6. - [x] Docker serial override and decision record
   - Scenarios: 7.1
   - Files: `docker-compose.serial.yml`, `config.yaml.example`, `docs/design-decisions.md`
   - Verify: `docker compose -f docker-compose.yml -f docker-compose.serial.yml config`
7. - [x] Whole-change check
   - Verify: `make check`

## Left to the maintainer

Running the container against a real adapter and a live pump.
