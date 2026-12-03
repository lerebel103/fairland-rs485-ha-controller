## MODIFIED Requirements

### Requirement: Enumerated states (P6)
States with a defined set of values SHALL be `enum` sensors whose options come from the selected board profile, never free-form text. Every option and entity name SHALL read as plain text in Home Assistant, because MQTT entities' options and names are shown exactly as published.

#### Scenario: 6.1
- **WHEN** the operating mode, power mode and active fault sensors are discovered
- **THEN** each SHALL declare `device_class: enum` and an `options` list built from the selected board profile's value names and, for faults, `No fault` plus the profile's fault codes exactly as displayed (for example `E3`).

#### Scenario: 6.2
- **WHEN** a mode value is published
- **THEN** the payload SHALL be exactly one of the declared options: the profile's value name with its first letter capitalised and no underscores (for example `Super silence`).

#### Scenario: 6.3
- **WHEN** a raw value has no name in the profile
- **THEN** the app SHALL publish nothing for that entity, count one decode error, and log it through the throttle.

#### Scenario: 6.4
- **WHEN** more than one fault bit is set
- **THEN** the fault sensor SHALL show the code at the lowest address exactly as the pump's display writes it (for example `E3`, `Eb`), and its JSON attributes topic SHALL list every active code with its kind (failure or protection) and description.

#### Scenario: 6.5
- **WHEN** no fault bit is set
- **THEN** the fault sensor and the fault description sensor SHALL both show `No fault` (`None` would read as unknown in Home Assistant).

#### Scenario: 6.6
- **WHEN** at least one fault bit is set
- **THEN** a binary sensor with `device_class: problem` SHALL be `ON`, otherwise `OFF`.

#### Scenario: 6.7
- **WHEN** one or more fault bits are set
- **THEN** the fault description sensor SHALL show the profile's short name (one or two words, for example `no flow`) of every active fault, lowest address first, joined with `, `. The text SHALL NOT exceed 255 characters, Home Assistant's state limit: when the full list is longer it SHALL show as many whole names as fit followed by `, +N more`, and the attributes topic SHALL still list every active fault.

#### Scenario: 6.8
- **WHEN** any entity is discovered
- **THEN** its name SHALL contain no register or board codes such as `(AIN1)`, `DIN1` or `OUT1`, and no underscores; the profile verification sensor's options SHALL be `Verified` and `Unverified`.

#### Scenario: 6.9
- **WHEN** the climate entity is discovered
- **THEN** its hvac modes SHALL stay Home Assistant's own values (`off`, `auto`, `heat`, `cool`), which Home Assistant translates, and its preset modes SHALL be the same labels as the power-mode options.
