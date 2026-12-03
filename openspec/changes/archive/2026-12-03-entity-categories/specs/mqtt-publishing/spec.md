## MODIFIED Requirements

### Requirement: Entity set (P8)
The app SHALL expose every register the board profile defines as readable and confirmed, and SHALL hide unconfirmed ones by default. Only the entities a user watches day to day SHALL be standard; everything else SHALL be a diagnostic, and no sensor SHALL repeat a control.

#### Scenario: 8.1
- **WHEN** the entities are built from the `mwh366` profile
- **THEN** they SHALL include the water inlet, outlet, ambient, exhaust, evaporator coil, suction, exchanger coil and cooling plate temperatures, compressor speed, target frequency, frequency and current, PFC voltage, expansion valve opening and fan speed, and the supply voltage (disabled by default under Scenario 8.3).

#### Scenario: 8.2
- **WHEN** the entities are built
- **THEN** no pump sensor SHALL define a `command_topic`, and the three target temperatures, operating mode, power mode and power SHALL be read-only sensors only when the profile has no control for them.

#### Scenario: 8.3
- **WHEN** a register's evidence is `community` or the register is a DIN or OUT bit
- **THEN** its entity SHALL set `enabled_by_default: false`, except the standard sensors of Scenario 8.6, which SHALL always be enabled.

#### Scenario: 8.4
- **WHEN** a register has `zero_means_unsupported` and reads 0
- **THEN** the app SHALL publish nothing for it.

#### Scenario: 8.5
- **WHEN** the board profile is changed
- **THEN** the entity set SHALL change with it and SHALL be derived from the profile, with no register key written twice in the entity catalogue.

#### Scenario: 8.6
- **WHEN** the entities are built
- **THEN** exactly these pump entities SHALL have no entity category: inlet, outlet and ambient temperature, compressor current, estimated compressor power, running, defrosting, fault, fault description and fault active, plus the duplicates of Scenario 8.7 when they are kept. Every other register entity SHALL have `entity_category: diagnostic`.

#### Scenario: 8.7
- **WHEN** the profile allows a write to `power`, `operating_mode`, `power_mode` or a setpoint (so a control exists for it)
- **THEN** the sensor or binary sensor for that register SHALL NOT be built, and its retained discovery topic SHALL be cleared with an empty payload whenever discovery is published.
