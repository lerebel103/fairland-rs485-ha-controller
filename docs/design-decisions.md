# Design decisions

Decisions made so far, with the reason for each. Add to this file when a change settles something; do not reverse an entry without asking the user.

## Decided

- **Local Modbus, not Tuya.** The stock WiFi module is a Tuya device that needs a cloud-issued key. The pump's RS485 header gives full local access with no account. The WiFi module is unplugged and the phone app is given up.
- **Modbus TCP through a Waveshare RS485-to-Ethernet gateway**, in Modbus TCP to RTU mode. The user already owns one, and a community project runs a Fairland IPHCR45 this way.
- **Standalone Docker service with MQTT discovery**, not a Home Assistant custom component. Same shape as the user's `gw-charger-controller`.
- **The register map is code.** `app/modbus/registers.py` is the single source of truth; the doc tables are rendered from it and checked in CI.
- **Narrow write allowlist.** Power, operating mode, power mode and setpoints only. Service parameters can damage the unit if set badly, so they stay read-only even though the pump accepts writes.
- **Vendor read shapes are mandatory.** The vendor says other shapes may return incorrect data, so the client reads fixed blocks and never single registers.
- **The probe may read extended blocks (2026-11-26).** Holding register 25 and input registers 15–31 sit outside the vendor's labelled first addresses, and the only way to learn whether the AXCR21V serves them is to read them. The read-only probe may do so, opt-in per run, with the vendor's fixed counts; the controller may not. The risk the vendor states is incorrect data, so these values are reported as unverified. See `openspec/specs/readonly-probe/spec.md`.
- **`pymodbus` with Modbus TCP framing, not RTU over TCP.** The probe and the `modbus-client` change use the pinned `pymodbus` and standard Modbus TCP (MBAP header, transaction ids) to the gateway, which is configured in Modbus TCP to RTU mode. Matching replies to requests is left to the library's transaction ids. RTU over TCP is deliberately not used. See `openspec/specs/readonly-probe/spec.md`.
- **The target is the MWH366-V9 board (2026-11-29).** The reference unit's board is an MWH366-V9, whose Modbus protocol differs from the MWH216 / MWH298 table the first map was built from (`docs/hardware/mwh366-v9.md`). The project targets this board first and precisely.
- **Boards are profiles (2026-11-29).** A board family is one profile: its registers, read rules, mode values, faults and write allowlist. The code selects a profile by key, so other families can be added, and contributed, without touching the rest. An unverified profile has an empty write allowlist.
- **WiFi is in the display (2026-11-29).** The RS485 header is free on the reference unit; fitting the gateway removes nothing.
- **Read-only until verified.** No writes to the pump until the verification table in `docs/modbus-map.md` is complete for the AXCR21V.

## Open questions

- The full register table for the MWH366 / MWH367 / MWH381 family. Only its header and first rows are known; the document is being sought and the probe will show what the board serves.
- What the six DIP switches (`SW601`) on the MWH366-V9 select.
- Whether the gateway is powered from the header's 12 V or separately. The WiFi module draws little; the gateway's draw must be checked first.
- Whether holding register 25 and input registers 15–31 can be read on the AXCR21V. The probe is allowed to try (see Decided); the answer is open until it has run.
- Whether the app should reassert the chosen power mode after a power cycle (one owner reports the unit falling back to silence).
- Whether forced defrost should ever be exposed as a Home Assistant button.
- Whether to expose a single climate entity, separate entities per setpoint, or both.
