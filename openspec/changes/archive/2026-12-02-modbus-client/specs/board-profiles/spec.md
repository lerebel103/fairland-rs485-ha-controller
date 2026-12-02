## ADDED Requirements

### Requirement: Poll plan (B7)
A profile SHALL define `poll_blocks`, the ordered blocks the controller reads each cycle.

#### Scenario: 7.1
- **WHEN** a block in `poll_blocks` does not satisfy the profile's read rules (count and first address)
- **THEN** constructing the profile SHALL fail.

#### Scenario: 7.2
- **WHEN** a register's table and address are not covered by any `poll_blocks` entry and the register is not marked `poll=False`
- **THEN** constructing the profile SHALL fail. Registers the unit is known not to serve are marked `poll=False`.

#### Scenario: 7.3
- **WHEN** the profile has an intended writable register
- **THEN** that register SHALL be covered by `poll_blocks`, so a write can be read back.

#### Scenario: 7.4
- **WHEN** the board pages are rendered
- **THEN** the read-rules table SHALL list the poll plan, and a stale page SHALL fail the documentation test.
