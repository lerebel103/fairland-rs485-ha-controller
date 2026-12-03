## MODIFIED Requirements

### Requirement: Diagnostic entities (P9)
The app SHALL publish its own health as entities with `entity_category: diagnostic`.

#### Scenario: 9.1
- **WHEN** diagnostics are discovered
- **THEN** they SHALL include: gateway link (`binary_sensor`, `device_class: connectivity`), last successful poll (`sensor`, `device_class: timestamp`), poll duration (`device_class: duration`, unit `s`, `state_class: measurement`), consecutive failed passes (`state_class: measurement`), total read failures and total decode errors (`state_class: total_increasing`), board profile key, and profile verification status (`enum`: `Verified`, `Unverified`). The app version SHALL NOT be a separate entity; it is the device's software version (Scenario 9.4).

#### Scenario: 9.2
- **WHEN** a poll pass completes
- **THEN** the app SHALL publish the pass's outcome counters, duration and, when at least one block succeeded, the UTC timestamp in ISO 8601 form.

#### Scenario: 9.3
- **WHEN** the app starts
- **THEN** the counters SHALL start at 0 and SHALL NOT be retained.

#### Scenario: 9.4
- **WHEN** the device block is built
- **THEN** its manufacturer SHALL be `LeRebel103`, the author of this software; its model SHALL carry the board profile's label and its software version the app version; and no pump firmware or model value SHALL be invented. The `origin` block SHALL name the app, its version and the project's support URL.

#### Scenario: 9.5
- **WHEN** discovery is published
- **THEN** the retained discovery of an entity an earlier version published and this one does not (the app version sensor) SHALL be cleared with an empty payload.
