# Tasks

Scenario numbers refer to `specs/board-profiles/spec.md`.

## 1. Profile

- [x] 1.1 In `app/modbus/boards/mwh366.py`, widen `_INTENDED_WRITABLE` to the six keys and set `verification=Verification.VERIFIED`. Update the pins in `tests/unit/test_boards.py`, `test_model.py`, `test_codec.py` and `test_client.py`: `mwh366` is verified with exactly the six keys; `mwh298` and an unverified copy of `mwh366` still refuse every write before any I/O; service points, `unit_id`, forced defrost and factory reset are refused on verified `mwh366`. Covers B3.1–B3.3, B4.4, B4.6. Verify: `uv run pytest tests/unit/test_boards.py tests/unit/test_model.py tests/unit/test_codec.py tests/unit/test_client.py -q`, `make check`.

## 2. Documentation

- [x] 2.1 Re-render the board tables (`make modbus-map`). Update the status line and the Verification table on `docs/boards/mwh366.md`, `AGENTS.md` rules 1 and 2, `docs/modbus-map.md` (board table, Write policy), `docs/design-decisions.md`, `README.md` and `docs/roadmap.md`. Verify: `make check`, `npx -y @fission-ai/openspec@latest validate verify-mwh366 --strict`.
