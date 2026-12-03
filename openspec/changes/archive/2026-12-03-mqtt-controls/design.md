## Context

Change 006 publishes read-only state through `app/ha/`. The poll loop already queues commands (`PollLoop.enqueue_command(key, value)`) and applies them after each poll through `ModbusClient.write`, which refuses unless `profile.may_write(key)` (verified profile, key on the intended allowlist) and reads the value back. This change adds the Home Assistant side of that path and nothing below it. It does not alter the client, the codec or any allowlist.

## Goals / Non-Goals

**Goals:** Home Assistant controls for exactly the keys the verified profile may write; state shown from read-back; no control exists while the profile is unverified.

**Non-Goals:** verifying a profile; widening an allowlist; optimistic state; retries; a custom integration.

## Decisions

- **Gate twice.** Discovery omits a control unless `profile.may_write(key)`; the command handler checks it again per message. The client's own check remains the last line. Alternative: rely on the client only; rejected because an unverified profile would still show dead controls.
- **A port, not an import.** `app/ha/ports.py` gains `CommandPort.enqueue_all(commands)`, atomic: a plan is queued whole or not at all. `app/main.py` implements it over `PollLoop.enqueue_commands`, mapping `QueueFullError` to the port's `CommandRejectedError`. `app/ha/` keeps importing no codec, client or `write_*` (spec P10).
- **Values are decoded, not raw.** The handler passes `True`/`False`, the raw integer of a named option (from `profile.value_names`), or a float in degrees C. The client's `codec.encode` does scaling and range checking; the handler pre-validates against the register's min, max and step so rejected input never reaches the queue.
- **Read-back is the state.** No state message follows a command. The next poll publishes the value; a failed or mismatched write therefore leaves Home Assistant showing the pump's real value.
- **Controls are not retained and not availability-independent.** They list both availability topics (pump entities), carry no `retain` on commands, and ignore retained command messages (as S5 does for settings).
- **Climate maps onto the same keys and is built by capability.** `build_controls` adds `climate` only when `power`, `operating_mode`, `power_mode` and every setpoint in `setpoint_by_operating_mode` pass `may_write`. `off` is `power` false. `auto`/`heat`/`cool` queue `power` true first (only if it is off) and then `operating_mode`, because the pump only takes writes while it runs. A target temperature writes the setpoint for the current operating mode. Current temperature is `inlet_temp`. Presets are the four `power_mode` slugs. Temperature step 1 °C (raw step 2), min and max from the active setpoint register.
- **Failed writes are logged, not shown.** `feed_bridge` in `app/main.py` compares `last_write` between old and new state; a new `mismatch` or `failed` logs one throttled warning (`Keys.CONTROL_WRITE_FAILED`) with the key and result. The state still comes from the next poll.
- **Poll-loop command type widens to `int | float | bool`.** `Command.value` and `enqueue_command` only; no behavioural change.

## Files

The implementer reads only these.

| Path | Action |
|---|---|
| `app/ha/ports.py` | modify: add `CommandPort`, `CommandRejectedError` |
| `app/ha/topics.py` | modify: `control_command(node, key)` -> `fairland/<node>/control/<key>/set`, `control_state(node, key)` |
| `app/ha/controls.py` | create: `ControlSpec`, `build_controls(profile)`, `ControlHandler.handle(topic, payload, retain) -> list[Message]` |
| `app/ha/discovery.py` | modify: discovery for `switch`, `select`, `number`, `climate` from `build_controls` |
| `app/ha/state.py` | modify: state messages for control entities from the snapshot (reuse enum slugs) |
| `app/ha/bridge.py` | modify: subscribe control topics, route to `ControlHandler`, clear discovery of controls when none are allowed |
| `app/ha/keys.py` | modify: throttle keys `CONTROL_INVALID`, `CONTROL_STALE`, `CONTROL_QUEUE_FULL`, `CONTROL_WRITE_FAILED` |
| `app/control/poll_loop.py` | modify: `Command.value` and `enqueue_command` type |
| `app/main.py` | modify: `CommandPort` adapter; pass to `HaBridge` |
| `tests/unit/fakes.py` | modify: `FakeCommands` |
| `tests/unit/test_ha_controls.py`, `test_ha_no_write.py`, `test_ha_discovery.py`, `test_ha_bridge.py`, `test_poll_loop.py`, `test_main.py` | create or modify |
| `docs/domain-conventions.md`, `docs/architecture.md`, `docs/design-decisions.md`, `docs/roadmap.md`, `README.md` | modify |

Read-only references: `app/modbus/model.py` (`BoardProfile.may_write`, `Register`), `app/ha/settings.py` (command handling pattern to copy), `app/ha/catalogue.py` (slugs).

## Interfaces

```python
class CommandRejectedError(Exception): ...   # queue full or refused

class CommandPort(Protocol):
    def enqueue_all(self, commands: Sequence[tuple[str, bool | int | float]]) -> None: ...  # raises CommandRejectedError

@dataclass(frozen=True, slots=True)
class ControlSpec:
    key: str                       # register key, or "climate"
    component: Literal["switch", "select", "number", "climate"]
    name: str
    options: tuple[str, ...] | None            # slugs, select only
    minimum: float | None; maximum: float | None; step: float | None; unit: str | None

def build_controls(profile: BoardProfile) -> tuple[ControlSpec, ...]: ...  # () when unverified
```

`ControlHandler.handle` returns the messages to publish (current-state echo on rejection). Errors: invalid payload, retained, unknown topic, queue full each log once through the throttle; none raises.

## Risks

- **First path to the pump.** Mitigated by double gating, no optimistic state, and the client's allowlist. `safety-reviewer` is mandatory.
- **Climate mode order.** `power` then `operating_mode` is two writes with 60 ms spacing; a failure between them leaves the pump on in its old mode. Acceptable; state shows the truth.
- **Home Assistant restarts replay no commands** because commands are not retained (K4).
