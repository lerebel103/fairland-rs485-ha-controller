# connection-settings Specification

## Purpose

Lets the maintainer view and change the RS485 gateway host, port, the poll interval, the Modbus reply timeout and the number of read retries from the Home Assistant device page, as text inputs in the configuration section, so a changed gateway needs no file edit and the settings stay off ordinary dashboards. A reference such as "Scenario 2.1" means scenario 2.1 of requirement S2.

## Requirements

### Requirement: Settings entities (S1)

The app SHALL publish three configuration entities: gateway host, gateway port and poll interval.

#### Scenario: 1.1
- **WHEN** the entities are discovered
- **THEN** the host SHALL be a `text` entity, and the port and poll interval SHALL be `number` entities with `mode: box`; none SHALL be a slider.

#### Scenario: 1.2
- **WHEN** the entities are discovered
- **THEN** each SHALL declare `entity_category: config`.

#### Scenario: 1.3
- **WHEN** the entities are discovered
- **THEN** the port SHALL declare min 1, max 65535, step 1; the poll interval SHALL declare min 1, max 30, step 1 and unit `s`; the host SHALL declare a maximum length of 253 and a pattern that admits only hostname and IP address characters.

#### Scenario: 1.4
- **WHEN** the entities are discovered
- **THEN** they SHALL list the app availability topic only, so they remain editable while the pump is unreachable.

#### Scenario: 1.5
- **WHEN** the app starts
- **THEN** each entity's retained state topic SHALL be published with the current effective value.

### Requirement: Defaults and source of truth (S2)

The effective value of each setting SHALL come from the persisted settings, falling back to a default when absent.

#### Scenario: 2.1
- **WHEN** no poll interval is stored
- **THEN** the effective poll interval SHALL be 5 seconds.

#### Scenario: 2.2
- **WHEN** no gateway port is stored
- **THEN** the effective port SHALL be 4196.

#### Scenario: 2.3
- **WHEN** no gateway host is stored
- **THEN** the app SHALL start without opening a gateway connection, publish pump availability `offline`, and log one throttled warning naming the missing host.

#### Scenario: 2.4
- **WHEN** a stored poll interval is outside 1 to 30
- **THEN** the app SHALL log one warning and use the default.

### Requirement: Validating commands (S3)

A command SHALL change a setting only when its payload is valid; otherwise the current value SHALL be restored in Home Assistant.

#### Scenario: 3.1
- **WHEN** the host command is empty, contains whitespace, a scheme (`://`), a path, or a character outside letters, digits, `.`, `-`, `:` and `_`, or is longer than 253 characters
- **THEN** the app SHALL reject it.

#### Scenario: 3.2
- **WHEN** the port command is not an integer between 1 and 65535 (including `abc`, `4196.5`, `0`, `65536`, `-1`, `nan`, `inf`)
- **THEN** the app SHALL reject it.

#### Scenario: 3.3
- **WHEN** the poll interval command is not an integer between 1 and 30 (including `0`, `31`, `0.5`, `nan`, `inf`)
- **THEN** the app SHALL reject it.

#### Scenario: 3.4
- **WHEN** a command is rejected
- **THEN** the app SHALL leave the setting, the persisted file and the gateway connection unchanged, republish the current value retained on the state topic, and log one throttled warning that includes the rejected payload truncated to 64 characters with control characters escaped.

#### Scenario: 3.5
- **WHEN** a payload is not valid UTF-8
- **THEN** it SHALL be rejected as in Scenario 3.4.

### Requirement: Applying a change (S4)

A valid change SHALL be persisted and take effect without restarting the app.

#### Scenario: 4.1
- **WHEN** a valid command carries a value different from the current one
- **THEN** the app SHALL update the setting, schedule it for persistence, and publish it retained on the state topic.

#### Scenario: 4.2
- **WHEN** a valid command carries the current value
- **THEN** the app SHALL NOT persist or reconnect, and SHALL republish the state.

#### Scenario: 4.3
- **WHEN** the host or the port changes
- **THEN** the app SHALL close the gateway connection and reconnect to the new address; host and port changes arriving within 2 seconds of each other SHALL cause one reconnect.

#### Scenario: 4.4
- **WHEN** the poll interval changes
- **THEN** the poll loop SHALL use the new interval from its next cycle, and the sensors' `expire_after` SHALL follow (Scenario 2.5 of `mqtt-publishing`).

#### Scenario: 4.5
- **WHEN** the new gateway address cannot be reached
- **THEN** the setting SHALL stay as entered, the pump SHALL become unavailable by the normal rule, and the gateway link diagnostic SHALL be `OFF`.

#### Scenario: 4.6
- **WHEN** persisting fails, including a later failure to write the file to disk
- **THEN** the setting SHALL stay in effect for the running app, and the failure SHALL be logged through the throttle.
#### Scenario: 4.7
- **WHEN** the config refuses the value (for example a gateway host or port while the controller runs in serial mode)
- **THEN** the setting SHALL keep its previous value, SHALL NOT trigger a gateway reconnect, the previous value SHALL be echoed back, and one throttled warning SHALL be logged.

### Requirement: Stale commands (S5)

A command left on the broker SHALL NOT override the persisted settings.

#### Scenario: 5.1
- **WHEN** a message on a settings command topic arrives with the retain flag set
- **THEN** the app SHALL ignore it, republish the current value, and log one throttled warning.

#### Scenario: 5.2
- **WHEN** discovery is published
- **THEN** no settings entity SHALL set `retain: true` for commands.

### Requirement: Broker settings are not entities (S6)

The broker connection SHALL NOT be configurable from Home Assistant.

#### Scenario: 6.1
- **WHEN** discovery is published
- **THEN** no entity SHALL expose the broker host, port, username or password, and no log line SHALL contain the password.
