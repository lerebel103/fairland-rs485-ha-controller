## MODIFIED Requirements

### Requirement: Connecting to the gateway (R1)
The probe SHALL connect to the gateway from command-line arguments alone, with no config file.

#### Scenario: 1.1
- **WHEN** the probe runs
- **THEN** the system SHALL accept the gateway host as a required command-line argument.

#### Scenario: 1.2
- **WHEN** the probe runs
- **THEN** the system SHALL accept the TCP port, the Modbus unit id and the reply timeout as optional command-line arguments, defaulting to port 4196, the selected board's default unit id and a timeout of 3 seconds, and SHALL accept the framing (`tcp` or `rtu`) as an optional command-line argument, defaulting to `tcp`, and the keep-going flag (Requirement 5.7).

#### Scenario: 1.3
- **WHEN** the port is outside 1–65535, the unit id is outside the selected board's unit id range, or the timeout is outside 0.5–30 seconds
- **THEN** the system SHALL exit with status 2 and a message naming the invalid argument, without opening a connection.

#### Scenario: 1.4
- **WHEN** the probe runs
- **THEN** the system SHALL open at most one TCP connection per run and close it before exiting, including when the run is aborted or interrupted.

#### Scenario: 1.5
- **WHEN** the connection cannot be established within the timeout
- **THEN** the system SHALL exit with status 2 and a message naming the host and port, without retrying.

#### Scenario: 1.6
- **WHEN** the probe runs
- **THEN** the system SHALL complete every check that can end the run with status 2 without a connection (argument validation, the output-path check of Requirement 8.4, and the interactivity check of Requirement 4.5) before showing the confirmation prompt.

#### Scenario: 1.7
- **WHEN** the probe runs
- **THEN** the system SHALL accept the board as an optional command-line argument, defaulting to `mwh366`, and SHALL exit with status 2 and a message listing the known boards when the value is not a known board.

### Requirement: Bus rules (R3)
The probe SHALL follow the selected board's bus rules for read shapes, first addresses, spacing and one request at a time.
Scenarios 3.9 and 3.10 (restoring a lost unit id byte) were removed on 2026-12-02. The other numbers are unchanged.


#### Scenario: 3.1
- **WHEN** the probe runs
- **THEN** the system SHALL read coils, discrete inputs, holding registers and input registers only with the counts the selected board's read rules allow.

#### Scenario: 3.2
- **WHEN** the probe runs
- **THEN** the system SHALL start every read at the first address of a block in the selected board's probe plan or, with the extended flag, its extended probe plan, and at no other address.

#### Scenario: 3.3
- **WHEN** the probe runs
- **THEN** the system SHALL send requests strictly one at a time, sending the next request only after the previous one has been answered or has timed out.

#### Scenario: 3.4
- **WHEN** the probe runs
- **THEN** the system SHALL wait at least the selected board's minimum request gap between the end of one request (reply received or timeout elapsed) and the start of the next.

#### Scenario: 3.5
- **WHEN** the probe runs with the default framing
- **THEN** the system SHALL use Modbus TCP framing (MBAP header with transaction ids) and SHALL rely on the Modbus library to match each reply to its request by transaction id, so that a reply is never attributed to another request.

#### Scenario: 3.8
- **WHEN** the probe runs with `rtu` framing
- **THEN** the system SHALL send Modbus RTU frames (unit id, PDU and CRC) over the TCP connection, for a gateway that passes bytes through unchanged, and SHALL match each reply to its request by order. Order matching is unambiguous only when the previous request was answered; Requirement 3.11 covers the block after a timeout.

#### Scenario: 3.6
- **WHEN** a block's outcome is failed for any reason other than connection lost
- **THEN** the system SHALL wait at least 1 second before sending the next request.

#### Scenario: 3.7
- **WHEN** the probe runs
- **THEN** the system SHALL NOT retry a block, whatever its outcome, and SHALL disable the Modbus library's automatic retries, its automatic reconnection, and its closing of the connection after repeated timeouts, so that only Requirement 5 decides when a run ends.

#### Scenario: 3.11
- **WHEN** the probe runs with `rtu` framing and a block's outcome is ok after any earlier block in the run failed with no reply
- **THEN** the system SHALL mark that block as unconfirmed in the report (its block line, and every summary item and active fault decoded from it) and in the transcript, because a late reply can shift every later reply by one block and nothing in the replies shows when that ends, and SHALL count it as not ok for the exit status (Requirement 9.1).

### Requirement: The transcript (R8)
The probe SHALL save the run as a machine-readable transcript that contains no site-specific value.

#### Scenario: 8.1
- **WHEN** an output path is given
- **THEN** the system SHALL write a JSON transcript to that path containing exactly: a transcript format version of 3, the probe version, the board key, the start time in UTC, the port, unit id and timeout, whether the extended flag was set, how the run ended (complete, aborted after consecutive failures, aborted on connection loss, or interrupted), and for every block in the run its table, first address, count, whether it is extended, outcome, failure reason or exception code if any, whether it is unconfirmed (Requirement 3.11), and raw values.

#### Scenario: 8.2
- **WHEN** the probe runs
- **THEN** the system SHALL NOT write the gateway host, credentials or any other site-specific value to the transcript, so that a transcript can be committed as a test fixture unchanged.

#### Scenario: 8.3
- **WHEN** the probe runs
- **THEN** the system SHALL write the transcript when the run is aborted or interrupted after connecting, containing the blocks read so far and the blocks not attempted.

#### Scenario: 8.4
- **WHEN** the output path already exists and the overwrite flag is absent, or its directory does not exist or is not writable
- **THEN** the system SHALL exit with status 2 before opening a connection.

#### Scenario: 8.5
- **WHEN** the transcript cannot be written
- **THEN** the system SHALL print the report as normal and print the write error.
