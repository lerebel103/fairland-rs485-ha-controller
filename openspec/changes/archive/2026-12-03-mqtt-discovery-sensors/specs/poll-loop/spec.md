# Spec Delta
## MODIFIED Requirements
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
