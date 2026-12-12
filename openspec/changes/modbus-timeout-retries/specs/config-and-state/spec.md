## MODIFIED Requirements

### Requirement: Debounced persistence (C5)
Changed settings SHALL be queued for persistence and written to `config.yaml` once no further change has arrived for the debounce delay, 5 seconds by default. The write SHALL change only the persistent fields: the control setpoints, the poll interval, the Modbus timeout and retries and, in TCP mode, the gateway host and port. Writes SHALL be serialised, and a shutdown flush SHALL wait for a write already running.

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

#### Scenario: 5.6
- **WHEN** the Modbus timeout or retries are persisted, in TCP or serial mode
- **THEN** the system SHALL write them to the same section as in Scenario 5.4, as `timeout` and `retries`, and SHALL leave the serial port and serial parameters as they were.

### Requirement: Updatable fields (C7)
`poll_interval_s`, `heating_target_c`, `cooling_target_c`, the Modbus `timeout` and `retries` and, in TCP mode, `gateway_host` and `gateway_port` SHALL be updatable at runtime. Updating the broker, the board profile, the unit id, the framing or any other field SHALL be refused as static.

#### Scenario: 7.1
- **WHEN** an update names the board profile
- **THEN** the system SHALL raise a `ConfigError` that says the field is static.

#### Scenario: 7.2
- **WHEN** the gateway host or port is updated in TCP mode with a valid value
- **THEN** the system SHALL apply it, call the callbacks and queue it for persistence, and SHALL keep the timeout, retries, framing and unit id.

#### Scenario: 7.3
- **WHEN** the gateway host or port is updated in serial mode
- **THEN** the system SHALL raise a `ConfigError` naming the field and SHALL change nothing.

#### Scenario: 7.4
- **WHEN** the timeout is updated with a number from 0.2 to 30, or the retries with an integer from 0 to 5, in either mode
- **THEN** the system SHALL apply it, call the callbacks and queue it for persistence, and SHALL keep every other field.

#### Scenario: 7.5
- **WHEN** an update carries a timeout or retries outside those ranges, or not a number or an integer
- **THEN** the system SHALL raise a `ConfigError` naming the field and SHALL change nothing.
