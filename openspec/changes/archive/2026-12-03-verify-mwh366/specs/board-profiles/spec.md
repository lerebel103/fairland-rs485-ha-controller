## MODIFIED Requirements

### Requirement: Writes are gated on verification (B3)
The system SHALL permit a write only to a register on the intended allowlist of a profile that is marked verified.

#### Scenario: 3.1
- **WHEN** a profile is marked unverified
- **THEN** it SHALL report every register as not writable, and encoding a value for any register SHALL raise a permission error.

#### Scenario: 3.2
- **WHEN** a profile is marked verified
- **THEN** it SHALL report as writable exactly the registers on its intended allowlist, and encoding a value for any other register SHALL raise a permission error.

#### Scenario: 3.3
- **WHEN** the shipped profiles are loaded
- **THEN** `mwh366` SHALL be marked verified (reference unit TiLAB AXCR21V, 2026-12-03) and `mwh298` SHALL be marked unverified.

#### Scenario: 3.4
- **WHEN** a value is encoded for a writable register
- **THEN** a value outside the register's raw range, off its raw step or finer than its resolution SHALL raise a value error.

### Requirement: MWH366 profile (B4)
The `mwh366` profile SHALL describe the MWH366 / MWH367 / MWH381 family from its vendor protocol header and from the MWH298 register map, which the reference unit was observed to serve and to take writes on.

#### Scenario: 4.1
- **WHEN** the `mwh366` profile is loaded
- **THEN** its read rules SHALL be: 48 bits per coil or discrete input read, first address 0 or 48; at most 8 holding or input registers per read, any count from 1 to 8, any first address; at least 60 ms between requests.

#### Scenario: 4.2
- **WHEN** the `mwh366` profile is loaded
- **THEN** its default unit id SHALL be 1 and its unit id range 1 to 16.

#### Scenario: 4.3
- **WHEN** the `mwh366` profile is loaded
- **THEN** holding register 1 SHALL be `power_mode`, with the `mwh298` raw range and value names (0 smart, 1 silence, 2 super silence, 3 turbo), as observed on the reference unit, where smart read 0 and silence read 1.

#### Scenario: 4.4
- **WHEN** the `mwh366` profile is loaded
- **THEN** its intended allowlist SHALL be exactly `power`, `operating_mode`, `power_mode`, `target_temp_auto`, `target_temp_heating` and `target_temp_cooling`, and holding register 200 (slave number), compulsory defrost, restore factory values and every service parameter SHALL NOT be on it.

#### Scenario: 4.5
- **WHEN** the `mwh366` profile is loaded
- **THEN** its probe plan SHALL be, in order: coils 0 (48); discrete inputs 0 and 48 (48 each); holding registers 0, 3, 6, 9, 12, 15, 18, 21, 24, 27, 30 and 200 (3 each); input registers 0, 3, 6, 9, 12, 15, 18, 21, 24, 27 and 30 (3 each); and its extended plan SHALL be empty.

#### Scenario: 4.6
- **WHEN** the `mwh366` profile is loaded
- **THEN** it SHALL contain every `mwh298` register at the same table and address, with the same codec and raw range, plus `unit_id` (holding 200), `supply_voltage` (input 30) and `compressor_restart_delay` (input 31); its operating-mode names, setpoint mapping and fault table SHALL be those of `mwh298`; and no register outside its intended allowlist SHALL be marked app-writable.
