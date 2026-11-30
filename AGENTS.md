# Agent instructions for the Fairland RS485 HA controller

A Docker service that bridges Fairland-built pool heat pumps to Home Assistant over the RS485 port on their control board: Modbus TCP to an RS485 gateway on one side, MQTT discovery on the other. 100 % local. Developed and verified on one unit, a TiLAB TurboSilence AXCR21V with an MWH366-V9 control board (`docs/hardware/mwh366-v9.md`); never claim support for other models beyond `README.md`.

This file is the single source of agent instructions for Claude Code, Kiro and GitHub Copilot. `CLAUDE.md` imports it.

## Heat pump safety rules

These protect real hardware and override convenience.

1. **Write allowlist.** The app may write only the intended allowlist of the selected board profile, and only once that profile is verified (`BoardProfile.may_write`). `mwh298`: coil 0 (power) and holding registers 0–4 (operating mode, power mode, three setpoints). `mwh366`: power and fan speed selection (`power_mode`). Never write service parameters, the slave number, forced defrost or factory reset. Widening an allowlist needs an approved OpenSpec change. `tests/unit/test_boards.py` pins both.
2. **Unverified map.** Until the Verification table on the board's page (`docs/boards/<key>.md`) is filled in for the AXCR21V and the profile is marked verified, nothing may write to the pump. Both profiles ship unverified, and the code refuses every write while a profile is unverified.
3. **Bus rules.** The selected board's read shapes and allowed first addresses (`mwh298`: 48 bits or exactly 3 registers; `mwh366`: 48 bits or up to 8 registers), at least 60 ms apart, one master. Details in `docs/modbus-map.md` and `docs/boards/<key>.md`. The one exception: the read-only probe's `--extended` flag, which exists for `mwh298` only.
4. **Live hardware needs permission.** Any command that reaches the real pump or gateway, even read-only, needs the user's go-ahead in that session. Follow `.claude/skills/live-probe/SKILL.md`.

## Reference setup: USR-WIFI232-610 gateway limitation

The reference setup uses a **USR-WIFI232-610 transparent gateway** (port 502) which has a known limitation documented in `docs/design-decisions.md`:

**Issue:** The gateway loses the first byte (unit ID) of every Modbus reply, causing `ModbusClient.poll()` to timeout on all blocks.

**Current workarounds:**
- **Probe:** Use `--framing rtu --restore-unit-id` flags (probe restores unit ID for display only)
- **Controller:** NOT YET IMPLEMENTED — the controller cannot currently read from this gateway

**Solutions (pick one):**
1. **Fix gateway hardware:** Check bus bias (measure idle voltage A-to-B at header) or gateway turnaround timing
2. **Replace gateway:** Use a Modbus TCP to RTU converter (e.g., Waveshare) instead of transparent gateway
3. **Implement unit ID restoration in ModbusClient:** Requires new OpenSpec change and PR

**Citation:** `docs/design-decisions.md` → "RTU over TCP for transparent gateways" and "Note, not blocking"

**Until resolved:** Live testing against the reference gateway is not possible. Unit tests with mocked hardware pass and validate the implementation.

## Git

- Never commit, push, tag or open a PR without explicit permission.
- Never commit to, push to, force-push or merge into `main`. Work on a branch in a worktree under `.claude/worktrees/` (`make worktree name=<topic>`); the user merges reviewed PRs.
- Stage files by name. Never stage `config.yaml`, `incoming/`, `.agents/` or a secret.
- Enforced, once you run `make hooks`, by `.pre-commit-config.yaml` (`no-commit-to-branch`), and in Claude Code by `.claude/settings.json`.

## How we work

Spec-driven with [OpenSpec](https://github.com/Fission-AI/OpenSpec): `openspec/specs/` is what is built, `openspec/changes/<name>/` is a change in flight (proposal, spec deltas, design, tasks). Full process: `docs/ways-of-working.md`. Do not invent another process.

| Phase | Session | Model role | Skill |
|---|---|---|---|
| Plan | own session | reasoning | `openspec-explore`, `openspec-propose` |
| Execute | fresh session | coding | `openspec-apply-change` |
| Close | after merge | any | `openspec-archive-change` |

Model roles are defined in `docs/ways-of-working.md` (Model roles): *reasoning* for planning, design and safety review; *coding* for implementation. Never name a model in this repo's docs; the maintainer picks one per role in the tool.
- **Plan:** write the change's artifacts, no application code, then stop for the user's approval.
- **Execute:** read only the change folder and the files its `design.md` lists. If that is not enough, stop and say what is missing. Tick a task when its verifying command passes.
- **Review:** you do not review your own work. Before a PR, run `code-reviewer` (and `safety-reviewer` when the change can reach the pump) once, from `.claude/agents/`; in other tools, paste the reviewer file into a fresh session. At most one follow-up round to check fixes.

## Cost rules

- Read with grep or a line range before opening a whole file. Do not scan directories the task does not name.
- Keep replies short. Do not repeat file contents or explain obvious changes.
- If a test or build fails twice on the same issue, stop and summarise the error in five lines or fewer.
- No unrequested refactors. Touch only what the active change requires.
- Subagents cost a full context each. Start one only where this file says to, never to explore.
- Run `/clear` (or open a new session) between phases.

## Verification

`make check` before proposing a commit (ruff, Modbus map doc check, tests with a coverage floor). Report failures with their output; never weaken a test or the coverage floor to get green.

## Where knowledge lives

| What | Where |
|---|---|
| Transport, bus rules, decoding, write policy | `docs/modbus-map.md` |
| Registers, read rules, faults and verification status per board | `docs/boards/<key>.md` (tables rendered from the profiles in `app/modbus/boards/`) |
| Reference unit: board, header, DIP switches, protocol family | `docs/hardware/mwh366-v9.md` |
| Units, signs, naming, MQTT conventions | `docs/domain-conventions.md` |
| Decisions and open questions | `docs/design-decisions.md` |
| Intended code structure | `docs/architecture.md` |
| Planned changes | `docs/roadmap.md` |
| Process, review, PRs, repository settings | `docs/ways-of-working.md` |
| Commands, worktrees, data handoff, CI | `docs/dev-workflow.md` |
| Behaviour that is built | `openspec/specs/` |
| Hardware procedures | `.claude/skills/` (`live-probe`, `modbus-register`, `release`) |

Read the relevant document before changing related code. Update it in the same PR when a fact or decision changes.
