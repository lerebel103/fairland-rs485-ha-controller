# mqtt-publishing Specification

## Purpose

Publishes the heat pump to Home Assistant over MQTT discovery as one device with read-only entities that follow Home Assistant's schema, availability and retention rules, and exposes the app's own health as diagnostic entities. A reference such as "Scenario 4.2" means scenario 4.2 of requirement P4.

## Requirements

### Requirement: Broker connection and availability (P1)

The app SHALL keep one MQTT session to the configured broker, mark itself online only while connected, and mark itself offline through a retained last will if it disappears.

#### Scenario: 1.1
- **WHEN** the app connects to the broker
- **THEN** the connection SHALL register a last will of `offline` on the app availability topic, retained, at QoS 1.

#### Scenario: 1.2
- **WHEN** the connection is established and discovery and settings state have been published
- **THEN** the app SHALL publish `online` retained on the app availability topic, and not before. If no poll pass has been seen yet, it SHALL first publish `offline` retained on the pump availability topic, so an `online` left by an earlier run cannot make stale pump states look current.

#### Scenario: 1.3
- **WHEN** the connection to the broker is lost or cannot be made
- **THEN** the app SHALL retry with exponential backoff capped at 60 seconds and SHALL keep polling the pump.

#### Scenario: 1.4
- **WHEN** the app shuts down cleanly
- **THEN** it SHALL publish `offline` retained on the app availability topic and SHALL NOT clear any discovery payload.

#### Scenario: 1.5
- **WHEN** the broker host, port or credentials are missing or invalid in the configuration
- **THEN** the app SHALL exit with a message naming the setting, without attempting a connection.

### Requirement: Discovery payloads (P2)

The app SHALL publish one retained discovery payload per entity, all attached to the same device.

#### Scenario: 2.1
- **WHEN** discovery is published
- **THEN** every payload SHALL be retained, carry a `unique_id` that is stable across restarts, a `default_entity_id`, an `origin` block naming the app and its version, and the same `device` block (identifiers, name, manufacturer, model, software version).

#### Scenario: 2.2
- **WHEN** discovery is published
- **THEN** no payload SHALL contain `object_id`.

#### Scenario: 2.3
- **WHEN** Home Assistant publishes `online` on `homeassistant/status`
- **THEN** the app SHALL republish all discovery payloads and the current retained and cached state, once per birth message.

#### Scenario: 2.4
- **WHEN** Home Assistant publishes anything other than `online` on `homeassistant/status`
- **THEN** the app SHALL NOT republish.

#### Scenario: 2.5
- **WHEN** the poll interval setting changes
- **THEN** the app SHALL republish the discovery payloads whose `expire_after` depends on it.

### Requirement: Retention policy (P3)

Retained messages SHALL be limited to discovery, availability and settings state, so that a restart of any component never replays a stale reading.

#### Scenario: 3.1
- **WHEN** sensor, binary sensor or diagnostic state is published
- **THEN** the message SHALL NOT be retained.

#### Scenario: 3.2
- **WHEN** the state of a settings entity is published
- **THEN** the message SHALL be retained.

#### Scenario: 3.3
- **WHEN** an availability message is published
- **THEN** the message SHALL be retained.

### Requirement: Pump availability (P4)

Entities describing the pump SHALL be unavailable in Home Assistant while the pump cannot be read, and the app SHALL never present a stale value as current.

#### Scenario: 4.1
- **WHEN** pump entities are discovered
- **THEN** each SHALL list both the app availability topic and the pump availability topic, with availability mode `all`.

#### Scenario: 4.2
- **WHEN** three consecutive poll passes yield no successful block
- **THEN** the app SHALL publish `offline` retained on the pump availability topic.

#### Scenario: 4.3
- **WHEN** a poll pass yields at least one successful block while the pump is offline
- **THEN** the app SHALL publish `online` retained on the pump availability topic.

#### Scenario: 4.4
- **WHEN** a value could not be decoded or was not read in a pass
- **THEN** the app SHALL publish nothing for that entity in that pass and SHALL NOT publish the strings `unavailable`, `unknown`, `None` or an empty payload as state.

#### Scenario: 4.5
- **WHEN** pump sensors and pump binary sensors are discovered
- **THEN** each SHALL set `expire_after` to 10 times the poll interval in seconds, so that a silent gap, or a block that stops answering while others succeed, makes it unavailable instead of leaving a stale on/off state.

#### Scenario: 4.6
- **WHEN** diagnostic entities are discovered
- **THEN** they SHALL list only the app availability topic, so they stay available while the pump is not.

### Requirement: Sensor schemas (P5)

Every numeric sensor SHALL declare its unit, `state_class` and, where Home Assistant defines one, its `device_class`.

#### Scenario: 5.1
- **WHEN** a temperature, current, voltage, frequency or percentage sensor is discovered
- **THEN** it SHALL declare `state_class: measurement`, the unit `°C`, `A`, `V`, `Hz` or `%` respectively, and the matching `device_class` (`temperature`, `current`, `voltage`, `frequency`), none for the percentage.

#### Scenario: 5.2
- **WHEN** the fan speed sensor is discovered
- **THEN** it SHALL declare the unit `RPM`, `state_class: measurement` and no `device_class`.

#### Scenario: 5.3
- **WHEN** the compressor power sensor is discovered
- **THEN** its name SHALL contain `estimated`, it SHALL declare `device_class: apparent_power`, unit `VA` and `state_class: measurement`, and its value SHALL be compressor current times PFC voltage.

#### Scenario: 5.4
- **WHEN** any entity is discovered
- **THEN** no numeric sensor SHALL omit its unit where the register table defines one, and no sensor SHALL use `state_class: total` or `total_increasing` except the error counters.

#### Scenario: 5.5
- **WHEN** a numeric value is published
- **THEN** it SHALL be a decimal number in the unit declared, rounded to the register's resolution, with no unit text.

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

### Requirement: Binary sensors (P7)

Two-state values SHALL be binary sensors with `ON` and `OFF` payloads.

#### Scenario: 7.1
- **WHEN** power, running, defrosting and compressor demand are discovered
- **THEN** each SHALL be a `binary_sensor`; power SHALL use `device_class: power`, running SHALL use `device_class: running`, and defrosting and compressor demand SHALL declare no device class.

#### Scenario: 7.2
- **WHEN** a binary value is published
- **THEN** the payload SHALL be exactly `ON` or `OFF`.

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

### Requirement: No pump control (P10)
This capability SHALL NOT send Modbus requests itself. The only path to the pump SHALL be `CommandPort.enqueue_all`, which feeds the poll loop's queue and the client's allowlist and verification checks.

#### Scenario: 10.1
- **WHEN** any message arrives on a topic the app subscribes to, and the command port is a fake that records its calls
- **THEN** no Modbus request SHALL result, and the only recorded calls SHALL be `enqueue_all` of keys that `profile.may_write` accepts, with a value that passed validation.

#### Scenario: 10.2
- **WHEN** the module's imports are inspected
- **THEN** it SHALL NOT import the Modbus codec's encode or write functions, `pymodbus`, or the client.

### Requirement: Publishing failures (P11)

A failed publish SHALL never stop polling or crash the app.

#### Scenario: 11.1
- **WHEN** a publish fails with an MQTT error
- **THEN** the session SHALL be treated as lost and the reconnect behaviour of Scenario 1.3 SHALL apply.

#### Scenario: 11.2
- **WHEN** snapshots arrive while the broker is unreachable
- **THEN** only the most recent snapshot SHALL be kept for publishing, and memory use SHALL stay bounded.

#### Scenario: 11.3
- **WHEN** the session is restored
- **THEN** the app SHALL publish discovery, settings state and the latest snapshot before marking itself online.
