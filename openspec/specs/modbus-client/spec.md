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
- **THEN** only coil 0 and holding 0 to 4 SHALL be writable; with a verified `mwh366` copy only coil 0 and `power_mode`. Service parameters, `unit_id`, forced defrost and factory reset SHALL be refused for both.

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
