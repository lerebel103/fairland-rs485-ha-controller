# mqtt-controls Specification

## Purpose

Let Home Assistant control the pump through MQTT entities (power switch, mode selects, setpoint numbers and a climate entity) built only for the registers the selected, verified board profile may write. Commands are validated, handed to the poll loop's queue, and shown from the pump's read-back, never from the command.

## Requirements

### Requirement: Controls exist only for a writable profile (K1)
The app SHALL publish control entities only for keys where `profile.may_write(key)` is true, and SHALL remove none of the read-only entities.

#### Scenario: 1.1
- **WHEN** the selected profile is unverified
- **THEN** no control entity SHALL be discovered, no command topic SHALL be subscribed, and the empty discovery topics of previously published controls SHALL be cleared.

#### Scenario: 1.2
- **WHEN** the shipped (verified) `mwh366` profile, or a verified copy of `mwh298`, is used
- **THEN** a `switch` for `power`, `select` entities for `operating_mode` and `power_mode`, a `number` for each of the three setpoints and one `climate` entity SHALL be discovered.

#### Scenario: 1.3
- **WHEN** a verified profile allows only some of the keys
- **THEN** the app SHALL discover a control for each allowed key, and the `climate` entity only when `power`, `operating_mode`, `power_mode` and every setpoint named by `setpoint_by_operating_mode` are all allowed.

#### Scenario: 1.4
- **WHEN** a command arrives on a topic for a key that is not controllable
- **THEN** it SHALL be ignored and nothing SHALL be queued.

### Requirement: Command validation (K2)
A command SHALL be queued only when its payload is valid for its entity.

#### Scenario: 2.1
- **WHEN** a switch payload is `ON` or `OFF`
- **THEN** `True` or `False` SHALL be queued for `power`; any other payload (including `on`, empty, `1`) SHALL be rejected.

#### Scenario: 2.2
- **WHEN** a select payload is one of the entity's option labels (change friendly-labels)
- **THEN** the matching raw value SHALL be queued; any other payload SHALL be rejected.

#### Scenario: 2.3
- **WHEN** a number payload is not a finite decimal, or is outside the register's min and max, or is off its step
- **THEN** it SHALL be rejected; `nan`, `inf`, `-1`, exponent forms and non-UTF-8 bytes SHALL never raise.

#### Scenario: 2.4
- **WHEN** a command is rejected
- **THEN** nothing SHALL be queued, the entity's current state SHALL be republished, and one throttled warning SHALL be logged with the payload truncated and escaped.

### Requirement: Queueing and state (K3)
An accepted command SHALL be handed to the poll loop's queue, and the entity state SHALL change only when a later poll reads the new value.

#### Scenario: 3.1
- **WHEN** a command is accepted
- **THEN** exactly one `(key, value)` SHALL be enqueued and no state message SHALL be published for it.

#### Scenario: 3.2
- **WHEN** the queue is full
- **THEN** the command SHALL be dropped, the current state republished and one throttled warning logged.

#### Scenario: 3.3
- **WHEN** the write is later `mismatch` or `failed`
- **THEN** the published state SHALL stay at the value read from the pump.

#### Scenario: 3.4
- **WHEN** the pump is offline (3 failed passes)
- **THEN** control entities SHALL be unavailable and commands arriving anyway SHALL be rejected under 2.4.

### Requirement: Stale commands (K4)
A command left on the broker SHALL NOT move the pump.

#### Scenario: 4.1
- **WHEN** a message on a control command topic arrives with the retain flag set
- **THEN** it SHALL be ignored, the current state republished and one throttled warning logged.

#### Scenario: 4.2
- **WHEN** discovery is published
- **THEN** no control entity SHALL set `retain: true` for commands.

#### Scenario: 4.3
- **WHEN** the same command repeats within the polling pass
- **THEN** each SHALL be queued once per message; the app SHALL NOT deduplicate or retry.

### Requirement: Climate entity (K5)
When the profile allows it (K1.3), a single `climate` entity SHALL map to the profile's registers: hvac mode from `power` and `operating_mode`, target temperature from the active setpoint, current temperature from `inlet_temp`, and preset modes from `power_mode` (all four: smart, silence, super silence, turbo).

#### Scenario: 5.1
- **WHEN** `power` is off
- **THEN** the hvac mode SHALL be `off`; when on, the mode SHALL be `auto`, `heat` or `cool` from `operating_mode`.

#### Scenario: 5.2
- **WHEN** a temperature command arrives
- **THEN** it SHALL write the setpoint named by `setpoint_by_operating_mode` for the current operating mode, or be rejected under 2.4 if the mode is unknown.

#### Scenario: 5.3
- **WHEN** an hvac mode command arrives
- **THEN** `off` SHALL queue `power` false; any other mode SHALL queue `power` true and then `operating_mode`, in that order, because the pump only takes writes while it runs (write check, 2026-12-03). If the pump is already on, only `operating_mode` SHALL be queued.

#### Scenario: 5.4
- **WHEN** a preset command arrives
- **THEN** the matching `power_mode` raw value SHALL be queued, under the same validation as the `power_mode` select.

### Requirement: Failed writes (K7)
A write that the pump does not take SHALL be visible without changing the published state.

#### Scenario: 7.1
- **WHEN** a queued write ends `mismatch` or `failed` (for example turbo read back as smart)
- **THEN** the published state SHALL stay at the value read from the pump, and one throttled warning SHALL be logged naming the key and the result, never the raw payload.

#### Scenario: 7.2
- **WHEN** a queued write ends `confirmed`
- **THEN** nothing SHALL be logged above info level.

### Requirement: Bounded logging (K6)
Every recurring control log path SHALL go through the log throttle with constant keys.

#### Scenario: 6.1
- **WHEN** 1000 invalid control commands arrive
- **THEN** at most 2 log lines SHALL result.

### Requirement: Read-back published straight away (K8)
The value the pump reports after a write SHALL reach Home Assistant without waiting for the next poll.

#### Scenario: 8.1
- **WHEN** a write ends `confirmed` or `mismatch`
- **THEN** the read-back value SHALL be decoded and published on that register's state topics (sensor, control and, where it applies, climate) within the same pass of the bridge, and the control handler SHALL use it for the next command.

#### Scenario: 8.2
- **WHEN** a write ends `failed`, or raises
- **THEN** nothing SHALL be published for it, and the state SHALL stay at the last value read.

#### Scenario: 8.3
- **WHEN** a read-back is published
- **THEN** pump availability, the consecutive-failure count, the last-poll timestamp, the poll duration and the read counters SHALL NOT change because of it.

#### Scenario: 8.4
- **WHEN** a read-back arrives before the bridge has published any poll
- **THEN** it SHALL be ignored.

#### Scenario: 8.5
- **WHEN** a write to turbo is acknowledged and reads back smart
- **THEN** Home Assistant SHALL show smart at once.
