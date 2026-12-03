## MODIFIED Requirements

### Requirement: Command queue and writes (L3)
The loop SHALL hold up to 100 queued commands, apply them in order after a poll through `client.write()`, and record the result of each in `last_write`. A command value MAY be a boolean, an integer or a decimal.

#### Scenario: 3.1
- **WHEN** a command is enqueued while the queue holds 100
- **THEN** the system SHALL raise `QueueFullError` and not enqueue it.

#### Scenario: 3.2
- **WHEN** a write returns `mismatch` or `failed`, or raises
- **THEN** `last_write.result` SHALL record it, the loop SHALL NOT retry it in this cycle, and the next write SHALL still be attempted.

#### Scenario: 3.3
- **WHEN** several writes are queued
- **THEN** all SHALL be attempted in one cycle in FIFO order, and subscribers SHALL see the state after each.

#### Scenario: 3.4
- **WHEN** a decimal value such as 28.5 is enqueued for a setpoint
- **THEN** it SHALL reach `client.write()` unchanged, and `PermissionError` or `ValueError` from the client SHALL be recorded as a failed write without stopping the loop.
