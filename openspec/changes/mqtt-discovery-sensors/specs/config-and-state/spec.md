# Spec Delta
## Purpose
Holds the controller settings that can be changed at runtime and persisted, starting with the poll interval, so Home Assistant and `config.yaml` agree on one value and range.
## ADDED Requirements
### Requirement: Poll interval (P1)
The poll interval SHALL be an integer number of seconds from 1 to 30, and SHALL default to 5 when the config does not set it.
#### Scenario: 1.1
- **WHEN** the config does not set `poll_interval_s`
- **THEN** the system SHALL use 5 seconds.
#### Scenario: 1.2
- **WHEN** the config or a runtime update sets `poll_interval_s` to a value that is not an integer from 1 to 30, or to a boolean
- **THEN** the system SHALL raise a `ConfigError` naming `poll_interval_s`.
#### Scenario: 1.3
- **WHEN** `poll_interval_s` is updated at runtime with a valid value
- **THEN** the system SHALL apply it to the current config and SHALL persist it to `config.yaml`.
### Requirement: Device id (P2)
The config MAY set `device_id`, the name that identifies this heat pump in MQTT topics and Home Assistant ids. It SHALL be 1 to 32 characters of `a-z`, `0-9` and `_`, and SHALL default to `pool_heat_pump`.
#### Scenario: 2.1
- **WHEN** the config does not set `device_id`
- **THEN** the system SHALL use `pool_heat_pump`.
#### Scenario: 2.2
- **WHEN** `device_id` is empty, longer than 32 characters, not text, or contains a character outside `a-z`, `0-9` and `_`
- **THEN** the system SHALL raise a `ConfigError` naming `device_id`.
