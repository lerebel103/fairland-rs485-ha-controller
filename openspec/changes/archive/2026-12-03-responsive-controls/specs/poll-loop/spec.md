## MODIFIED Requirements

### Requirement: Polling cycle (L1)
The loop SHALL repeat: wait for the poll interval, call `client.poll()`, store the snapshot in the application state, apply queued commands, and notify subscribers. While it waits, a queued command SHALL end the wait early once a first poll has completed; the loop SHALL then apply the queued commands without polling and resume waiting for the rest of the interval. It SHALL NOT start running until `run()` is called.

#### Scenario: 1.1
- **WHEN** `run()` is called
- **THEN** the loop SHALL sleep for the poll interval, poll, update the state and repeat.

#### Scenario: 1.2
- **WHEN** a poll returns a complete snapshot
- **THEN** the connection state SHALL become `connected` and the state timestamp SHALL be the snapshot's `taken_at`.

#### Scenario: 1.3
- **WHEN** a poll returns a partial snapshot
- **THEN** the snapshot SHALL still be stored, the connection state SHALL stay as it was or become `failed` if the client is disconnected, and the loop SHALL continue.

#### Scenario: 1.4
- **WHEN** the loop has been created but no poll has completed
- **THEN** the state SHALL have no snapshot and the connection state `disconnected`.

#### Scenario: 1.5
- **WHEN** a command is queued while the loop waits and a poll has completed before
- **THEN** the command SHALL be written without waiting for the interval and without a poll first, and the next poll SHALL start when the original interval ends, not later.

#### Scenario: 1.6
- **WHEN** a command is queued before the first poll has completed
- **THEN** it SHALL be applied after that first poll, as before.

#### Scenario: 1.7
- **WHEN** a command is queued while a poll is running
- **THEN** it SHALL be applied when that poll ends, before the loop waits again.

#### Scenario: 1.8
- **WHEN** no command is queued during a wait
- **THEN** the loop SHALL wait exactly the poll interval, as before.
