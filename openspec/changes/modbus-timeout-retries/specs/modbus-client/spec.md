## ADDED Requirements

### Requirement: Read retries (C7)
A read that gets no usable reply SHALL be repeated up to the configured number of retries. A write SHALL never be repeated.

#### Scenario: 7.1
- **WHEN** retries is 2 and the first attempt of a read gets no reply and the second is answered
- **THEN** the read SHALL return the second attempt's values as `ok`, exactly two requests SHALL have been sent for it, and a poll pass in which every block ends `ok` SHALL be `complete`.

#### Scenario: 7.2
- **WHEN** retries is 2 and all three attempts of a read get no reply
- **THEN** the read SHALL end `failed` with reason `no_reply` after exactly three requests, and the poll pass SHALL go on to the next block.

#### Scenario: 7.3
- **WHEN** retries is 0 and a read gets no reply
- **THEN** exactly one request SHALL be sent for it.

#### Scenario: 7.4
- **WHEN** an attempt ends in a gateway exception (0x0A or 0x0B) or a reply of the wrong length
- **THEN** it SHALL be repeated like a missing reply, up to the configured retries.

#### Scenario: 7.5
- **WHEN** the pump answers a read with a Modbus exception, or the connection is lost
- **THEN** the read SHALL NOT be repeated, and the existing handling (the exception is reported as `refused`; the loss backs off and reconnects) SHALL apply.

#### Scenario: 7.6
- **WHEN** a read is repeated
- **THEN** the repeat SHALL start no earlier than the board's minimum gap after the failed attempt ended and after the quiet period that follows a failed read, and the request SHALL be the same block, with the same shape, as the first attempt.

#### Scenario: 7.7
- **WHEN** the client uses RTU framing and an attempt timed out
- **THEN** the client SHALL reopen the connection before repeating, so that a late reply to the failed attempt cannot be taken as the answer to the repeat, and the repeat's reply SHALL count as confirmed.

#### Scenario: 7.8
- **WHEN** the read-back that follows a write gets no reply
- **THEN** it SHALL be repeated like any read, and the write itself SHALL NOT be sent again, whatever the retries.

#### Scenario: 7.9
- **WHEN** a reconnect to a new address is requested while a read is being repeated
- **THEN** the client SHALL let that read, including its repeats, finish before closing the old link.

### Requirement: Timeout and retries of a running client (C8)
A running client SHALL accept a new reply timeout and a new number of retries without being rebuilt.

#### Scenario: 8.1
- **WHEN** the retries are changed to a value from 0 to 5
- **THEN** the next read SHALL use it, and the link SHALL stay open.

#### Scenario: 8.2
- **WHEN** the timeout is changed to a value from 0.2 to 30 seconds while a request is in flight
- **THEN** the client SHALL let that request finish, SHALL close the link, and the next read SHALL open a new connection that uses the new timeout, without waiting for an earlier backoff.

#### Scenario: 8.3
- **WHEN** the timeout is outside 0.2 to 30 seconds or not a finite number, the retries are outside 0 to 5 or not an integer, or either is a boolean
- **THEN** the client SHALL raise `ValueError` and SHALL keep its current values and its link.

#### Scenario: 8.4
- **WHEN** a client is built without a timeout or without retries
- **THEN** it SHALL use a timeout of 0.5 seconds and 2 retries.
