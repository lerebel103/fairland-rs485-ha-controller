# connection-settings Specification

## Purpose

Lets the maintainer view and change the RS485 gateway host, port, the poll interval, the Modbus reply timeout and the number of read retries from the Home Assistant device page, as text inputs in the configuration section, so a changed gateway needs no file edit and the settings stay off ordinary dashboards. A reference such as "Scenario 2.1" means scenario 2.1 of requirement S2.

## Requirements

### Requirement: Settings entities (S1)
The app SHALL publish five configuration entities: gateway host, gateway port, poll interval, Modbus timeout and Modbus retries.

#### Scenario: 1.1
- **WHEN** the entities are discovered
- **THEN** the host SHALL be a `text` entity, and the port, poll interval, timeout and retries SHALL be `number` entities with `mode: box`; none SHALL be a slider.

#### Scenario: 1.2
- **WHEN** the entities are discovered
- **THEN** each SHALL declare `entity_category: config`.

#### Scenario: 1.3
- **WHEN** the entities are discovered
- **THEN** the port SHALL declare min 1, max 65535, step 1; the poll interval SHALL declare min 1, max 30, step 1 and unit `s`; the timeout SHALL declare min 0.2, max 30, step 0.1 and unit `s`; the retries SHALL declare min 0, max 5, step 1; the host SHALL declare a maximum length of 253 and a pattern that admits only hostname and IP address characters.

#### Scenario: 1.4
- **WHEN** the entities are discovered
- **THEN** they SHALL list the app availability topic only, so they remain editable while the pump is unreachable.

#### Scenario: 1.5
- **WHEN** the app starts
- **THEN** each entity's retained state topic SHALL be published with the current effective value.

#### Scenario: 1.6
- **WHEN** the timeout and retries entities are discovered
- **THEN** they SHALL be named `Modbus timeout` and `Modbus retries`, and SHALL be present in both TCP and serial mode.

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

### Requirement: Timeout and retries defaults (S7)
The effective timeout and retries SHALL come from the persisted settings, falling back to a default when absent.

#### Scenario: 7.1
- **WHEN** no timeout is stored
- **THEN** the effective timeout SHALL be 0.5 seconds.

#### Scenario: 7.2
- **WHEN** no retries are stored
- **THEN** the effective retries SHALL be 2.

#### Scenario: 7.3
- **WHEN** a stored timeout is outside 0.2 to 30, or stored retries are outside 0 to 5
- **THEN** the app SHALL log one warning through the log throttle and use the default.

### Requirement: Validating timeout and retries commands (S8)
A timeout or retries command SHALL change the setting only when its payload is valid; otherwise the current value SHALL be restored in Home Assistant.

#### Scenario: 8.1
- **WHEN** the timeout command is a decimal number from 0.2 to 30 written with ASCII digits and at most one digit after the point (for example `0.2`, `0.5`, `1`, `2.5`, `30`, `30.0`)
- **THEN** the app SHALL accept it.

#### Scenario: 8.2
- **WHEN** the timeout command is empty, has a sign, an exponent, whitespace or more than one digit after the point, is below 0.2 or above 30, or is not a number (including `0.1`, `31`, `0.25`, `-1`, `1e1`, ` 1`, `abc`, `nan`, `inf`)
- **THEN** the app SHALL reject it.

#### Scenario: 8.3
- **WHEN** the retries command is an integer from 0 to 5 written with ASCII digits
- **THEN** the app SHALL accept it.

#### Scenario: 8.4
- **WHEN** the retries command is not such an integer (including `6`, `-1`, `1.5`, `abc`, `nan`, ``)
- **THEN** the app SHALL reject it.

#### Scenario: 8.5
- **WHEN** a timeout or retries command is rejected, or its payload is not valid UTF-8
- **THEN** the app SHALL leave the setting, the persisted file and the gateway connection unchanged, republish the current value retained on the state topic, and log one throttled warning that includes the rejected payload truncated to 64 characters with control characters escaped.

### Requirement: Applying a timeout or retries change (S9)
A valid timeout or retries change SHALL be persisted and take effect without restarting the app.

#### Scenario: 9.1
- **WHEN** a valid command carries a value different from the current one
- **THEN** the app SHALL update the setting, schedule it for persistence, and publish it retained on the state topic.

#### Scenario: 9.2
- **WHEN** a valid command carries the current value
- **THEN** the app SHALL NOT persist and SHALL NOT touch the gateway connection, and SHALL republish the state.

#### Scenario: 9.3
- **WHEN** the timeout changes
- **THEN** the gateway link SHALL be closed once the request in flight has finished and the next read SHALL use the new timeout, and no reconnect debounce SHALL apply.

#### Scenario: 9.4
- **WHEN** the retries change
- **THEN** the next read SHALL use the new number, and the gateway link SHALL stay open.

#### Scenario: 9.5
- **WHEN** persisting fails, including a later failure to write the file to disk
- **THEN** the setting SHALL stay in effect for the running app, and the failure SHALL be logged through the throttle.

#### Scenario: 9.6
- **WHEN** the config refuses the value
- **THEN** the setting SHALL keep its previous value, the gateway link SHALL stay as it was, the previous value SHALL be echoed back, and one throttled warning SHALL be logged.

#### Scenario: 9.7
- **WHEN** a message on a timeout or retries command topic arrives with the retain flag set
- **THEN** the app SHALL ignore it, republish the current value, and log one throttled warning, as in Scenario 5.1.

#### Scenario: 9.8
- **WHEN** the MQTT session is cancelled or fails while a timeout change is waiting for the request in flight
- **THEN** the new timeout SHALL still reach the gateway link once that request has finished, so the stored value and the running client never differ; and on shutdown a change still waiting SHALL be abandoned.
