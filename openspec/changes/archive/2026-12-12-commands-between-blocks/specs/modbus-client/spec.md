## ADDED Requirements

### Requirement: Pausing a poll between blocks (C9)
`poll()` SHALL be able to hand control to its caller after each block except the last, and SHALL read again any block that covers a register the caller wrote meanwhile.

#### Scenario: 9.1
- **WHEN** `poll()` is given a pause callback
- **THEN** it SHALL await the callback after every block except the last, outside the client lock, so a write can take the lock between two blocks, and SHALL read the next block only after the callback returns.

#### Scenario: 9.2
- **WHEN** `poll()` is given no callback
- **THEN** it SHALL behave exactly as before.

#### Scenario: 9.3
- **WHEN** the callback returns the keys of registers it wrote and the block covering one of them was already read in this poll
- **THEN** `poll()` SHALL read that block again at once, with the board's request gap and the configured retries, and SHALL replace the earlier result with the new one in the snapshot, whatever the outcome of the write; if the new read fails, the registers of that block SHALL be absent from the snapshot and `complete` SHALL be false.

#### Scenario: 9.4
- **WHEN** the callback returns the key of a register whose block has not been read yet in this poll
- **THEN** `poll()` SHALL read that block once, in its place in the plan.

#### Scenario: 9.5
- **WHEN** the callback returns several keys covered by the same block
- **THEN** that block SHALL be read again once, and a key that is not in the poll plan SHALL be ignored.

#### Scenario: 9.6
- **WHEN** a block ends with the connection lost, or the gateway address changes during the poll
- **THEN** `poll()` SHALL NOT call the callback for the remaining blocks and the existing handling (Scenarios 2.4 and 6.4) SHALL apply.

#### Scenario: 9.7
- **WHEN** the callback raises an exception
- **THEN** `poll()` SHALL let it propagate and read no further block.
