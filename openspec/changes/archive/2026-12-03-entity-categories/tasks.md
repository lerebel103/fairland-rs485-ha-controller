# Tasks

Scenario numbers refer to `specs/mqtt-publishing/spec.md`.

- [x] 1.1 Catalogue: `STANDARD_KEYS`, `CONTROLLED_KEYS`, diagnostic category, enablement override, and controlled keys skipped when `may_write`. Tests in `tests/unit/test_ha_catalogue.py` (both profiles, shipped `mwh366` and an unverified copy):
  - the exact standard set;
  - everything else is diagnostic;
  - the duplicates are absent on `mwh366` and present as read-only sensors on `mwh298` and the unverified copy;
  - `outlet_temp` is enabled;
  - every register is catalogued, excluded or controlled.

  Covers 8.2, 8.3, 8.6, 8.7. Verify: `uv run pytest tests/unit/test_ha_catalogue.py -q`, `make check`.
- [x] 1.2 Discovery clears the superseded sensors (`superseded_discovery_topics`, `HaBridge._publish_discovery`). Tests in `tests/unit/test_ha_discovery.py` and `tests/unit/test_ha_bridge.py`: on `mwh366` the six topics get an empty retained payload; on an unverified profile they are published normally and not cleared. Fix any test that relied on the removed sensors. Covers 8.7. Verify: `make check`.
- [x] 1.3 Update `docs/domain-conventions.md` and `README.md`. Run `make check` and `npx -y @fission-ai/openspec@latest validate entity-categories --strict`. Verify: both pass.
