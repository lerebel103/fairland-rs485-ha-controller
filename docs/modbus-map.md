# Modbus map

What every board shares: transport, bus rules, decoding and the write policy. The registers themselves live in one profile per board family, in `app/modbus/boards/`, and are documented on one page per board.

| Board key | Boards | Page | Status |
|---|---|---|---|
| `mwh366` (default) | MWH366, MWH367, MWH381. The reference unit's MWH366-V9 | [`boards/mwh366.md`](boards/mwh366.md) | verified on the reference unit (2026-12-03); serves the MWH298 map |
| `mwh298` | MWH216, MWH298 | [`boards/mwh298.md`](boards/mwh298.md) | unverified |

The project's reference unit is a TiLAB TurboSilence AXCR21V, a rebadged Fairland with an MWH366-V9 board ([`hardware/mwh366-v9.md`](hardware/mwh366-v9.md)). The register tables on each board page are rendered from the profile (`make modbus-map`); a unit test fails if a page is stale.

## Transport

| Item | Value | Source |
|---|---|---|
| Physical layer | RS485, Modbus RTU | vendor |
| Serial format | 9600 baud, 8 data bits, no parity, 1 stop bit | vendor (parity from community) |
| Unit (slave) id | per board: `mwh298` 1; `mwh366` 1 to 16, changed through holding register 200 | vendor |
| Pump role | slave; exactly one master on the bus | vendor |
| Connection point | 4-pin header on the control board, labelled `B A G +12V` (or `+12`), often repeated on an external cabinet socket | community |
| Gateway | Either a gateway in **Modbus TCP to RTU** mode (the app speaks Modbus TCP, the default), or a transparent gateway with RTU frames over TCP (`--framing rtu`). The reference setup uses a transparent bridge (RTU frames over TCP) | project decision |
| Gateway TCP port | as configured on the gateway: 502 on the reference setup (4196 is the Waveshare default) | community |

On boards that carry the stock WiFi module on this header, that module is itself a Modbus master and must be unplugged while the gateway is connected. The reference unit's WiFi is built into the display, so there is nothing to unplug.

## Bus rules

These come from the vendor protocol notes and are binding on all code that talks to the pump. The exact shapes are in the **Read rules** table of the selected board's page.

1. **Read shapes follow the board.** A read must use the selected board's allowed count and first addresses. For `mwh298` these are fixed (48 bits; exactly 3 registers from labelled first addresses) and any other shape "may return incorrect data". For `mwh366` register reads may be up to 8 long from any first address.
2. **Request spacing.** Leave at least 60 ms between two requests, one request at a time, one master on the bus.
3. **Writes are single-point.** Function 05 for a coil, function 06 for a holding register.
4. **Poll plan.** The controller reads only the blocks of the board's `poll_blocks` (shown in the **Read rules** table), each satisfying rule 1. Every polled register and every intended writable register is covered by it, so a write can be read back.
5. **Probe exception.** Only the read-only probe's `--extended` flag may read off the allowed first addresses, and only for `mwh298`. `mwh366` has no extended blocks.

## Decoding

| Decode | Formula | Example |
|---|---|---|
| temp type 1 | °C = (raw − 60) / 2; raw = °C × 2 + 60 | raw 120 → 30 °C |
| temp type 2 | °C = raw / 2 | raw 120 → 60 °C |
| raw / 10 | value = raw / 10 | raw 53 → 5.3 A |

Setpoints have a raw step of 2, which is 1 °C.

There is no power register. Compressor power is estimated as `compressor_current × pfc_voltage`.

## Write policy

Each register carries an **intended** write flag, shown in the **Write** column of a board page:

- **app (intended)**: the app may write it once its board profile is verified. The complete list per board is the intended allowlist: `mwh298` and `mwh366` both: power, operating mode, power mode and the three setpoints.
- **device only**: the pump accepts writes, but the app must never issue one. This covers forced defrost, factory reset, the slave number, and the pump, defrost and expansion-valve service parameters.
- **—**: read-only on the pump.

**Writes are gated on verification.** A profile marked `unverified` permits no write at all, whatever its intended allowlist. `mwh366` is verified (2026-12-03); `mwh298` is not. `BoardProfile.may_write` is true only for a verified profile and a register on its intended allowlist, and `app/modbus/codec.py` refuses to encode a value otherwise. Marking a profile verified, and moving a register to **app**, each need an approved OpenSpec change. Unit tests in `tests/unit/test_boards.py` pin both allowlists.

**The write check is the one exception (2026-12-03).** `python -m app.modbus.write_check` produces the evidence for verification. It does not use `codec.encode` or `ModbusClient.write`; it converts values with `codec.to_raw` and sends through its own `WriteCheckLink`, which reads only poll-plan blocks and writes only the pinned candidates (`power`, `operating_mode`, `power_mode`, `target_temp_auto`, `target_temp_heating`, `target_temp_cooling`) with function 05 or 06, at the board's spacing, never retrying. Each candidate goes through every value in its range, is read back straight away and after a settle time, and is restored to its original value before the next. Tests keep `to_raw` and the write-check modules out of the rest of `app/`. See `openspec/specs/write-check/spec.md`.

**Writes are confirmed and never retried.** `ModbusClient.write` encodes through the codec first (so an unverified profile, an off-allowlist key or a bad value is refused before any I/O, a connection attempt included), sends function 05 or 06 once, then reads the value back through the poll-plan block that covers it and reports `confirmed`, `mismatch` (both raw values) or `failed` (with the reason). A repeated write after a timeout could double-apply, so a failure is reported, not retried. The first caller is the Home Assistant controls (change `mqtt-controls`).

**Reads are repeated, never writes (2026-12-11).** A read that gets no reply, a gateway exception (0x0A, 0x0B) or a reply of the wrong length is repeated up to `modbus.retries` times (0 to 5, default 2). A Modbus exception from the pump and a lost connection are not repeated. A repeat asks for the same block, waits the board's minimum gap and the 1 s quiet period after the failed attempt, and runs under the same lock, so the bus rules above hold. With RTU framing the connection is reopened before each repeat. The read-back that follows a write is repeated like any read; the write itself is sent once. The reply timeout is `modbus.timeout` (0.2 to 30 s, default 0.5 s). Both can be changed from Home Assistant without a restart.

The same raw value can select a different mode on different families (holding register 1: smart is 0 on `mwh298` and 1 on `mwh366`), so a value must only ever be encoded through the profile of the board in use.
