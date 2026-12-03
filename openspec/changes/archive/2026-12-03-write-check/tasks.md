# Tasks

Implement in order, test-first. Tick a task when its verify commands pass; every task ends with `make check` green. Scenario numbers refer to `specs/write-check/spec.md`.

Read only `design.md`, the delta spec, this file and the files listed in the design's "Files" section. Do not run the program against hardware.

## 1. Codec split

- [x] 1.1 Extract `codec.to_raw(register, value)` from `codec.encode`, which keeps its `may_write` check and calls it. Tests in `tests/unit/test_codec.py`: `to_raw` gives the same results as `encode` on a verified copy for every allowlisted key, and `encode` still raises `PermissionError` on both shipped profiles. Covers W1.4. Verify: `uv run pytest tests/unit/test_codec.py tests/unit/test_boards.py -q`, `make check`.

## 2. Sender

- [x] 2.1 Create `app/modbus/write_check_link.py` (`WriteCheckLink`, `WriteOutcome`, `WriteClient` protocol) and `tests/unit/fakes_write_check.py` (`FakePump`). Tests in `tests/unit/test_write_check_link.py`: only allowed blocks are read and only allowed targets written, with a raise otherwise and nothing sent; coil writes use 05 and holding writes 06; 60 ms spacing and 1 s quiet after a failure (fake clock); refusal, no reply, gateway exception and connection loss classified; no retry; an AST check that the module calls only the four read methods, `write_coil` and `write_register`. Covers W2.1–W2.4. Verify: `uv run pytest tests/unit/test_write_check_link.py -q`, `make check`.

## 3. Run logic

- [x] 3.1 Create `CANDIDATES` and `values_to_test` in `app/modbus/write_check.py`. Tests: the constant is pinned; forbidden keys are absent; test values per W3.2 for both profiles; every value passes `to_raw`; argument checks for unknown and non-writable keys. Covers W1.1–W1.3, W3.2. Verify: `uv run pytest tests/unit/test_write_check.py -q`, `make check`.
- [x] 3.2 Add `run_write_check` with the sequence, both read-backs, side-effect detection and results. Tests with `FakePump`: all confirmed; overwrite after settle gives mismatch; refusal gives refused and continues; failed first read skips the candidate with nothing written; neighbour change recorded as side effect; RTU read after a timeout cannot confirm. Covers W3.1, W3.3–W3.5, W5.2. Verify: `uv run pytest tests/unit/test_write_check.py -q`, `make check`.
- [x] 3.3 Add the restore stack: restore after each candidate; abort after two failures; interrupt mid-candidate; connection loss with one reconnect; unconfirmed restore gives a manual action and no retry loop. Hypothesis property: for any scripted sequence of pump faults, after the run the fake pump's image equals the original for every register whose restore is reported confirmed, and every other changed register is in the manual action list. Covers W4.1–W4.4, W5.1. Verify: `uv run pytest tests/unit/test_write_check.py -q`, `make check`.

## 4. Command line, report and transcript

- [x] 4.1 Add `main` with arguments, the typed `write` confirmation (no bypass), the write count and duration estimate, interrupt handling and exit statuses. Tests with injected stdin and a fake opener: declined, end of input and non-interactive stdin exit 2 with nothing opened; exit statuses 0, 1, 2, 3 and 130, including 3 taking precedence. Covers W6.1–W6.4, W8.1–W8.5. Verify: `uv run pytest tests/unit/test_write_check.py -q`, `make check`.
- [x] 4.2 Create `app/modbus/write_check_report.py` with the report and transcript. Tests in `tests/unit/test_write_check_report.py`: per-candidate lines and summaries; manual actions listed first when present; the transcript holds every request and no host; `--output` refuses an existing file without `--overwrite`. Covers W7.1, W7.2. Verify: `uv run pytest tests/unit/test_write_check_report.py -q`, `make check`.

## 5. Guard rails and docs

- [x] 5.1 Extend `tests/unit/test_ha_no_write.py` to forbid `to_raw` and `app.modbus.write_check*` in `app/ha/`, and add a test that nothing in `app/` outside `write_check*.py` imports `write_check_link`. Verify: `uv run pytest tests/unit/test_ha_no_write.py -q`, `make check`.
- [x] 5.2 Amend `AGENTS.md` rule 2 and `.claude/skills/live-probe/SKILL.md` step 4 to name the write-check exception and its conditions (candidate set, typed confirmation, restore). Update `docs/modbus-map.md` (Write policy), `docs/design-decisions.md`, `docs/roadmap.md` (add `write-check` before `mqtt-controls`), and `README.md` (how to run it and read the result). Verify: `make check`.
- [x] 5.3 Run `make check` and `npx -y @fission-ai/openspec@latest validate write-check --strict`, then `code-reviewer` and `safety-reviewer` once each. Verify: both commands succeed.
