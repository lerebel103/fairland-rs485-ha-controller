## MODIFIED Requirements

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
