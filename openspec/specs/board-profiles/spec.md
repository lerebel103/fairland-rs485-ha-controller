# board-profiles Specification

## Purpose

Describe each supported heat pump control board (registers, read shapes, write allowlist and verification status) as a profile the rest of the app selects by key.

## Requirements

### Requirement: Profile registry (B1)
The system SHALL hold one profile per supported board family and select one by key.

#### Scenario: 1.1
- **WHEN** the registry is listed
- **THEN** it SHALL contain exactly the keys `mwh366` and `mwh298`.

#### Scenario: 1.2
- **WHEN** no board is specified
- **THEN** the default SHALL be `mwh366`.

#### Scenario: 1.3
- **WHEN** a profile is requested by a key that is not in the registry
- **THEN** the system SHALL raise an error whose message lists the known keys.

### Requirement: Profile integrity (B2)
A profile SHALL be rejected at construction when it is internally inconsistent, so that a faulty profile cannot be imported.

#### Scenario: 2.1
- **WHEN** two registers in a profile share a key, or share a table and address
- **THEN** constructing the profile SHALL fail.

#### Scenario: 2.2
- **WHEN** a block in the profile's probe plan does not satisfy the profile's read rules (bit count, bit first address, register count, register first address)
- **THEN** constructing the profile SHALL fail.

#### Scenario: 2.3
- **WHEN** a block in the profile's extended probe plan has a count that the read rules do not allow
- **THEN** constructing the profile SHALL fail. Its first address is exempt from the first-address rule.

#### Scenario: 2.4
- **WHEN** a value-name table, a setpoint mapping, a text field or a raw field refers to a register key or address range that the profile cannot resolve
- **THEN** constructing the profile SHALL fail.

#### Scenario: 2.5
- **WHEN** the default unit id lies outside the profile's unit id range
- **THEN** constructing the profile SHALL fail.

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

### Requirement: MWH298 profile (B5)
The `mwh298` profile SHALL carry the previous register map for the MWH216 / MWH298 family without change of content.

#### Scenario: 5.1
- **WHEN** the `mwh298` profile is loaded
- **THEN** its intended allowlist SHALL be exactly `power`, `operating_mode`, `power_mode`, `target_temp_auto`, `target_temp_heating` and `target_temp_cooling`.

#### Scenario: 5.2
- **WHEN** the `mwh298` profile is loaded
- **THEN** its read rules SHALL be: 48 bits per coil or discrete input read, first address 0 or 48; exactly 3 holding or input registers per read; holding first addresses 0, 3, 6, 9, 12, 15, 18; input first addresses 0, 3, 6, 9, 12; at least 60 ms between requests.

#### Scenario: 5.3
- **WHEN** the `mwh298` profile is loaded
- **THEN** its extended probe plan SHALL be holding register 24 and input registers 15, 18, 21, 24, 27 and 30, 3 registers each.

#### Scenario: 5.4
- **WHEN** the `mwh298` profile is loaded
- **THEN** `power_mode` value names SHALL be 0 smart, 1 silence, 2 super silence, 3 turbo, and its fault table SHALL be the 36 codes at discrete inputs 48 to 91 of the previous map.

### Requirement: Generated board documentation (B6)
The system SHALL keep one generated register page per profile and detect when a page is out of date.

#### Scenario: 6.1
- **WHEN** the documentation is rendered
- **THEN** every profile SHALL have a page at `docs/boards/<key>.md` whose generated blocks list its read rules, registers by table, value names and faults.

#### Scenario: 6.2
- **WHEN** a generated block differs from what the profile would render
- **THEN** the documentation check SHALL fail and name the stale page.

### Requirement: Poll plan (B7)
A profile SHALL define `poll_blocks`, the ordered blocks the controller reads each cycle.

#### Scenario: 7.1
- **WHEN** a block in `poll_blocks` does not satisfy the profile's read rules (count and first address)
- **THEN** constructing the profile SHALL fail.

#### Scenario: 7.2
- **WHEN** a register's table and address are not covered by any `poll_blocks` entry and the register is not marked `poll=False`
- **THEN** constructing the profile SHALL fail. Registers the unit is known not to serve are marked `poll=False`.

#### Scenario: 7.3
- **WHEN** the profile has an intended writable register
- **THEN** that register SHALL be covered by `poll_blocks`, so a write can be read back.

#### Scenario: 7.4
- **WHEN** the board pages are rendered
- **THEN** the read-rules table SHALL list the poll plan, and a stale page SHALL fail the documentation test.
