# write-check Specification

## Purpose

Produce the evidence for verifying a board profile on a real pump: write every value of a fixed set of candidate registers through a single guarded sender, read each value back straight away and after a settle time, restore every original value on every exit path, and report the result as text and a JSON transcript. It is the one approved write path outside the controller's write gate.

## Requirements

### Requirement: Candidate set (W1)
The program SHALL write only the registers in a fixed candidate set: `power`, `operating_mode`, `power_mode`, `target_temp_auto`, `target_temp_heating` and `target_temp_cooling`, at the table and address the selected profile gives them.

#### Scenario: 1.1
- **WHEN** the candidate set is inspected
- **THEN** it SHALL equal exactly those six keys, and none of `unit_id`, `forced_defrost`, `factory_reset` or any register the profile marks not device-writable SHALL be in it.

#### Scenario: 1.2
- **WHEN** `--keys` names a key outside the candidate set
- **THEN** the program SHALL exit with status 2 before opening a connection.

#### Scenario: 1.3
- **WHEN** the selected profile does not define a candidate key, or defines it as not device-writable or without a raw range
- **THEN** the program SHALL exit with status 2 before opening a connection, naming the key.

#### Scenario: 1.4
- **WHEN** the program runs
- **THEN** the controller's write gate SHALL be unchanged: `BoardProfile.may_write` and `codec.encode` SHALL still refuse every key of an unverified profile.

### Requirement: Single sender (W2)
Every request SHALL go through one sender whose operations are reading a block of the profile's poll plan and writing one candidate register.

#### Scenario: 2.1
- **WHEN** the program runs
- **THEN** the only function codes issued SHALL be 01, 02, 03 and 04 for reads, 05 for a coil write and 06 for a holding write; never 15 or 16.

#### Scenario: 2.2
- **WHEN** a write is requested for an address that is not a candidate's address in its table, or with a raw value outside that candidate's range
- **THEN** the sender SHALL raise and send nothing.

#### Scenario: 2.3
- **WHEN** a read is requested for a block outside the profile's poll plan
- **THEN** the sender SHALL raise and send nothing.

#### Scenario: 2.4
- **WHEN** requests are sent
- **THEN** they SHALL go one at a time, at least the board's minimum gap apart, with at least 1 s of quiet after a failed request, and none SHALL be retried; library retries and reconnection SHALL be off.

### Requirement: Test sequence (W3)
For each candidate in turn, the program SHALL record the original value, apply each test value, verify it and restore the original.

#### Scenario: 3.1
- **WHEN** a candidate is tested
- **THEN** the program SHALL read the covering block, write a test value, read the block straight away, wait the settle time, read it again, and record all three reads in full (every register of the block, not only the target).

#### Scenario: 3.2
- **WHEN** a test value is chosen
- **THEN** for `operating_mode`, `power_mode` and each setpoint it SHALL be every raw value from the register's minimum to its maximum in steps of its raw step, other than the original, in ascending order; for `power`, the opposite of the original. Each SHALL be valid for `codec.to_raw`.

#### Scenario: 3.3
- **WHEN** both read-backs equal the written raw value
- **THEN** that value SHALL be recorded as `confirmed`; if either differs, `mismatch` with both raw values; if the pump answers the write with an exception, `refused` with the code; if a request fails, `failed` with the reason.

#### Scenario: 3.4
- **WHEN** any register other than the target changes between the first read and a read-back of the same block
- **THEN** the change SHALL be recorded as a side effect, with old and new raw values, without failing the test.

#### Scenario: 3.5
- **WHEN** the first read of a candidate's block fails
- **THEN** that candidate SHALL be skipped with nothing written, and the run SHALL continue.

#### Scenario: 3.6
- **WHEN** the original value read is outside the register's range in the map
- **THEN** that candidate SHALL be skipped with nothing written, and the report SHALL show the raw value.

#### Scenario: 3.7
- **WHEN** `power` and at least one other candidate are in the run
- **THEN** if power is off it SHALL be switched on first (its test write); only if that is confirmed SHALL the others be tested and restored while it runs, and power SHALL be restored (switched off) last; if power is on, the others SHALL be tested first and power last. The report SHALL keep the order the keys were given in.

### Requirement: Restore guarantee (W4)
Every register the program changed SHALL be written back to its original raw value before the program exits.

#### Scenario: 4.1
- **WHEN** a candidate's tests finish, whatever their results
- **THEN** the program SHALL write the original value once and confirm it by read-back before moving to the next candidate; if the first read-back differs, it SHALL read once more after the settle time before deciding.

#### Scenario: 4.2
- **WHEN** the run is interrupted (Ctrl-C or SIGTERM) or the run aborts after a test write
- **THEN** no further test write SHALL be sent, and the program SHALL try to restore every changed register once, in reverse order of change.

#### Scenario: 4.3
- **WHEN** a restore is not confirmed
- **THEN** the report SHALL list the register, its original value and the last value read, as a manual action. The program SHALL exit with status 3, and SHALL NOT retry the restore in a loop.

#### Scenario: 4.4
- **WHEN** the connection is lost after a test write
- **THEN** the program SHALL make one new connection and try the restore; if that fails, it SHALL exit with status 3 and the manual action list.

#### Scenario: 4.5
- **WHEN** the target is confirmed restored but another register of its block still differs from the first read
- **THEN** that register SHALL be listed as a manual action with its original and current raw values, no further candidate SHALL be tested, and the program SHALL exit with status 3.

#### Scenario: 4.6
- **WHEN** an exception the sender does not classify is raised during a candidate
- **THEN** no further test write SHALL be sent, the changed registers SHALL be restored as in 4.2, the error SHALL be in the report and transcript, and an error after connecting that escapes the run SHALL exit with status 3 and a warning that writes may not be restored.

#### Scenario: 4.7
- **WHEN** the connection is lost during the restore itself (its write or its read-back), and the restore write was not refused
- **THEN** the program SHALL use its one reconnect only to re-read the register; it SHALL NOT write the restore again. If the re-read shows the original it SHALL be confirmed, with the first write's outcome in the report; otherwise it SHALL be a manual action. A refused restore SHALL be a manual action without a reconnect.

### Requirement: Stopping on trouble (W5)
The program SHALL stop testing after two failed requests in a row, or a lost connection, and then restore as in W4.

#### Scenario: 5.1
- **WHEN** two requests in a row fail with no reply, a gateway exception or a wrong length
- **THEN** no further test write SHALL be sent and the restore SHALL run.

#### Scenario: 5.2
- **WHEN** the pump refuses a write with a Modbus exception
- **THEN** it SHALL count as an answer, not a failure, and the next test value SHALL still be tried.

### Requirement: Confirmation (W6)
The program SHALL require explicit confirmation before it opens a connection.

#### Scenario: 6.1
- **WHEN** the program starts
- **THEN** it SHALL print the preconditions of the probe, the board with its verification status, the keys and test values it will write and the settle time, and SHALL require the maintainer to type `write` exactly; any other answer, including end of input, SHALL exit with status 2 with nothing sent.

#### Scenario: 6.2
- **WHEN** standard input is not interactive
- **THEN** the program SHALL exit with status 2. There SHALL be no flag that skips this prompt.

#### Scenario: 6.3
- **WHEN** the confirmation is printed
- **THEN** it SHALL state the number of test writes and an estimate of the run time (settle time plus spacing per value).

#### Scenario: 6.4
- **WHEN** `power` is in the run
- **THEN** it SHALL be tested in whichever direction is the opposite of the original, with no extra confirmation (maintainer decision 2026-12-03).

#### Scenario: 6.5
- **WHEN** `power` is not in the run
- **THEN** the prompt SHALL say that writes only take while the pump is running.

### Requirement: Report and transcript (W7)
The program SHALL print a report and MAY save a JSON transcript that is enough to decide verification without rerunning.

#### Scenario: 7.1
- **WHEN** the run ends
- **THEN** the report SHALL list per candidate: table and address, original value (raw and decoded), each test value with its result and read-backs, side effects and restore result, followed by a summary line per candidate (`all confirmed`, `partly confirmed`, `not confirmed`, `skipped`).

#### Scenario: 7.2
- **WHEN** `--output PATH` is given
- **THEN** the transcript SHALL hold the program version, board, unit id, framing, settle time, UTC start time, every request in order with its function code, address, count or value, outcome and raw reply values, and the per-candidate results, and SHALL NOT hold the gateway host. An existing file SHALL NOT be replaced unless `--overwrite` is given.

### Requirement: Exit status (W8)
The exit status SHALL tell the maintainer whether the pump is as it was found.

#### Scenario: 8.1
- **WHEN** every test value is confirmed and every restore is confirmed
- **THEN** the status SHALL be 0.

#### Scenario: 8.2
- **WHEN** every restore is confirmed but some test value is not confirmed or a candidate was skipped
- **THEN** the status SHALL be 1.

#### Scenario: 8.3
- **WHEN** nothing was sent (invalid arguments, declined confirmation, failed connection, existing output path)
- **THEN** the status SHALL be 2.

#### Scenario: 8.4
- **WHEN** any restore is not confirmed
- **THEN** the status SHALL be 3, taking precedence over 1 and 130.

#### Scenario: 8.5
- **WHEN** the run was interrupted and every restore is confirmed
- **THEN** the status SHALL be 130.
