## Why

Home Assistant shows MQTT select options, climate preset modes and enum states exactly as published, with no translation. So `super_silence` appears in the UI as written. Some entity names also carry board codes such as `(AIN1)` and `DIN1`. The maintainer asked on 2026-12-03 for every mode and string to be human-readable.

This change cannot reach the pump. It changes discovery and state strings, and which command payloads are accepted, but it adds no new kind of write.

## What Changes

- **Labels:** select options, climate presets and enum sensor states use the profile's value name with its first letter capitalised: `Smart`, `Silence`, `Super silence`, `Turbo`, `Auto`, `Heating`, `Cooling`. Commands accept these labels, and nothing else.
- **Fault sensor:** when clear, it shows `No fault` instead of `none`. `None` is not used, because Home Assistant reads that payload as "unknown".
- **Profile verification:** `Verified` and `Unverified`.
- **Entity names:** the `(AINx)` suffixes are dropped. `Digital input DIN1` becomes `Digital input 1`, and `Output OUT1` becomes `Output 1`. Entity IDs (`default_entity_id`) and unique IDs are unchanged, so history is kept.
- Unchanged: the climate hvac modes and the binary sensors' `ON`/`OFF`, which Home Assistant translates itself.
- This replaces the "enum options are slugs" decision in `docs/domain-conventions.md`.

## Capabilities

### Modified Capabilities
- `mqtt-publishing`: P6 (enumerated states). The `mqtt-controls` change in flight (K2.2) is updated in place to say "labels".

## Out of Scope

- Translations into other languages.
- Board register names in `docs/boards/`. They keep their codes.
