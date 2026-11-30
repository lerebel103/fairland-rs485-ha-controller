# Modbus map

What every board shares: transport, bus rules, decoding and the write policy. The registers themselves live in one profile per board family, in `app/modbus/boards/`, and are documented on one page per board.

| Board key | Boards | Page | Status |
|---|---|---|---|
| `mwh366` (default) | MWH366, MWH367, MWH381. The reference unit's MWH366-V9 | [`boards/mwh366.md`](boards/mwh366.md) | unverified; serves the MWH298 map on the reference unit |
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
| Gateway | Either a gateway in **Modbus TCP to RTU** mode (the app speaks Modbus TCP, the default), or a transparent gateway with RTU frames over TCP (`--framing rtu`). The reference setup uses a USR-WIFI232-610, which is transparent only | project decision |
| Gateway TCP port | as configured on the gateway: 4196 is the Waveshare default, 502 on the reference setup | community |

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

- **app (intended)**: the app may write it once its board profile is verified. The complete list per board is the intended allowlist: `mwh298` power, operating mode, power mode and the three setpoints; `mwh366` power and fan speed selection (`power_mode`).
- **device only**: the pump accepts writes, but the app must never issue one. This covers forced defrost, factory reset, the slave number, and the pump, defrost and expansion-valve service parameters.
- **—**: read-only on the pump.

**Writes are gated on verification.** A profile marked `unverified` permits no write at all, whatever its intended allowlist. Both shipped profiles are unverified. `BoardProfile.may_write` is true only for a verified profile and a register on its intended allowlist, and `app/modbus/codec.py` refuses to encode a value otherwise. Marking a profile verified, and moving a register to **app**, each need an approved OpenSpec change. Unit tests in `tests/unit/test_boards.py` pin both allowlists.

**Writes are confirmed and never retried.** `ModbusClient.write` encodes through the codec first (so an unverified profile, an off-allowlist key or a bad value is refused before any I/O, a connection attempt included), sends function 05 or 06 once, then reads the value back through the poll-plan block that covers it and reports `confirmed`, `mismatch` (both raw values) or `failed` (with the reason). A repeated write after a timeout could double-apply, so a failure is reported, not retried. The first live write needs its own approved change.

The same raw value can select a different mode on different families (holding register 1: smart is 0 on `mwh298` and 1 on `mwh366`), so a value must only ever be encoded through the profile of the board in use.
