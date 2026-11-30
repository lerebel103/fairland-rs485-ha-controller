# Tasks

Implement in order, test-first. Tick a task when its verify commands pass; every task ends with `make check` green.

Read only `design.md`, this file, `config.yaml.example`, and the files listed in the design's "Files" section.

## 1. Config loading and validation

- [x] 1.1 `config.py`: `Config` dataclass with required fields (broker host and port, gateway host and port, unit id, framing, board profile key, poll interval) and optional fields (broker username/password) with defaults. Validation: port ranges (1–65535), board profile key is a known profile, framing is valid, poll interval > 0. Raise `ConfigError` with the field name and reason on any error. Tests in `tests/unit/test_config.py`: missing required field, malformed YAML, invalid port, invalid profile, invalid framing, invalid poll interval, all defaults present when omitted. Covers decision 2. Verify: `uv run pytest tests/unit/test_config.py -q`, `make check`.

- [x] 1.2 `config.yaml` and `config.yaml.example`: update to include broker (host, port, username, password), gateway (host, port, unit_id, framing), board profile key, poll_interval_s, and control setpoints (heating_target_c, cooling_target_c with defaults from the board). Keep existing fields. Verify: `uv run python -m yaml config.yaml` parses without error, `make check`.

## 2. State snapshots

- [x] 2.1 `state.py`: `AppState` frozen dataclass holding `poll_snapshot` (last `PollSnapshot` or `None`), `settings` (a frozen copy of mutable settings like setpoints and poll interval), `connection_state` (`ConnectionState` enum), `last_write` (`LastWrite` or `None`), and `updated_at` timestamp. `PollSnapshot` holds `values: Mapping[str, int | bool]` raw by register key (omit keys whose block failed), `blocks: tuple[BlockResult, ...]`, `taken_at: datetime`, `complete: bool`. `LastWrite` holds `key: str`, `attempted_value`, `result: Literal["confirmed" | "mismatch" | "failed" | "none"]`, and `timestamp`. ConnectionState is `disconnected`, `connecting`, `connected`, or `failed`. All are frozen. Tests in `tests/unit/test_state.py`: state is immutable after creation (attempt to modify raises), a new state with changed settings creates a fresh frozen copy, timestamps are set. Covers decision 1, 4, 5. Verify: `uv run pytest tests/unit/test_state.py -q`, `make check`.

## 3. Persistence helper and runtime config updates

- [x] 3.1 `Persistence` helper in `config.py`: debounces writes to `config.yaml` when settings change. Constructor takes `config_path` and `debounce_delay_s` (5 s default). `queue_save(config: Config)` starts or restarts the debounce timer; after the delay with no new calls, it writes the YAML file. Tests in `tests/unit/test_config.py`: multiple `queue_save` calls within the window result in one write (use injected time), write happens after the quiet period, write fails and logs without raising, YAML output is valid. Covers decision 3. Verify: `uv run pytest tests/unit/test_config.py -q`, `make check`.

- [x] 3.2 `ConfigUpdater` class in `config.py`: holds a list of registered callback functions and manages config updates at runtime.
  - `register_callback(callback: Callable[[Config, Config], None])` adds a callback
  - `update_config(new_config: Config) -> bool` validates the update, applies it atomically, invokes all callbacks with (old_config, new_config), and returns True on success or False if validation fails
  - Thread-safe: use a lock around the entire update and callback invocation
  - Callback signature: `callback(old_config: Config, new_config: Config) -> None`
  - Tests: register multiple callbacks, invoke all on update, callbacks receive correct old/new values, failed update does not invoke callbacks, concurrent updates are serialized. Covers decisions 7, 8, 9. Verify: `uv run pytest tests/unit/test_config.py -q`, `make check`.

- [x] 3.3 Config merge/update logic: add function `merge_config_update(old: Config, update_dict: dict) -> Config` that takes partial config (a dict with only changed fields) and returns a new Config with those fields updated and all other fields from old config. Validation is applied to the entire result using the same rules as `load_config()`. Tests: update single field, update multiple fields, invalid field value is rejected, unspecified fields retain old values. Covers decision 7. Verify: `uv run pytest tests/unit/test_config.py -q`, `make check`.

- [x] 3.4 Config equality and deep copy: ensure Config is fully frozen and supports deep comparison. Add tests: two Config objects with same values are equal, config copies are independent, frozen constraint is enforced. Covers decisions 1, 7. Verify: `uv run pytest tests/unit/test_state.py tests/unit/test_config.py -q`, `make check`.

## 4. Config factory and integration

- [x] 4.1 `load_config(path: str) -> Config` function that reads and validates the file. Tests: file not found raises `FileNotFoundError`, missing required field raises `ConfigError`, valid file parses. Covers decision 2. Verify: `uv run pytest tests/unit/test_config.py -q`, `make check`.

- [x] 4.2 Integration test: load `config.yaml.example`, validate it, construct a `Config` object, construct an `AppState` with that config, verify the state is immutable and all fields are present and defaults applied. Covers decisions 1, 2. Verify: `uv run pytest tests/unit/test_config.py tests/unit/test_state.py -q`, `make check`.

- [x] 4.3 Config update integration test: construct a `ConfigUpdater` with an initial `Config`, register a callback to track config changes, call `update_config()` with a valid update (using `merge_config_update()`), verify callback was invoked with old and new config, verify subsequent queries return new config, attempt an invalid update and verify it fails and callback is not invoked. Covers decisions 7, 8, 9. Verify: `uv run pytest tests/unit/test_config.py -q`, `make check`.

## 5. Documentation

- [x] 5.1 Update `docs/architecture.md` to place `app/state.py` and `app/config.py` in the target architecture diagram and describe their roles. Update `docs/roadmap.md` to mark change 004 `config-and-state` as implemented. Verify: `make check`.

- [x] 5.2 Create `docs/config-updates.md` documenting:
  - Runtime config update flow: modules register callbacks, MQTT handler (future change 006–008) sends updates via `ConfigUpdater.update_config()`
  - JSON schema for config update messages (which fields are updatable, expected types and ranges)
  - Example update message: `{ "poll_interval_s": 15, "heating_target_c": 28 }`
  - Which fields are updatable: poll interval, control setpoints (all fields that are user-configurable; service parameters like board profile and gateway are not)
  - Atomicity guarantee: if validation fails, no fields are changed
  - Error handling: invalid updates are logged and do not affect state
  - Callback latency expectations: callbacks should complete synchronously within 100 ms
  - Thread safety: updates are serialized; concurrent requests are queued
  - Link from `docs/architecture.md`. Verify: `make check`.

## 6. Final check

- [x] 6.1 `make check` green with the coverage floor unchanged; all config update tests passing. No application code for MQTT command handling (that is 006–008). Then `code-reviewer` once before any PR.
