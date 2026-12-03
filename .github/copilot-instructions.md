# Review instructions for GitHub Copilot

This repository is a Docker service that bridges Fairland-built pool heat pumps (developed on a TiLAB AXCR21V) to Home Assistant: Modbus TCP to an RS485 gateway on one side, MQTT discovery on the other. It controls real hardware. The full rules are in `AGENTS.md` and `docs/ways-of-working.md`; specs are OpenSpec (`openspec/`).

Every PR has already passed an agent review loop; its summary is in the PR description. Look for what that loop missed, and do not repeat findings the description lists as declined unless the stated reason is wrong.

## Flag as high priority

- Any Modbus write (function 05 or 06) that does not go through `app/modbus/codec.py` `encode`, or that targets a register outside the selected profile's intended allowlist (`BoardProfile.intended_writable_keys`, in `app/modbus/boards/`), or any write while the profile is unverified. The allowlists are, for both `mwh298` and `mwh366`: power, operating mode, power mode and the three setpoints. `mwh366` is verified; `mwh298` is not. The one approved exception to the `encode` rule is the write-check program (`app/modbus/write_check*.py`), which writes only its pinned candidates and restores them.
- Any change to the allowlist or to the pinned allowlist tests in `tests/unit/test_boards.py` without an approved OpenSpec change (`openspec/changes/`) that calls for it.
- Reads that break the selected profile's read rules (`mwh298`: 48 bits or exactly 3 registers from the labelled first addresses; `mwh366`: 48 bits or up to 8 registers; listed in `docs/boards/<key>.md`; the `mwh298` probe's opt-in extended blocks are the one approved exception), or requests sent less than 60 ms apart or concurrently.
- A Home Assistant command that reaches state or the pump before its type, range and allowed values are validated.
- Retry loops without backoff, or a write replayed after a reconnect without re-reading state.
- Secrets or site-specific addresses committed anywhere except placeholders in `config.yaml.example`.

## Also check

- Each behaviour change traces to a scenario in the linked OpenSpec change and has a test that would fail without it.
- Error paths are handled and tested: gateway unreachable, timeout, short or malformed reply, Modbus exception, MQTT disconnect.
- Tests were not weakened, skipped or deleted, and the coverage floor in `pyproject.toml` was not lowered.
- Temperature and scaling conversions use the codec, not inline arithmetic.
- `docs/boards/*.md` tables are generated from the profiles; hand edits inside the `GENERATED` markers are wrong.

## Conventions

Python 3.14, asyncio, ruff with a 120-column line. Prefer small pure functions and frozen dataclasses. Do not suggest new dependencies or broad refactors outside the PR's scope.
