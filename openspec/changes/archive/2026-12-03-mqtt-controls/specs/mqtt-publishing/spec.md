## MODIFIED Requirements

### Requirement: No pump control (P10)
This capability SHALL NOT send Modbus requests itself. The only path to the pump SHALL be `CommandPort.enqueue_all`, which feeds the poll loop's queue and the client's allowlist and verification checks.

#### Scenario: 10.1
- **WHEN** any message arrives on a topic the app subscribes to, and the command port is a fake that records its calls
- **THEN** no Modbus request SHALL result, and the only recorded calls SHALL be `enqueue_all` of keys that `profile.may_write` accepts, with a value that passed validation.

#### Scenario: 10.2
- **WHEN** the module's imports are inspected
- **THEN** it SHALL NOT import the Modbus codec's encode or write functions, `pymodbus`, or the client.
