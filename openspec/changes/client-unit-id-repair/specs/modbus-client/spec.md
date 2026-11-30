## MODIFIED Requirements

### Requirement: Transport options (C5)
The client SHALL support Modbus TCP and RTU-over-TCP framing and the board's unit id, and MAY restore a lost unit-id byte on read replies only when explicitly enabled with RTU framing.

#### Scenario: 5.1
- **WHEN** the client is built with framing `rtu`
- **THEN** requests SHALL be RTU frames with CRC over TCP, and replies matched by order.

#### Scenario: 5.2
- **WHEN** the unit id is outside the profile's range
- **THEN** construction SHALL raise `ValueError`.

#### Scenario: 5.3
- **WHEN** `restore_unit_id` is enabled with framing `tcp`
- **THEN** construction SHALL raise `ValueError`.

#### Scenario: 5.4
- **WHEN** `restore_unit_id` is not enabled
- **THEN** no reply SHALL be altered.

## ADDED Requirements

### Requirement: Repaired reads (C6)
With `restore_unit_id` enabled, a read reply missing its first byte SHALL be accepted only if the restored frame has the request's function code (or its exception), the byte count the request implies and a valid CRC.

#### Scenario: 6.1
- **WHEN** a reply lacks only the unit id and the restored frame passes those checks
- **THEN** the block SHALL be `ok`, marked `repaired`, and its values SHALL be in the snapshot.

#### Scenario: 6.2
- **WHEN** the restored frame fails any check
- **THEN** the reply SHALL be treated as no reply.

#### Scenario: 6.3
- **WHEN** a poll contains repaired blocks
- **THEN** the snapshot SHALL report their count, and `complete` SHALL stay true when every block answered.

#### Scenario: 6.4
- **WHEN** a write acknowledgement loses its unit id
- **THEN** it SHALL NOT be repaired; the write SHALL be reported `failed` and never retried.

### Requirement: Stream flush after a timeout (C7)
With RTU framing, after a request times out the client SHALL close and reopen the connection, after the quiet period and before the next request, so that a late reply cannot be matched to another request.

#### Scenario: 7.1
- **WHEN** a block times out and a later block in the same poll is answered
- **THEN** the connection SHALL have been reopened in between, and the later block SHALL NOT be `unconfirmed`.

#### Scenario: 7.2
- **WHEN** reopening fails
- **THEN** the remaining blocks SHALL be `failed` with reason `connection_lost` and the backoff of C3 SHALL apply.

#### Scenario: 7.3
- **WHEN** framing is `tcp`
- **THEN** a timeout SHALL NOT cause a reopen (transaction ids match replies).
