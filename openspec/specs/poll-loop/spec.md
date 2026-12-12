# poll-loop Specification

## Purpose
Poll the heat pump on a fixed interval, apply queued commands after each poll, keep an immutable application state and tell subscribers about every change, and shut down without leaving a half-finished exchange on the bus.

## Requirements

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
- **WHEN** a command is queued while a poll is running and a poll has completed before
- **THEN** it SHALL be applied after the block being read has finished and before the next block is read; a command queued while the last block is being read SHALL be applied when that poll ends, before the loop waits again.

#### Scenario: 1.8
- **WHEN** no command is queued during a wait
- **THEN** the loop SHALL wait exactly the poll interval, as before.

### Requirement: Subscribers (L2)
The loop SHALL call every registered subscriber with `(old_state, new_state)`, both frozen, in registration order, after each poll and each write.

#### Scenario: 2.1
- **WHEN** a subscriber raises an exception
- **THEN** the loop SHALL log it, call the next subscriber, and keep the new state.

#### Scenario: 2.2
- **WHEN** no subscriber is registered
- **THEN** the loop SHALL run normally.

### Requirement: Command queue and writes (L3)
The loop SHALL hold up to 100 queued commands, apply them in order after a poll or between the blocks of a poll through `client.write()`, and record the result of each in `last_write`. A command value MAY be a boolean, an integer or a decimal.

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

### Requirement: Immutable snapshots (L4)
`get_state()` SHALL return a frozen copy of the current state, and a later change SHALL not alter a copy already returned. The state layer SHALL store raw register values without scaling or decoding.

#### Scenario: 4.1
- **WHEN** a caller assigns a field of a returned state
- **THEN** the system SHALL raise an error.

### Requirement: Poll interval changes (L5)
The loop SHALL take the poll interval from the config as a start-to-start period: each poll SHALL be due one interval after the previous poll started, so that the time a poll and its writes take on the bus does not lengthen the cycle. A changed interval SHALL apply to the wait in progress.

#### Scenario: 5.1
- **WHEN** the interval changes from 10 to 5 during a poll
- **THEN** that poll SHALL complete, and the next SHALL start 5 seconds after that poll started, or at once if that time has already passed.

#### Scenario: 5.2
- **WHEN** an update with an invalid interval is rejected by the config
- **THEN** the loop SHALL keep the old interval.

#### Scenario: 5.3
- **WHEN** the interval changes while the loop waits for the next poll
- **THEN** the next poll SHALL be due one new interval after the previous poll started, at once if that time has already passed, and the wait SHALL be shortened or lengthened to match.

#### Scenario: 5.4
- **WHEN** a poll and its writes take longer than the interval
- **THEN** the next poll SHALL start at once, and the one after it one interval after that poll started; missed periods SHALL NOT be caught up.

#### Scenario: 5.5
- **WHEN** the config is updated without changing the interval
- **THEN** the wait in progress SHALL NOT be interrupted.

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

### Requirement: Commands between the blocks of a poll (L8)
Once a first poll has completed, the loop SHALL apply the commands queued so far after each block of a poll except the last, then let the poll continue, so that a command never waits for the rest of a pass.

#### Scenario: 8.1
- **WHEN** a command is queued while block 3 of a 17-block poll is being read
- **THEN** its write SHALL be sent after block 3 has finished and before block 4 is read, its read-back SHALL reach the subscribers at once, and the poll SHALL then read blocks 4 to 17.

#### Scenario: 8.2
- **WHEN** a command is queued during the first poll after start
- **THEN** no write SHALL be sent during that poll, and the command SHALL be applied after it (Scenario 1.6).

#### Scenario: 8.3
- **WHEN** several commands are queued before a gap between two blocks
- **THEN** all of them SHALL be written in FIFO order in that gap, a command queued while they are being written SHALL wait for the next gap, and the number written in one gap SHALL NOT exceed the number queued when the gap began.

#### Scenario: 8.4
- **WHEN** a write returns `mismatch` or `failed`, or raises, during a poll
- **THEN** it SHALL be recorded as in Scenario 3.2 and the poll SHALL continue with the next block.

#### Scenario: 8.5
- **WHEN** a register is written during a poll, and the block that covers it was read earlier in that poll
- **THEN** the snapshot of that poll SHALL hold the value of that register read after the write, whether the write was confirmed, mismatched or failed, and never the earlier reading.

#### Scenario: 8.6
- **WHEN** a write during a poll has been notified to the subscribers
- **THEN** the notification that follows the poll SHALL NOT report that write again: its failure SHALL NOT be logged a second time, and its read-back SHALL NOT be published a second time.

#### Scenario: 8.7
- **WHEN** `stop()` is called during a poll
- **THEN** no further command SHALL be started, and the poll and a write in progress SHALL finish as in `L6`.

#### Scenario: 8.8
- **WHEN** writes make a poll last longer than the poll interval
- **THEN** the next poll SHALL start at once and the one after it one interval after that, as in Scenario 5.4.

#### Scenario: 8.9
- **WHEN** the connection is lost during a poll
- **THEN** no command SHALL be applied between the remaining blocks, which are reported failed without being sent, and the queued commands SHALL be applied when the poll ends, as before.
