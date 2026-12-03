# Spec Delta
## MODIFIED Requirements
### Requirement: Runtime updates keep the connection settings (R5)
A runtime update SHALL keep the serial port, serial parameters and timeout of the current config. In TCP mode a runtime update MAY change the gateway host and port, and the system SHALL persist the new values.
#### Scenario: 5.1
- **WHEN** a control setting is updated at runtime in serial mode
- **THEN** the system SHALL keep the serial port, serial parameters and timeout of the current config.
#### Scenario: 5.2
- **WHEN** the gateway host or port is updated at runtime in TCP mode with a valid value
- **THEN** the system SHALL apply it to the current config, SHALL persist it to `config.yaml`, and SHALL keep the timeout and framing of the current config.
#### Scenario: 5.3
- **WHEN** the gateway host or port is updated at runtime in serial mode
- **THEN** the system SHALL reject the update with a `ConfigError` naming the field, and SHALL leave the current config unchanged.
### Requirement: Startup and logging (R6)
The controller SHALL fail startup cleanly on an invalid config or invalid broker setting, and SHALL report the final error counts when it stops. It SHALL NOT log each poll result: poll results go to Home Assistant.
#### Scenario: 6.1
- **WHEN** the config is invalid
- **THEN** the system SHALL log the diagnostic and exit with status 1, without a traceback.
#### Scenario: 6.2
- **WHEN** a poll result is available
- **THEN** the system SHALL hand it to the Home Assistant publisher with values decoded through the selected board profile, and SHALL NOT log each value.
#### Scenario: 6.3
- **WHEN** `poll_interval_s` is 1
- **THEN** the system SHALL write no log line per poll.
#### Scenario: 6.4
- **WHEN** the controller stops
- **THEN** the system SHALL report the poll and write error counts of the final state.
#### Scenario: 6.5
- **WHEN** a broker setting is invalid
- **THEN** the system SHALL log the name of the setting, never its value, and exit with status 1.
