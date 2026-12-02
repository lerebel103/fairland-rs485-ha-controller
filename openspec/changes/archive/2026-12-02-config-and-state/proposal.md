# Proposal: config-and-state

## Why

The controller needs a place to hold settings and runtime state that persists across restarts: broker and gateway credentials, poll interval, control setpoints, etc. Settings changed from Home Assistant (temperature setpoints, power mode) must be saved to `config.yaml` so they survive a pod restart. The app needs an immutable snapshot of state to publish and to compare against for change detection (did the pump apply the write I sent?). Home Assistant will update config dynamically at runtime via MQTT without requiring a container restart.

**This change does not reach the pump** (read-only state management, no Modbus requests).

## What Changes

- New `app/state.py`: an `AppState` dataclass holding the mutable runtime state: settings from `config.yaml`, current poll snapshot, last write attempt and result, connection state.
- New `app/config.py`: config loading and validation from `config.yaml` and defaults; a `Persistence` helper that debounces writes to `config.yaml` when settings change; a `ConfigUpdater` class that handles runtime config updates from MQTT with validation and callback registration.
- Extend `config.yaml` and `config.yaml.example` to cover all settings needed by later changes (broker, gateway, poll interval, control setpoints, default values).
- Tests for config loading errors (missing, malformed YAML, missing required fields), validation of addresses and ports, debounce timing, and runtime config updates with validation.

## Capabilities

### New Capabilities
- Config loading, validation and defaults.
- Runtime config updates (reload from MQTT without container restart).
- Callback mechanism for modules to react to config changes.
- Runtime state snapshots.
- Debounced persistence of settings.

## Impact

- Code: new `app/state.py`, `app/config.py`; `config.yaml` and `config.yaml.example` updated; tests in `tests/unit/test_config.py` and `tests/unit/test_state.py`.
- Docs: `docs/architecture.md` (state module), `docs/roadmap.md`.
- No new dependencies.

## Out of scope

- Poll loop, MQTT, command validation or any Modbus work.
- Home Assistant integration of settings; that is change 007.
- MQTT command handling (parsing config update messages from Home Assistant): that is change 006–008.
