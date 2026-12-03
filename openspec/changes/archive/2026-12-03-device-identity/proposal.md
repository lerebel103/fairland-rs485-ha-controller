## Why

The maintainer's review on 2026-12-03 raised three points:
- The app version does not need its own diagnostic sensor, because the device page already shows it as the software version.
- The device named Fairland as its manufacturer, but this software is the maintainer's (LeRebel103). Fairland built the pump; the model carries the board.
- Local Docker builds reported version `dev`, because `docker compose` passed no version.

This change cannot reach the pump.

## What Changes

- Remove the `diag_app_version` sensor, and clear its retained discovery (new P9.5).
- Device `manufacturer` becomes `LeRebel103`, and `origin` gains `support_url`, the GitHub repository.
- The startup log reads `Fairland RS485 HA controller version <v>`.
- `docker-compose.yml` passes the `VERSION` build argument, and `make up` sets it from `git describe` and rebuilds. A local image now carries the tag version, as CI images already do.

## Capabilities

### Modified Capabilities
- `mqtt-publishing`: P9 (diagnostic entities, device block).

## Out of Scope

- The version number and tag. That is the release (`release/v0.1.0`), which follows the `release` skill.
