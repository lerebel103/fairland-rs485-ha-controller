---
name: live-probe
description: Talk to the real heat pump or its Modbus gateway, for example to verify the register map or investigate a reading. Use before running anything that opens a connection to the pump.
---

# Live probe

The pump is real hardware. A probe is read-only unless the user says otherwise in this session.

1. **Ask first.** Tell the user exactly which reads you will issue and wait for a go-ahead. Permission from an earlier session does not carry over.
2. **Check the bus is free.** The stock WiFi module must be unplugged, and the controller container must be stopped (`make down`), because the pump allows one master and the gateway should have one client.
3. **Use the probe.** Run `uv run python -m app.modbus.probe <host> --board <key> --output <file>` (see `README.md`; the board defaults to `mwh366`, the reference unit's family). Add `--framing rtu` when the gateway is transparent (no Modbus TCP to RTU conversion), as on the reference setup. Confirm the board with the user first: the board decides which requests are sent. It reads only, with function codes 01, 02, 03 and 04, in the selected board's shapes (`mwh366`: 48 bits or blocks of 3 registers; `mwh298`: 48 bits or 3 registers; 60 ms apart). For `mwh298` only, add `--extended` to also read holding block 24 and input blocks 15, 18, 21, 24, 27 and 30, which are outside the vendor's allowed first addresses and reported as unverified; this is the one exception to the allowed-first-address rule and applies to the probe only. `mwh366` has no extended blocks. Do not write ad-hoc Modbus code instead.
4. **Never write** (function codes 05, 06, 15, 16) during a probe. A write test uses the write-check program only: `uv run python -m app.modbus.write_check <host> --board <key> --output .agents/write-check-<date>.json` (add `--framing rtu` as above, `--keys` to narrow it). Tell the user which keys and how many writes it will send (it prints them), get a go-ahead for that run, and confirm there is no water flow. The user types `write` at its prompt; never pipe the answer. It writes only its pinned candidates, every value in range, reads each back twice and restores the original. Exit status 3 means a register is not confirmed restored: relay the manual actions at the top of the report to the user straight away. Do not write ad-hoc Modbus code instead.
5. **Stop on trouble.** The probe handles this itself. A refused block (a Modbus exception such as 0x02) is an answer from the pump: it is recorded and the run continues. Two failed blocks in a row (no reply, gateway exception 0x0A or 0x0B, wrong length) end the run, and so does a lost connection. Never retry in a loop, and report what the transcript shows.
6. **Record the result.** Save the raw transcript under `.agents/` and fill in the verification table on the board's page (`docs/boards/<key>.md`) with the date. Ask the user to read the matching values off the pump's display for comparison.
7. If the map was wrong, fix it with the `modbus-register` skill.
