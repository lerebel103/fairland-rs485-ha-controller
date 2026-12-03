# poll-loop Specification

## Purpose
Poll the heat pump on a fixed interval, apply queued commands after each poll, keep an immutable application state and tell subscribers about every change, and shut down without leaving a half-finished exchange on the bus.

## Requirements

### Requirement: Polling cycle (L1)
The loop SHALL repeat: wait for the poll interval, call `client.poll()`, store the snapshot in the application state, apply queued commands, and notify subscribers. It SHALL NOT start running until `run()` is called.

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

### Requirement: Subscribers (L2)
The loop SHALL call every registered subscriber with `(old_state, new_state)`, both frozen, in registration order, after each poll and each write.

#### Scenario: 2.1
- **WHEN** a subscriber raises an exception
- **THEN** the loop SHALL log it, call the next subscriber, and keep the new state.

#### Scenario: 2.2
- **WHEN** no subscriber is registered
- **THEN** the loop SHALL run normally.

### Requirement: Command queue and writes (L3)
The loop SHALL hold up to 100 queued commands, apply them in order after a poll through `client.write()`, and record the result of each in `last_write`.

#### Scenario: 3.1
- **WHEN** a command is enqueued while the queue holds 100
- **THEN** the system SHALL raise `QueueFullError` and not enqueue it.

#### Scenario: 3.2
- **WHEN** a write returns `mismatch` or `failed`, or raises
- **THEN** `last_write.result` SHALL record it, the loop SHALL NOT retry it in this cycle, and the next write SHALL still be attempted.

#### Scenario: 3.3
- **WHEN** several writes are queued
- **THEN** all SHALL be attempted in one cycle in FIFO order, and subscribers SHALL see the state after each.

### Requirement: Immutable snapshots (L4)
`get_state()` SHALL return a frozen copy of the current state, and a later change SHALL not alter a copy already returned. The state layer SHALL store raw register values without scaling or decoding.

#### Scenario: 4.1
- **WHEN** a caller assigns a field of a returned state
- **THEN** the system SHALL raise an error.

### Requirement: Poll interval changes (L5)
The loop SHALL take the poll interval from the config and SHALL apply a changed interval on the next cycle without interrupting the current one.

#### Scenario: 5.1
- **WHEN** the interval changes from 10 to 5 during a poll
- **THEN** that cycle SHALL complete and the next SHALL start 5 seconds after the previous poll and writes end.

#### Scenario: 5.2
- **WHEN** an update with an invalid interval is rejected by the config
- **THEN** the loop SHALL keep the old interval.

### Requirement: Graceful shutdown (L6)
`stop()` SHALL set the shutdown flag, wake the idle wait, let a poll or write in progress finish for at most the stop timeout, discard queued commands, and leave `run()` free to be called again.

#### Scenario: 6.1
- **WHEN** `stop()` is called while the loop waits for the next poll
- **THEN** no further poll SHALL start.

#### Scenario: 6.2
- **WHEN** `stop()` is called with commands queued
- **THEN** they SHALL be discarded unsent.

#### Scenario: 6.3
- **WHEN** a poll or write is still running after the stop timeout
- **THEN** the loop SHALL cancel it and close the client connection.

### Requirement: Error handling (L7)
A poll that raises, a block that fails or is refused, or a write that raises SHALL be logged, counted in the state, and SHALL NOT stop the loop or corrupt the state. The recurring poll failures (a poll that raises, failed or refused blocks) SHALL be logged through the log throttle, not once per block per pass.
#### Scenario: 7.1
- **WHEN** `client.poll()` raises
- **THEN** the loop SHALL log the exception type and message through the throttle, count a poll error and continue with the next cycle.
#### Scenario: 7.2
- **WHEN** a block fails with a reason, or the gateway answers a block with a Modbus exception code
- **THEN** the loop SHALL count every such block as an error, and SHALL log one throttled line per pass naming the number of failed blocks and the first failure.
#### Scenario: 7.3
- **WHEN** the connection state changes between `connected` and `failed`
- **THEN** the loop SHALL record the transition in the state.
#### Scenario: 7.4
- **WHEN** a pass has no failed block, or a poll succeeds after one that raised
- **THEN** the loop SHALL emit one recovery line for each condition that had been logged, and none otherwise.
