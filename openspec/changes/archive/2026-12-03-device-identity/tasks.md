# Tasks

- [x] 1.1 Remove the `diag_app_version` sensor (`app/ha/catalogue.py`, `app/ha/state.py` `Diagnostics`, `app/ha/bridge.py`). Add `retired_discovery_topics` and clear those topics in `_publish_discovery`. Set `MANUFACTURER = "LeRebel103"` and add `SUPPORT_URL` to `origin` in `app/ha/discovery.py`. Tests in `tests/unit/test_ha_discovery.py`, `test_ha_bridge.py`, `test_ha_catalogue.py` and `test_ha_state.py`. Covers P9.1, P9.4, P9.5. Verify: `make check`.
- [x] 1.2 Make the startup log say `version` (`app/main.py`). Pass the `VERSION` build argument in `docker-compose.yml`, and set it in `make up`. Verify: `make check`, `npx -y @fission-ai/openspec@latest validate device-identity --strict`.
