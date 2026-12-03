## ADDED Requirements

### Requirement: Read-back published straight away (K8)
The value the pump reports after a write SHALL reach Home Assistant without waiting for the next poll.

#### Scenario: 8.1
- **WHEN** a write ends `confirmed` or `mismatch`
- **THEN** the read-back value SHALL be decoded and published on that register's state topics (sensor, control and, where it applies, climate) within the same pass of the bridge, and the control handler SHALL use it for the next command.

#### Scenario: 8.2
- **WHEN** a write ends `failed`, or raises
- **THEN** nothing SHALL be published for it, and the state SHALL stay at the last value read.

#### Scenario: 8.3
- **WHEN** a read-back is published
- **THEN** pump availability, the consecutive-failure count, the last-poll timestamp, the poll duration and the read counters SHALL NOT change because of it.

#### Scenario: 8.4
- **WHEN** a read-back arrives before the bridge has published any poll
- **THEN** it SHALL be ignored.

#### Scenario: 8.5
- **WHEN** a write to turbo is acknowledged and reads back smart
- **THEN** Home Assistant SHALL show smart at once.
