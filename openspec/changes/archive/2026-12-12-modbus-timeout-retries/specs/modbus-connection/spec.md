## MODIFIED Requirements

### Requirement: Timeout (R4)
The `modbus.timeout` option SHALL apply to both modes. It is the number of seconds the controller waits for the reply to one request, from 0.2 to 30, and defaults to 0.5.

#### Scenario: 4.1
- **WHEN** a TCP config sets `timeout: 30`
- **THEN** the system SHALL use 30 seconds.

#### Scenario: 4.2
- **WHEN** the timeout is zero, negative, below 0.2 or above 30, not finite, not a number, or a boolean
- **THEN** the system SHALL raise a `ConfigError` naming `timeout`.

#### Scenario: 4.3
- **WHEN** the config has no `timeout`
- **THEN** the system SHALL use 0.5 seconds.

#### Scenario: 4.4
- **WHEN** the config sets `timeout: 0.2`
- **THEN** the system SHALL accept it.

### Requirement: Runtime updates keep the connection settings (R5)
A runtime update SHALL keep every connection setting it does not name: the serial port, the serial parameters, the unit id, the framing, the timeout and the retries. A runtime update MAY change the timeout and the retries in both modes and, in TCP mode, the gateway host and port, and the system SHALL persist the new values.

#### Scenario: 5.1
- **WHEN** a control setting is updated at runtime in serial mode
- **THEN** the system SHALL keep the serial port, serial parameters, timeout and retries of the current config.

#### Scenario: 5.2
- **WHEN** the gateway host or port is updated at runtime in TCP mode with a valid value
- **THEN** the system SHALL apply it to the current config, SHALL persist it to `config.yaml`, and SHALL keep the timeout, retries and framing of the current config.

#### Scenario: 5.3
- **WHEN** the gateway host or port is updated at runtime in serial mode
- **THEN** the system SHALL reject the update with a `ConfigError` naming the field, and SHALL leave the current config unchanged.

#### Scenario: 5.4
- **WHEN** the timeout or the retries are updated at runtime with a valid value, in either mode
- **THEN** the system SHALL apply it to the current config, SHALL persist it to `config.yaml`, and SHALL keep every other connection setting.

## ADDED Requirements

### Requirement: Retries (R8)
The `modbus.retries` option SHALL apply to both modes. It is the number of times a failed read is repeated, an integer from 0 to 5, and defaults to 2.

#### Scenario: 8.1
- **WHEN** the config has no `retries`
- **THEN** the system SHALL use 2.

#### Scenario: 8.2
- **WHEN** the config sets `retries: 0` or `retries: 5`
- **THEN** the system SHALL accept it.

#### Scenario: 8.3
- **WHEN** the retries are negative, above 5, fractional, not a number, or a boolean
- **THEN** the system SHALL raise a `ConfigError` naming `retries`.

#### Scenario: 8.4
- **WHEN** the config has a `gateway` section and no `modbus` section
- **THEN** the system SHALL read `timeout` and `retries` from the `gateway` section with the same defaults.

#### Scenario: 8.5
- **WHEN** `config.yaml.example` is loaded
- **THEN** it SHALL document `timeout` and `retries` with their defaults and ranges, and SHALL load without error.
### Requirement: Library logging (R9)
The app SHALL read the log level from the `LOG_LEVEL` environment variable (`DEBUG`, `INFO`, `WARNING` or `ERROR`, in any letter case; default `INFO`). Unless the level is `DEBUG`, the app SHALL emit no record from the `pymodbus` loggers, error or packet trace.
#### Scenario: 9.1
- **WHEN** `LOG_LEVEL` is not set and the pymodbus library logs an error or a packet trace
- **THEN** no record SHALL be emitted from the `pymodbus` loggers.
#### Scenario: 9.2
- **WHEN** `LOG_LEVEL` is `DEBUG` and the pymodbus library logs an error or a packet trace
- **THEN** the records SHALL be emitted.
#### Scenario: 9.3
- **WHEN** `LOG_LEVEL` is not set and the app logs a throttled read-failure warning
- **THEN** the warning SHALL be emitted as before.
#### Scenario: 9.4
- **WHEN** `LOG_LEVEL` is not one of the four levels
- **THEN** the app SHALL log one warning naming the variable and use `INFO`.
