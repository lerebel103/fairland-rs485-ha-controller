# Spec Delta
## MODIFIED Requirements
### Requirement: Control settings (C3)
The config SHALL hold a poll interval that is an integer number of seconds from 1 to 30 with a default of 5, and heating and cooling targets that lie within the selected board's range and default to the board's values.
#### Scenario: 3.1
- **WHEN** the poll interval is not an integer from 1 to 30 (zero, negative, above 30, fractional, a boolean or not a number)
- **THEN** the system SHALL raise a `ConfigError` naming `poll_interval_s`.
#### Scenario: 3.2
- **WHEN** a temperature target is outside the board's allowed range
- **THEN** the system SHALL raise a `ConfigError` naming the field.
#### Scenario: 3.3
- **WHEN** the config does not set `poll_interval_s`
- **THEN** the system SHALL use 5 seconds.
### Requirement: Debounced persistence (C5)
Changed settings SHALL be queued for persistence and written to `config.yaml` once no further change has arrived for the debounce delay, 5 seconds by default. The write SHALL change only the persistent fields: the control setpoints, the poll interval and, in TCP mode, the gateway host and port. Writes SHALL be serialised, and a shutdown flush SHALL wait for a write already running.
#### Scenario: 5.1
- **WHEN** a save is queued three times within the delay
- **THEN** the system SHALL write the file once, after the delay following the last call.
#### Scenario: 5.2
- **WHEN** the write fails because of permissions, a full disk or a locked file
- **THEN** the system SHALL log a warning through the log throttle, SHALL NOT raise, and SHALL keep the in-memory state.
#### Scenario: 5.3
- **WHEN** the file is written
- **THEN** it SHALL remain valid YAML with its other keys and structure preserved.
#### Scenario: 5.4
- **WHEN** the gateway address is persisted
- **THEN** the system SHALL write it to the `modbus` section, or to the `gateway` section of a file that has no `modbus` section.
#### Scenario: 5.5
- **WHEN** the controller shuts down while a save is queued or running
- **THEN** it SHALL write the queued save and SHALL NOT exit before a running write has finished.
### Requirement: Updatable fields (C7)
`poll_interval_s`, `heating_target_c`, `cooling_target_c` and, in TCP mode, `gateway_host` and `gateway_port` SHALL be updatable at runtime. Updating the broker, the board profile, the unit id, the framing, the timeout or any other field SHALL be refused as static.
#### Scenario: 7.1
- **WHEN** an update names the board profile
- **THEN** the system SHALL raise a `ConfigError` that says the field is static.
#### Scenario: 7.2
- **WHEN** the gateway host or port is updated in TCP mode with a valid value
- **THEN** the system SHALL apply it, call the callbacks and queue it for persistence, and SHALL keep the timeout, framing and unit id.
#### Scenario: 7.3
- **WHEN** the gateway host or port is updated in serial mode
- **THEN** the system SHALL raise a `ConfigError` naming the field and SHALL change nothing.
## ADDED Requirements
### Requirement: Device id (C8)
The config MAY set `device_id`, the name that identifies this heat pump in MQTT topics and Home Assistant ids. It SHALL be 1 to 32 characters of `a-z`, `0-9` and `_`, and SHALL default to `pool_heat_pump`.
#### Scenario: 8.1
- **WHEN** the config does not set `device_id`
- **THEN** the system SHALL use `pool_heat_pump`.
#### Scenario: 8.2
- **WHEN** `device_id` is empty, longer than 32 characters, not text, or contains a character outside `a-z`, `0-9` and `_`
- **THEN** the system SHALL raise a `ConfigError` naming `device_id`.
