# Fairland RS485 HA Controller

[![Docker Hub](https://img.shields.io/docker/v/lerebel103/fairland-rs485-ha-controller?sort=semver&label=Docker%20Hub)](https://hub.docker.com/r/lerebel103/fairland-rs485-ha-controller) [![Release](https://img.shields.io/github/v/release/lerebel103/fairland-rs485-ha-controller)](https://github.com/lerebel103/fairland-rs485-ha-controller/releases)

A local bridge between Fairland-built pool heat pumps and Home Assistant. It reads and controls the pump over the RS485 Modbus port on its control board and publishes it to Home Assistant through MQTT discovery. No cloud and no Tuya account.

**Status: scaffold.** The register map, tooling and spec process are in place. The controller itself is not implemented yet; see the [roadmap](docs/roadmap.md).

## How it connects

```
Home Assistant <--MQTT--> controller (Docker) <--Modbus TCP--> RS485 gateway <--RS485--> heat pump
```

Fairland control boards are Modbus RTU slaves on the 4-pin header the WiFi module plugs into. An RS485-to-Ethernet gateway takes the WiFi module's place.

## Supported heat pumps

Fairland builds pool heat pumps that are sold under its own name and under many other brands. Their control boards fall into at least two Modbus protocol families, and this project treats each family as a board profile.

| Board family | Example models | Status |
|---|---|---|
| MWH366 / MWH367 / MWH381 | TiLAB TurboSilence AXCR21V (reference unit, MWH366-V9); likely the rest of the AXCR series | Target. Register map verified on the reference unit (reads and writes, 2026-12-03); see [docs/hardware/mwh366-v9.md](docs/hardware/mwh366-v9.md) |
| MWH216 / MWH298 | Fairland InverX (IXR / IXCR), Inverter Plus (IPHCR), Pool Systems IPS Pro | Map taken from the vendor table and community projects; not tested by this project |

To find your family, read the model printed on the main control board. Reports from other models are welcome, and a new family is added as a new profile.

## Hardware

- **Heat pump**: one of the models above.
- **Gateway**: an RS485 gateway, serial 9600 8N1, either in Modbus TCP to RTU mode or transparent (then pass `--framing rtu` to the probe and set `framing: RTU_OVER_TCP` in the config). The reference setup uses a transparent bridge on port 502.
- **Wiring**: the header is labelled `B A G +12V`. Connect A and B to the gateway and unplug the stock WiFi module, because the pump allows only one Modbus master.

Opening the unit exposes mains voltage and may affect the warranty.

## Register map

[docs/modbus-map.md](docs/modbus-map.md) holds the transport, the bus rules and the write policy. The registers of each board family are on [docs/boards/mwh366.md](docs/boards/mwh366.md) (the default, verified on the reference unit) and [docs/boards/mwh298.md](docs/boards/mwh298.md) (unverified, so the app never writes to it).

## Verifying your heat pump

The `mwh366` map is verified on the reference unit, a TiLAB AXCR21V (reads and writes, 2026-12-03; see [docs/boards/mwh366.md](docs/boards/mwh366.md#verification-on-the-axcr21v)). For another unit, a read-only probe reads every block once and prints the raw and decoded values so you can compare them with the pump's display. It never writes to the pump.

Before you run it, unplug the stock WiFi module, stop the controller container and make sure no other client is connected to the gateway. The probe asks you to confirm this (`--yes` skips the prompt).

From a checkout:

```bash
uv run python -m app.modbus.probe <host> --output probe.json
```

From the Docker image:

```bash
docker run --rm -it --network host lerebel103/fairland-rs485-ha-controller .venv/bin/python -m app.modbus.probe <host>
```

`--framing rtu` sends RTU frames over TCP, for a gateway that passes bytes through instead of converting Modbus TCP (if the probe gets no reply at all, check this first). `--keep-going` reads every block even after repeated failures. `--board` selects the board family (`mwh366`, the default, or `mwh298`; `--help` lists them) and with it the read plan, the unit id default and range, and the register names in the report. `--extended` also reads the blocks outside the vendor's allowed first addresses; it exists for `mwh298` only, and its values are reported as unverified. `--output` saves a JSON transcript, which holds no host name. Run with `--help` for the exit statuses.

Record the results in the verification table on your board's page, for example [docs/boards/mwh366.md](docs/boards/mwh366.md#verification-on-the-axcr21v), with the date, and keep the transcript as evidence.

### Write check

The probe cannot show that a register takes a write. The write check does, and its output is the evidence for marking a board verified. **It writes to the pump.** It changes only power, operating mode, power mode and the three setpoints, sets each one to every value in its range, reads it back straight away and after 5 s (`--settle`), then sets it back to its original value and confirms it. A full run sends 74 test writes and takes about 7 minutes. It needs the same preconditions as the probe, plus no water flow so the compressor cannot start, and you must type `write` at its prompt (it cannot run unattended).

```bash
uv run python -m app.modbus.write_check <host> --output write-check.json
```

`--keys power_mode,power` narrows the run. Exit status 0 means every value was confirmed and everything restored; 1 means everything was restored but something was not confirmed; 3 means a register could not be confirmed as restored, and the report starts with what to set back by hand.

## Home Assistant
Running against the reference unit and Home Assistant since 2026-12-03. The device appears through MQTT discovery. Its Configuration section on the device page has five settings: gateway host, gateway port, poll interval (1 to 30 s, default 5 s), Modbus timeout (0.2 to 30 s, default 0.5 s) and Modbus retries (0 to 5, default 2; a failed read is repeated, a write never). They are text boxes. Changing the host or port reconnects the gateway; changing the timeout closes and reopens it. Broker settings stay in `config.yaml`. Sensors are read-only. On a verified board profile (`mwh366` is) the device also has controls: a power switch, selects for operating mode and power mode, a number for each of the three setpoints, and a climate entity with hvac modes off, auto, heat and cool, a target temperature and the four power modes as presets. The controls show what the pump reports, not what was commanded. A change is written straight away and the value the pump reads back shows within about a second (up to a few seconds if a poll is running), and a setting the pump refuses simply snaps back. Turbo is not taken by the pump without water flow, and the entity then keeps showing the real power mode. A board profile that is not verified gets no controls. The device page shows inlet, outlet and ambient temperature, compressor current and estimated power, running, defrosting and the fault entities as sensors. The other readings (refrigerant temperatures, compressor speed and frequencies, fan speed, expansion valve, PFC and supply voltage, setpoint limits, DIN/OUT) are under Diagnostic. Power, modes and setpoints appear only as controls. Entities whose meaning is not yet verified are disabled by default; enable them on the device page.
## Quick start

Needs Docker and an MQTT broker (Home Assistant's Mosquitto add-on works):

```bash
cp config.yaml.example config.yaml
# Edit config.yaml with your MQTT broker and gateway address
make up
```

`make up` (or `docker compose up -d`) pulls the published image [`lerebel103/fairland-rs485-ha-controller`](https://hub.docker.com/r/lerebel103/fairland-rs485-ha-controller) and starts it. `latest` is the newest release; pin one by changing the tag in `docker-compose.yml`, for example `:0.1.0`. The version is the first line of the log and the device's software version in Home Assistant. The log level is the environment variable `LOG_LEVEL`, set under `environment:` in `docker-compose.yml` (`DEBUG`, `INFO`, `WARNING` or `ERROR`, default `INFO`); set it to `DEBUG` for the pymodbus library's own messages and packet traces, which are silent otherwise.

## Releases

Versions are `vX.Y.Z` tags on `main`, listed on the [releases page](https://github.com/lerebel103/fairland-rs485-ha-controller/releases). A release is a `chore(release): vX.Y.Z` PR that sets the version in `app/version.py`, `pyproject.toml` and `uv.lock`. Once it is merged, `main` is tagged `vX.Y.Z`. The tag publishes the Docker image as `X.Y.Z`, `X.Y` and `latest` (`.github/workflows/build.yml`) and creates the GitHub release with the changes since the previous tag (`.github/workflows/release.yml`). Pushes to `main` and PRs also publish images tagged with the branch or PR and the commit, for testing before a release. The steps are in `.claude/skills/release/SKILL.md`.

## Development

```bash
uv sync --group dev
make hooks   # once per clone: ruff and no commits on main
make check
```

`make help` lists the other targets. CI runs the same checks on every push; Docker images are built by GitHub Actions and need the `DOCKERHUB_USERNAME` and `DOCKERHUB_TOKEN` repository secrets.

## Working with agents

The project is spec-driven with [OpenSpec](https://github.com/Fission-AI/OpenSpec) and works with Claude Code, Kiro and GitHub Copilot, which all read `AGENTS.md`.

- [AGENTS.md](AGENTS.md): safety rules, git policy, the plan/execute workflow and cost rules. `CLAUDE.md` imports it.
- `openspec/`: `specs/` is what is built, `changes/` is work in flight, `config.yaml` holds project rules. [docs/roadmap.md](docs/roadmap.md) lists what is planned.
- [docs/ways-of-working.md](docs/ways-of-working.md): the plan/execute/review lifecycle, roles, severities, definition of done and the GitHub settings to apply.
- [docs/](docs/): `modbus-map.md`, `boards/`, `domain-conventions.md`, `design-decisions.md`, `architecture.md`, `dev-workflow.md`.
- `.claude/skills/` and `.kiro/skills/`: the `openspec-*` skills, plus `modbus-register`, `live-probe` and `release` in `.claude/skills/`.
- `.claude/agents/`: read-only reviewer subagents `code-reviewer` and `safety-reviewer`.
- `.github/`: PR template, review instructions for GitHub Copilot, and a branch ruleset for `main`.
- `.claude/settings.json`: shared permissions and a hook that blocks commits and pushes on `main`. `.pre-commit-config.yaml` blocks commits on `main` for every tool once `make hooks` has been run.
- Worktrees live under `.claude/worktrees/` (`make worktree name=<topic>`).

## License

MIT
