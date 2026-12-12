# config-and-state Specification

## Purpose
Load and validate the controller's settings from `config.yaml`, hold the runtime state as immutable snapshots, persist changed settings with a debounce, and apply validated runtime updates to the modules that subscribe to them.

## Requirements

### Requirement: Config file and loading (C1)
The controller SHALL read its settings from a YAML file at the path in the `CONFIG_PATH` environment variable, or `/app/config.yaml` when it is not set, and SHALL refuse to start on a missing or invalid file.

#### Scenario: 1.1
- **WHEN** a valid config file with every required field is loaded
- **THEN** the system SHALL return a validated, immutable `Config` with every value set.

#### Scenario: 1.2
- **WHEN** the config file does not exist
- **THEN** the system SHALL raise `FileNotFoundError` before any service starts.

#### Scenario: 1.3
- **WHEN** the file is malformed YAML, lacks a required field, or holds an invalid port number
- **THEN** the system SHALL raise a `ConfigError` naming the field and the reason.

### Requirement: Broker and board settings (C2)
The config SHALL require `broker.host`, SHALL default `broker.port` to 1883 within 1 to 65535, and SHALL select a board profile by key, defaulting to `mwh366`.

#### Scenario: 2.1
- **WHEN** optional fields are omitted
- **THEN** the system SHALL apply the defaults: broker port 1883 and board profile `mwh366`.

#### Scenario: 2.2
- **WHEN** the board profile key is not a known profile
- **THEN** the system SHALL raise a `ConfigError`.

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

### Requirement: Immutable runtime state (C4)
The controller SHALL hold its runtime state in a frozen `AppState`: the last poll snapshot, the connection state, the last write result and the control settings. A change SHALL create a new `AppState` and leave the previous one unchanged.

#### Scenario: 4.1
- **WHEN** a field of an `AppState` is assigned after creation
- **THEN** the system SHALL raise an error.

#### Scenario: 4.2
- **WHEN** a poll snapshot has some blocks that failed
- **THEN** its `values` SHALL contain only the keys of the successful blocks, in UTC, as raw register values, and `complete` SHALL be false.

#### Scenario: 4.3
- **WHEN** a write has been attempted
- **THEN** `last_write` SHALL hold the register key, the attempted value, the result (`confirmed`, `mismatch`, `failed` or `none`) and the timestamp, and SHALL be `None` before any write.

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

### Requirement: Runtime config updates (C6)
A runtime update SHALL be a partial set of fields, validated with the same rules as loading, and applied all together or not at all. When it succeeds, every registered callback SHALL be called in registration order with the old and the new config. Updates SHALL be applied one at a time.

#### Scenario: 6.1
- **WHEN** a valid partial update is applied
- **THEN** the unspecified fields SHALL keep their values, every callback SHALL be called with the same old and new config, and the update SHALL return true.

#### Scenario: 6.2
- **WHEN** an update has an invalid value, such as a poll interval of 0
- **THEN** no field SHALL change, no callback SHALL be called, and a `ConfigError` SHALL be raised.

#### Scenario: 6.3
- **WHEN** a callback raises an exception
- **THEN** the system SHALL log it and still call the remaining callbacks.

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

### Requirement: Device id (C8)
The config MAY set `device_id`, the name that identifies this heat pump in MQTT topics and Home Assistant ids. It SHALL be 1 to 32 characters of `a-z`, `0-9` and `_`, and SHALL default to `pool_heat_pump`.
#### Scenario: 8.1
- **WHEN** the config does not set `device_id`
- **THEN** the system SHALL use `pool_heat_pump`.
#### Scenario: 8.2
- **WHEN** `device_id` is empty, longer than 32 characters, not text, or contains a character outside `a-z`, `0-9` and `_`
- **THEN** the system SHALL raise a `ConfigError` naming `device_id`.
