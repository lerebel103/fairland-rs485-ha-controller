# Proposal

## Why

The controller can reach the pump: this change makes it send **more read requests** (a failed read is repeated), though never a write, never a new request shape, and always through the existing request gap. No write allowlist changes and no profile verification status changes.

Live soak runs on 2026-12-11 (10 runs, 260 block reads) through a USR-DR164 gateway lost 13.1 % of reads on the first try (coil 0, the first read after connecting, 80 %; the other blocks about 10 %). Every lost read succeeded when repeated, within 3 attempts. The controller currently never repeats a read (pymodbus retries are off) and waits 3 s for each reply, so one lost read costs a poll block and 4 s. Repeating a failed read, with a shorter reply timeout, hides most of the loss and shortens a lossy poll pass. The values depend on the gateway, so the maintainer must be able to tune them from Home Assistant without editing a file.

## What Changes

- **Read retries.** The Modbus client repeats a read that got no usable reply, up to a configured number of times. Writes are never repeated. Every attempt keeps the board's minimum request gap and the existing 1 s quiet period after a failure.
- **New config option `modbus.retries`**: integer 0 to 5, default **2**, both modes.
- **`modbus.timeout` default changes from 3.0 s to 0.5 s.** Its valid range becomes 0.2 to 30 s (it was any number above zero). **BREAKING** for a config that sets a value below 0.2 s (the app refuses to start and names the option); a config that omits it gets the faster default.
- **Both settings become runtime-editable** and are saved to `config.yaml`, like the poll interval. They are no longer "static" fields.
- **Home Assistant:** two new configuration entities on the device page, `Modbus timeout` (number, 0.2 to 30 s, step 0.1) and `Modbus retries` (number, 0 to 5, step 1), with the same validation, stale-command and echo rules as the existing settings.
- Applying a new timeout closes the gateway link so the next read opens it with the new value (no restart). Changing retries takes effect on the next read without touching the link.
- **Quiet library logging.** pymodbus logs `No response received after 0 retries` as an error with packet traces appended, which would be frequent with retries on. A new env var `LOG_LEVEL` (default `INFO`) sets the log level; unless it is `DEBUG` the `pymodbus` loggers are silenced. The app's own throttled read-failure warnings are unchanged.
- The probe is not changed: it keeps its no-retry rule and its own `--timeout` default of 3.0 s. The trial `--retries` option on the unmerged branch `chore/probe-retries` is discarded.

**Untested assumption, called out for the maintainer:** the 0.5 s default was chosen by the maintainer. No test has measured the pump's slowest healthy reply through the gateway; the soaks all ran with 3 s. If 0.5 s is too short, healthy replies are discarded as late and the first-try loss rises. The maintainer verifies the default with a live soak after merge; nothing in this change can prove it.

## Capabilities

### New Capabilities

None.

### Modified Capabilities

- `modbus-client`: new requirement for read retries (reads only, request gap kept, framing-safe), and for changing the timeout and retries of a running client.
- `modbus-connection`: the `timeout` option gets the new default and range; new `retries` option; runtime updates may change both; new requirement R9 for library logging and the `LOG_LEVEL` variable.
- `config-and-state`: timeout and retries become updatable fields (they are listed as static today), and are persisted.
- `connection-settings`: two more configuration entities (S1 now says three) with defaults, validation and application rules.

## Impact

- Code: `app/config.py`, `app/modbus/client.py`, `app/main.py` (also the logging set-up), `app/ha/settings.py`, `app/ha/ports.py`, `app/ha/catalogue.py`, `app/ha/discovery.py`, `app/ha/bridge.py`, `config.yaml.example`.
- Docs: `docs/modbus-map.md`, `docs/design-decisions.md`, `docs/config-updates.md`, `README.md` (the `LOG_LEVEL` variable).
- Pump traffic: on a lossy link a poll pass may send up to `retries` extra reads per block, each after the 1 s quiet period and at least the board's request gap; an unresponsive pump with a live gateway makes a pass take up to `blocks x (retries + 1) x (timeout + 1 s)` instead of `blocks x (3 s + 1 s)`. With the defaults that is 17 x 3 x 1.5 s = 76.5 s against 68 s today.

## Out of scope

- A diagnostic sensor counting retries or first-try failures (useful to tune the values; a separate change).
- Any change to the probe, the write-check program, the write path or the poll plan.
- Changing the 60 ms request gap, the 1 s quiet period or the backoff.
- Choosing, tuning or documenting settings of a particular gateway model.
