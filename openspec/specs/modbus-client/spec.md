# modbus-client Specification

## Purpose

Read from the heat pump over Modbus within the bus rules: allowed read shapes, spacing between requests, a single master and reconnection with backoff.

## Requirements

### Requirement: Single sender and request spacing (C1)
The client SHALL be the only code that builds a Modbus request for the controller. It SHALL send one request at a time and leave at least the selected board's minimum gap between the end of one request and the start of the next, whether reads or writes.

#### Scenario: 1.1
- **WHEN** two reads are issued back to back
- **THEN** the second SHALL start no earlier than the board's `min_gap_s` after the first ended.

#### Scenario: 1.2
- **WHEN** a read and a write are issued concurrently
- **THEN** they SHALL be sent one after the other with the same gap.

#### Scenario: 1.3
- **WHEN** a read is requested for a block that is not in the profile's `poll_blocks` (which satisfy the board's read rules, so this includes every first address or count the rules forbid)
- **THEN** the client SHALL raise `ValueError` and send nothing.

### Requirement: Polling the plan (C2)
`poll()` SHALL read each block of the profile's `poll_blocks` in order and return an immutable snapshot.

#### Scenario: 2.1
- **WHEN** every block is answered
- **THEN** the snapshot SHALL hold the raw value of every register covered by the plan, keyed by register key, with a UTC timestamp and `complete` true.

#### Scenario: 2.2
- **WHEN** a block fails or is refused
- **THEN** the registers it covers SHALL be absent from the snapshot (not carried over from an earlier poll), the block's result SHALL carry its outcome and reason, `complete` SHALL be false, and later blocks SHALL still be read.

#### Scenario: 2.3
- **WHEN** a block fails
- **THEN** the client SHALL wait the quiet period of 1 s before the next request, as the probe does.

#### Scenario: 2.4
- **WHEN** the connection is lost during a poll
- **THEN** the remaining blocks SHALL be reported `failed` with reason `connection_lost` without being sent.

### Requirement: Reconnect and backoff (C3)
The client SHALL reconnect by itself after a lost connection, with exponential backoff starting at 1 s, doubling, capped at 60 s, and reset by a successful connection.

#### Scenario: 3.1
- **WHEN** connecting fails three times in a row
- **THEN** the waits before the attempts SHALL be 1 s, 2 s and 4 s.

#### Scenario: 3.2
- **WHEN** a connection succeeds after failures and a request is then answered on it
- **THEN** the next failure SHALL start again at 1 s. Connecting alone does not reset the backoff: a connection lost before any request is answered keeps it growing.

#### Scenario: 3.3
- **WHEN** the wait would exceed 60 s
- **THEN** it SHALL be 60 s.

#### Scenario: 3.4
- **WHEN** a connection that had answered a request is lost
- **THEN** the next reconnect attempt SHALL wait the 1 s quiet period, as after a failed block.

#### Scenario: 3.5
- **WHEN** the connector fails for any reason
- **THEN** the failure SHALL be recorded in the backoff like a refused connection.

#### Scenario: 3.6
- **WHEN** `poll()` or `write()` is called while disconnected
- **THEN** it SHALL attempt one reconnect if the backoff wait has elapsed, and otherwise return `connection_lost` results without waiting.

#### Scenario: 3.7
- **WHEN** a request times out but the socket is still open
- **THEN** the client SHALL NOT drop the connection (pymodbus' own disconnect-after-timeouts is switched off).

### Requirement: Allowlisted writes with read-back (C4)
`write(key, value)` SHALL encode through `codec.encode`, send function 05 for a coil or 06 for a holding register, and confirm by reading the value back.

#### Scenario: 4.1
- **WHEN** the profile is unverified, or the key is not on its intended allowlist
- **THEN** `write` SHALL raise `PermissionError` and send nothing, including no connection attempt.

#### Scenario: 4.2
- **WHEN** the value is out of range, off its step or the wrong type
- **THEN** `write` SHALL raise `ValueError` and send nothing.

#### Scenario: 4.3
- **WHEN** a permitted write is acknowledged and the read-back, taken through a poll-plan block that covers the register, equals the written raw value
- **THEN** the result SHALL be `confirmed`.

#### Scenario: 4.4
- **WHEN** the write is acknowledged but the read-back differs
- **THEN** the result SHALL be `mismatch` and carry both raw values.

#### Scenario: 4.5
- **WHEN** the write or the read-back fails or is refused
- **THEN** the result SHALL be `failed` with the reason, and the client SHALL NOT retry the write.

#### Scenario: 4.6
- **WHEN** the `mwh298` profile with a verified copy is used
- **THEN** only coil 0 and holding 0 to 4 SHALL be writable, and the same for the shipped (verified) `mwh366` profile. Service parameters, `unit_id`, forced defrost and factory reset SHALL be refused for both.

### Requirement: Transport options (C5)
The client SHALL support Modbus TCP and RTU-over-TCP framing and the board's unit id.

#### Scenario: 5.1
- **WHEN** the client is built with framing `rtu`
- **THEN** requests SHALL be RTU frames with CRC over TCP, and replies matched by order.

#### Scenario: 5.2
- **WHEN** the unit id is outside the profile's range
- **THEN** construction SHALL raise `ValueError`.

### Requirement: Reconnect to a new address on request (C6)
A TCP client SHALL switch to a new gateway host and port on request, without changing the unit id, the framing or the write rules.
#### Scenario: 6.1
- **WHEN** a reconnect to a new address is requested while a request is in flight
- **THEN** the client SHALL wait for that request to finish, SHALL close the old link, and SHALL send no request to the old address afterwards.
#### Scenario: 6.2
- **WHEN** a reconnect to a new address has been requested
- **THEN** the next read SHALL connect to the new address without waiting for an earlier backoff, a failed connection to it SHALL back off as usual, and no read SHALL be split across two addresses.
#### Scenario: 6.4
- **WHEN** the address changes while a poll pass is running
- **THEN** the client SHALL discard that whole pass, return it with every block failed, and read no further block of it, so no snapshot holds readings from two addresses.
#### Scenario: 6.3
- **WHEN** a reconnect is requested on a serial client
- **THEN** the client SHALL refuse and SHALL leave the link unchanged.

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
