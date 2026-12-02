## ADDED Requirements

### Requirement: Connection mode (R1)

The controller SHALL connect to the pump either through a Modbus TCP gateway or through a serial RTU device, as chosen by `modbus.mode`.

#### Scenario: 1.1
- **WHEN** the config has `modbus.mode: tcp` or no mode
- **THEN** the system SHALL require `modbus.host` and SHALL default the port to 502.

#### Scenario: 1.2
- **WHEN** the config has `modbus.mode: serial`
- **THEN** the system SHALL require `modbus.serial_port` naming an existing device and SHALL default to 9600 baud, no parity, 8 data bits and 1 stop bit.

#### Scenario: 1.3
- **WHEN** the mode is neither `tcp` nor `serial`
- **THEN** the system SHALL raise a `ConfigError` naming `modbus.mode`.

#### Scenario: 1.4
- **WHEN** the baud rate, parity, data bits or stop bits are outside the supported values, or the device does not exist
- **THEN** the system SHALL raise a `ConfigError` naming the field.

#### Scenario: 1.5
- **WHEN** a serial client is created
- **THEN** the system SHALL use RTU framing whatever framing was requested, and SHALL open the device with retries and reconnection of the Modbus library switched off.

### Requirement: Existing configurations keep working (R2)

A configuration written before the `modbus` section existed SHALL load unchanged.

#### Scenario: 2.1
- **WHEN** the config has a `gateway` section and no `modbus` section
- **THEN** the system SHALL read it as TCP mode with port default 4196 and unit-id restoration off, and SHALL name `gateway` in any error.

#### Scenario: 2.2
- **WHEN** the config has both sections
- **THEN** the system SHALL use the `modbus` section.

#### Scenario: 2.3
- **WHEN** `config.yaml.example` is loaded
- **THEN** the system SHALL accept it and create a client from it.

### Requirement: Unit-id restoration (R3)

The controller SHALL repair replies that lost their unit-id byte only where RTU frames are used.

#### Scenario: 3.1
- **WHEN** `restore_unit_id` is not set
- **THEN** the system SHALL default it to true for serial mode and for TCP mode with framing `RTU_OVER_TCP`, and to false otherwise.

#### Scenario: 3.2
- **WHEN** TCP mode has `restore_unit_id: true` and framing `auto` or `TCP`
- **THEN** the system SHALL raise a `ConfigError` naming `restore_unit_id`.

#### Scenario: 3.3
- **WHEN** a serial client is created with `restore_unit_id` true
- **THEN** the system SHALL attach a unit-id restorer to the serial connection.

### Requirement: Timeout (R4)

The `modbus.timeout` option SHALL apply to both modes.

#### Scenario: 4.1
- **WHEN** a TCP config sets `timeout: 30`
- **THEN** the system SHALL use 30 seconds.

#### Scenario: 4.2
- **WHEN** the timeout is zero, negative, not finite, not a number, or a boolean
- **THEN** the system SHALL raise a `ConfigError` naming `timeout`.

### Requirement: Runtime updates keep the connection settings (R5)

#### Scenario: 5.1
- **WHEN** a control setting is updated at runtime in serial mode
- **THEN** the system SHALL keep the serial port, serial parameters, timeout and `restore_unit_id` of the current config.

#### Scenario: 5.2
- **WHEN** a control setting is updated at runtime in TCP mode with an explicit `restore_unit_id: false`
- **THEN** the system SHALL keep it false.

### Requirement: Startup and logging (R6)

#### Scenario: 6.1
- **WHEN** the config is invalid
- **THEN** the system SHALL log the diagnostic and exit with status 1, without a traceback.

#### Scenario: 6.2
- **WHEN** a poll result is logged
- **THEN** the system SHALL name operating and power modes from the selected board profile and show temperatures through the register's codec and unit.

#### Scenario: 6.3
- **WHEN** `poll_interval_s` is below one second
- **THEN** the system SHALL keep logging, at most once per second.

#### Scenario: 6.4
- **WHEN** the controller stops
- **THEN** the system SHALL report the poll and write error counts of the final state.

### Requirement: Serial deployment under Docker (R7)

#### Scenario: 7.1
- **WHEN** a serial install is started with `docker-compose.serial.yml`
- **THEN** the system SHALL pass the adapter into the container and add the device's group for the non-root user, and the base compose file SHALL NOT require an adapter.
