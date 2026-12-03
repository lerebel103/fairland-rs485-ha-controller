## MODIFIED Requirements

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
