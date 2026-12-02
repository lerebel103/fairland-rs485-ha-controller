# log-throttling Specification

## Purpose

Keeps the log readable during sustained failures: a repeating condition produces its first occurrence, a periodic summary with a count, and one line when it clears. A reference such as "Scenario 2.1" means scenario 2.1 of requirement L2.

## Requirements

### Requirement: First occurrence and suppression (L1)

A repeating condition SHALL be logged on its first occurrence and suppressed for a window afterwards.

#### Scenario: 1.1
- **WHEN** a condition is reported for the first time
- **THEN** one line SHALL be logged at the level requested.

#### Scenario: 1.2
- **WHEN** the same condition is reported again within the window (default 60 seconds)
- **THEN** nothing SHALL be logged and the repeat SHALL be counted.

#### Scenario: 1.3
- **WHEN** the condition is reported after the window has passed
- **THEN** one line SHALL be logged that states how many repeats were suppressed, and the count SHALL restart.

### Requirement: Recovery (L2)

Recovery SHALL be logged once, and only for conditions that were logged.

#### Scenario: 2.1
- **WHEN** a condition that has been logged is cleared
- **THEN** one `info` line SHALL state that it cleared and how many repeats were suppressed since the last line.

#### Scenario: 2.2
- **WHEN** a condition that was never logged, or was already cleared, is cleared
- **THEN** nothing SHALL be logged.

#### Scenario: 2.3
- **WHEN** a condition recurs after being cleared
- **THEN** it SHALL be logged as a first occurrence.

### Requirement: Independence and bounded memory (L3)

Conditions SHALL be tracked independently by a fixed key, and the number of keys SHALL be bounded.

#### Scenario: 3.1
- **WHEN** two different keys are reported alternately
- **THEN** each SHALL follow its own window and count.

#### Scenario: 3.2
- **WHEN** the throttle is used anywhere in the app
- **THEN** keys SHALL be string constants naming the condition, never built from payloads, addresses or exception text.

### Requirement: Bounded output during an outage (L4)

A sustained failure SHALL produce a bounded number of lines per condition.

#### Scenario: 4.1
- **WHEN** the gateway is unreachable for one hour with a poll every second
- **THEN** at most 61 lines SHALL be logged for the read-failure condition and one for its recovery.

#### Scenario: 4.2
- **WHEN** the broker is unreachable for one hour with reconnects at the capped backoff
- **THEN** at most 61 lines SHALL be logged for the connection condition and at most 61 for the retry message.

#### Scenario: 4.3
- **WHEN** one thousand invalid commands arrive in one minute
- **THEN** at most 2 lines SHALL be logged for that condition.

### Requirement: Coverage of recurring paths (L5)

Every error or warning that can repeat while a condition persists SHALL go through the throttle.

#### Scenario: 5.1
- **WHEN** the recurring paths are listed (MQTT connect, MQTT publish, MQTT retry delay, gateway read failure, gateway reconnect, decode error, unnamed raw value, invalid or stale command, persistence failure, missing settings)
- **THEN** each SHALL log through the throttle, and a test SHALL fail if one logs directly at `warning` or above in a loop.

### Requirement: Safe messages (L6)

Logged values taken from outside the app SHALL be bounded and escaped.

#### Scenario: 6.1
- **WHEN** a payload or exception text is logged
- **THEN** it SHALL be truncated to 64 characters and have control characters escaped, so a payload cannot forge a log line.

#### Scenario: 6.2
- **WHEN** any line is logged
- **THEN** it SHALL NOT contain the broker password.
