## Context

The reference unit has an MWH366-V9 board, a different protocol family from the MWH216 / MWH298 map in `app/modbus/registers.py` (`docs/hardware/mwh366-v9.md`). The probe (`app/modbus/probe.py`, `probe_report.py`, `readonly_link.py`) is implemented against that single map. This change makes the board a selectable profile and moves the probe onto it. No write path exists today and none is added.

## Goals / Non-Goals

**Goals:** one immutable profile per board family; `mwh366` as the default; writes gated on verification in code; the probe driven entirely by the selected profile; `mwh298` behaviour of the probe unchanged apart from the board line and transcript version.

**Non-Goals:** the full MWH366 table; any write; a register-range scan option; config-file selection; board auto-detection.

## Decisions

- **Profiles are data, validated at construction.** A frozen dataclass per family, built at import. An inconsistent profile fails import, so it cannot ship. Alternative considered: YAML profiles loaded at runtime; rejected because code gives type checking, test pinning and no parsing layer.
- **Verification gates writes.** `Register.app_writable` becomes the *intended* allowlist. `BoardProfile.may_write(key)` is true only when the profile is verified. Both profiles ship unverified, which enforces safety rule 2 in code.
- **`registers.py` is removed, not kept as a shim.** Every importer is changed in this change.
- **The MWH366 probe plan is provisional.** With the table unknown, it reads holding and input registers 0–32 in blocks of 3, plus holding 200–202. (Changed 2026-11-29 from blocks of 8: on the reference unit no 8-register read was ever answered, while reads of 1 and 3 were.) That is within the vendor's rules for this family (at most 8 consecutive, any first address). Unserved addresses are expected to come back as refused.
- **`min_gap_s` stays 60 ms for `mwh366`.** The visible part of its protocol header states no gap; the MWH298 figure is kept as the conservative choice.

## Files

| Path | Action |
|---|---|
| `app/modbus/model.py` | create: shared types |
| `app/modbus/boards/__init__.py` | create: registry |
| `app/modbus/boards/mwh298.py` | create: content moved from `registers.py` and `faults.py` |
| `app/modbus/boards/mwh366.py` | create |
| `app/modbus/registers.py` | delete |
| `app/modbus/faults.py` | modify: only `decode_faults` remains |
| `app/modbus/codec.py` | modify |
| `app/modbus/readonly_link.py` | modify (also: `Framing`, `open_client` framing and `trace_packet`, disconnect-counter override, `repaired` and `unconfirmed` block marks) |
| `app/modbus/rtu_repair.py` | create: `UnitIdRestorer`, `crc16`, `expected_reply_len` (added 2026-11-29) |
| `tests/unit/test_rtu_repair.py` | create |
| `app/modbus/probe.py` | modify |
| `app/modbus/probe_report.py` | modify |
| `scripts/render_modbus_map.py` | modify: render per board |
| `docs/boards/mwh298.md`, `docs/boards/mwh366.md` | create (generated blocks) |
| `docs/modbus-map.md` | modify: becomes the shared page (transport, write policy, links to boards) |
| `tests/unit/test_model.py`, `tests/unit/test_boards.py` | create |
| `tests/unit/test_registers.py` | delete (its cases move to `test_boards.py`) |
| `tests/unit/test_codec.py`, `test_faults.py`, `test_modbus_map_doc.py`, `test_readonly_link.py`, `test_probe.py`, `test_probe_report.py`, `fakes.py` | modify |
| `AGENTS.md`, `docs/architecture.md`, `docs/design-decisions.md`, `README.md`, `Makefile`, `.claude/skills/live-probe/SKILL.md`, `.claude/skills/modbus-register/SKILL.md`, `.kiro/skills/` copies of those two, `openspec/config.yaml`, `.github/copilot-instructions.md` | modify (task 9) |

The implementer needs to read only these files, the delta specs in this change, and `docs/hardware/mwh366-v9.md`.

## `app/modbus/model.py`

Move from `registers.py` unchanged: `Table`, `Codec`, `Evidence`, `READ_FUNCTION_CODE`, `WRITE_FUNCTION_CODE`, `Register` (drop its `block_start` property; add field `zero_means_unsupported: bool = False`). Move from `faults.py` unchanged: `FaultKind`, `Fault`. `OperatingMode`, `PowerMode`, `READ_BLOCK_SIZE`, `STANDARD_BLOCK_STARTS`, `MIN_REQUEST_GAP_S`, `DEFAULT_UNIT_ID`, `REGISTERS`, `BY_KEY`, `APP_WRITABLE_KEYS`, `get`, `by_table` are not carried over.

```python
BIT_TABLES: frozenset[Table] = frozenset({Table.COIL, Table.DISCRETE_INPUT})

@dataclass(frozen=True, slots=True)
class BlockDef:
    table: Table
    start: int
    count: int

@dataclass(frozen=True, slots=True)
class ReadRules:
    bit_count: int                                     # bits per coil / discrete input read
    bit_starts: tuple[int, ...]
    register_max_count: int
    register_fixed_count: bool                         # True: a register read is exactly register_max_count
    register_starts: Mapping[Table, tuple[int, ...]] | None   # None: any first address
    min_gap_s: float

    def count_allowed(self, block: BlockDef) -> bool
    def start_allowed(self, block: BlockDef) -> bool
    def allows(self, block: BlockDef) -> bool          # both
```

`count_allowed`: bit tables need `count == bit_count`; register tables need `count == register_max_count` when fixed, else `1 <= count <= register_max_count`. `start_allowed`: bit tables need `start in bit_starts`; register tables need `register_starts is None or start in register_starts[table]`.

```python
@dataclass(frozen=True, slots=True)
class TextField:
    label: str
    table: Table
    first: int
    last: int          # inclusive; first == last for a raw field

class Verification(StrEnum):
    UNVERIFIED = "unverified"
    VERIFIED = "verified"

@dataclass(frozen=True, slots=True)
class BoardProfile:
    key: str
    name: str                                  # e.g. "MWH366 / MWH367 / MWH381"
    boards: tuple[str, ...]
    example_models: tuple[str, ...]
    default_unit_id: int
    unit_id_range: tuple[int, int]             # inclusive
    read_rules: ReadRules
    registers: tuple[Register, ...]
    value_names: Mapping[str, Mapping[int, str]]        # register key -> raw -> name
    setpoint_by_operating_mode: Mapping[int, str]       # raw operating mode -> register key
    faults: Mapping[int, Fault]                         # discrete input address -> fault
    fault_block_start: int | None
    probe_blocks: tuple[BlockDef, ...]
    probe_extended_blocks: tuple[BlockDef, ...]
    text_fields: tuple[TextField, ...]                  # rendered as text, two renderings
    raw_fields: tuple[TextField, ...]                   # labelled raw values not in `registers`
    verification: Verification
    sources: tuple[str, ...]

    def register(self, key: str) -> Register            # KeyError if absent
    def has(self, key: str) -> bool
    def by_table(self, table: Table) -> tuple[Register, ...]   # ascending address
    def at(self, table: Table, address: int) -> Register | None
    @property
    def intended_writable_keys(self) -> frozenset[str]  # registers with app_writable
    def may_write(self, key: str) -> bool               # verified and key in intended_writable_keys
```

`__post_init__` raises `ValueError` for each case in requirement B2: duplicate key; duplicate (table, address); a `probe_blocks` entry failing `read_rules.allows`; a `probe_extended_blocks` entry failing `read_rules.count_allowed`; a key in `value_names` or a value in `setpoint_by_operating_mode` not in `registers`; a text or raw field with `first > last` or on a bit table; `faults` non-empty while `fault_block_start` is `None`, or a fault address outside `fault_block_start .. fault_block_start + bit_count - 1`; `default_unit_id` outside `unit_id_range`.

## `app/modbus/boards/`

`__init__.py`:

```python
DEFAULT_BOARD = "mwh366"
PROFILES: Mapping[str, BoardProfile]          # {"mwh366": ..., "mwh298": ...}, in that order
def get_profile(key: str) -> BoardProfile     # KeyError("unknown board '<key>'; known boards: mwh366, mwh298")
```

`mwh298.py` exports `PROFILE`:

- `registers`: the current `REGISTERS` tuple, same keys, addresses, codecs, ranges, evidence, notes and `app_writable` flags. Set `zero_means_unsupported=True` on the six input registers 15–20.
- `read_rules`: `ReadRules(48, (0, 48), 3, True, {HOLDING: (0, 3, 6, 9, 12, 15, 18), INPUT: (0, 3, 6, 9, 12)}, 0.06)`.
- `value_names`: `operating_mode` {0 auto, 1 heating, 2 cooling}; `power_mode` {0 smart, 1 silence, 2 super silence, 3 turbo}.
- `setpoint_by_operating_mode`: {0 `target_temp_auto`, 1 `target_temp_heating`, 2 `target_temp_cooling`}.
- `faults`: the current `FAULTS`; `fault_block_start` 48.
- `probe_blocks`: coil 0; discrete inputs 0, 48; holding 0, 3, …, 18; input 0, 3, …, 12 (counts 48 and 3). `probe_extended_blocks`: holding 24; input 15, 18, 21, 24, 27, 30 (count 3).
- `text_fields`: `board version (unverified)` input 21–25; `model code (unverified)` input 26–29. `raw_fields`: `supply voltage (unverified)` input 30; `compressor restart delay s (unverified)` input 31.
- `default_unit_id` 1, `unit_id_range` (1, 247), `verification` UNVERIFIED, `boards` ("MWH216", "MWH298"), `example_models` ("Fairland InverX", "Fairland Inverter Plus", "Pool Systems IPS Pro").

`mwh366.py` exports `PROFILE`:

*Revised 2026-11-29 after live probing (see `docs/boards/mwh366.md`): the reference unit's MWH366-V9 serves the MWH298 map, so the profile is built from `mwh298`.*

- `registers`: every `mwh298` register, copied with `dataclasses.replace` and `app_writable` kept only for `power` and `power_mode`; plus `unit_id` holding 200 ("Slave number", raw 1–16, device-writable only, reads 0 on the AXCR21V), `supply_voltage` input 30 (V) and `compressor_restart_delay` input 31 (s), both `Evidence.COMMUNITY` from the older vendor table revision.
- `power_mode` keeps the `mwh298` name, raw range 0–3 and value names (0 smart, 1 silence, 2 super silence, 3 turbo): on the reference unit smart read 0 and silence read 1, contradicting the MWH366 header (0 silence, 1 smart, 2 turbo).
- `read_rules`: `ReadRules(48, (0, 48), 8, False, None, 0.06)` from the MWH366 header.
- `value_names`, `setpoint_by_operating_mode`, `faults` and `fault_block_start` (48): those of `mwh298`. `text_fields`, `raw_fields`, `probe_extended_blocks`: empty.
- `probe_blocks`: coil 0 (48); discrete inputs 0, 48 (48); holding 0, 3, …, 30, 200 (3); input 0, 3, …, 30 (3).
- `default_unit_id` 1, `unit_id_range` (1, 16), `verification` UNVERIFIED, `boards` ("MWH366", "MWH367", "MWH381"), `example_models` ("TiLAB TurboSilence AXCR21V",).

## `app/modbus/codec.py` and `faults.py`

```python
def decode(register: Register, raw: int | bool) -> float | int | bool      # unchanged
def encode(profile: BoardProfile, key: str, value: float | int | bool) -> int
```

`encode` raises `KeyError` for an unknown key, `PermissionError` unless `profile.may_write(key)`, then validates and converts exactly as today.

```python
def decode_faults(bits: Sequence[bool], faults: Mapping[int, Fault], start: int) -> list[Fault]
```

Same behaviour as today with the table and start passed in; requires `len(bits) >= 48`.

## `app/modbus/readonly_link.py`

- `BlockSpec` gains an explicit `count: int` field (order: `table`, `start`, `count`, `extended=False`); its `count` property is removed.
- `ReadOnlyLink.__init__` gains keyword `min_gap_s: float` (required) replacing the module constant `MIN_GAP_S`.
- Imports come from `app.modbus.model`. Nothing else changes; the wrong-length checks already use `spec.count`.

## `app/modbus/probe.py`

```python
def standard_plan(profile: BoardProfile) -> tuple[BlockSpec, ...]   # from profile.probe_blocks, in order
def extended_plan(profile: BoardProfile) -> tuple[BlockSpec, ...]   # from profile.probe_extended_blocks, extended=True
async def run_probe(link, *, profile: BoardProfile, extended: bool, should_stop=..., now=...) -> ProbeRun
```

- `ProbeRun` gains `board: str` (the profile key). `EXTENDED_BLOCK_STARTS` and `_TABLE_ORDER` are removed.
- CLI: add `--board` with `choices` omitted (validated by hand so the message lists the known boards), default `DEFAULT_BOARD`; `--unit-id` default `None`, resolved to `profile.default_unit_id`.
- Validation order (step 2 of the existing order of operations), each returning 2 with a message on `stderr`: unknown board (list `PROFILES` keys); port; unit id outside `profile.unit_id_range`; timeout; `--extended` given while `profile.probe_extended_blocks` is empty ("board <key> has no extended blocks").
- `_run` builds `ReadOnlyLink(..., allowed=frozenset(plan), min_gap_s=profile.read_rules.min_gap_s)` and passes `profile` to `run_probe`.
- Epilog: add the list of boards with their names.

## `app/modbus/probe_report.py`

```python
TRANSCRIPT_FORMAT_VERSION = 2
def render_report(run: ProbeRun, profile: BoardProfile) -> str
def build_transcript(run: ProbeRun, *, port, unit_id, timeout_s, probe_version) -> dict[str, Any]
```

- First line of the report: `board: <key> (<name>) — profile <verification>`.
- Replace module-level map lookups with the profile: registers by `profile.at`, mode names by `profile.value_names` (lower-case as stored; `unknown` when the raw value has no name), the summary setpoint by `profile.setpoint_by_operating_mode`, the suspect reason `0 means unsupported` by `register.zero_means_unsupported`, faults by `decode_faults(bits, profile.faults, profile.fault_block_start)`.
- Summary: keep the existing item order (`power`, `running`, `operating_mode`, `power_mode`, setpoint(s), `inlet_temp`, `outlet_temp`, `ambient_temp`, estimated power) and skip any item whose register the profile does not define. The power estimate line is skipped unless the profile defines both `compressor_current` and `pfc_voltage`.
- Faults section: `not defined for this board` when `profile.fault_block_start is None`. The discrete input block line that says `see Active faults` applies only to the block starting at `profile.fault_block_start`.
- Text and raw field lines come from `profile.text_fields` and `profile.raw_fields`, printed only when `run.extended` is true, in the existing two renderings.
- The extended section and its counts line appear only when `run.extended` is true (unchanged).
- Transcript: add key `"board"` after `"probe_version"`; version 2; nothing else changes.

For `--board mwh298` the report must be identical to today's apart from the new first line. A test pins this with a fixed `ProbeRun`.

## `scripts/render_modbus_map.py` and docs

- For each profile, render into `docs/boards/<key>.md` the generated blocks `read_rules`, `coil`, `discrete_input`, `holding`, `input`, `value_names`, `faults` (the faults block renders the line `None defined.` when empty). `--check` exits 1 and names each stale page.
- `read_rules` block: a two-column table of the `ReadRules` fields plus the probe plan and extended plan, each as `table start (count)` joined with `, `.
- Each board page has hand-written parts outside the markers: title, status, sources, and for `mwh298` the verification table and "known behaviour" notes moved from `docs/modbus-map.md`; for `mwh366` a link to `docs/hardware/mwh366-v9.md` and its own empty verification table.
- `docs/modbus-map.md` keeps transport, the write policy and decoding formulas, drops all generated blocks, and links to both board pages.
- `Makefile` target `modbus-map` and the `lint` check keep their names.

## Risks / Trade-offs

- **The MWH366 plan reads undocumented addresses** → within the vendor's stated rules for the family; refused blocks are not failures and do not abort; reads only.
- **Default board changes the probe's default requests** → intended; the board line in the report and the transcript `board` key make the selection visible.
- **Large mechanical refactor** → tasks are ordered so each leaves `make check` green; `mwh298` content is pinned by tests before the old module is deleted.

## Migration Plan

One PR. No deployed controller exists, so there is nothing to migrate at runtime. Transcripts written by format version 1 are not read by any code.

## Probe link options (added 2026-11-29)

Added during live probing through a transparent gateway (USR-WIFI232-610), with the maintainer's approval. Spec: readonly-probe 3.5, 3.7 to 3.11 and 5.5 to 5.7.

- `--framing tcp|rtu` (default `tcp`). `open_client` passes `FramerType.SOCKET` or `FramerType.RTU` to `AsyncModbusTcpClient`. RTU replies are matched by order.
- `open_client` sets the pymodbus transaction manager's `max_until_disconnect` and `count_until_disconnect` to 10**9, so the library never closes the connection after repeated timeouts. It raises `RuntimeError` if pymodbus renames them.
- `--keep-going`: `run_probe(keep_going=True)` skips the abort after two consecutive failed blocks. A lost connection still ends the run.
- `--restore-unit-id` (needs `--framing rtu`): `rtu_repair.UnitIdRestorer` is installed as `trace_packet`. When a received buffer is one byte short and becomes a frame with the request's function code (or its exception), the implied byte count and a valid CRC once the unit id is prepended, it returns the restored frame and counts it. It returns `b""` to hold back a buffer that is still too short, and otherwise returns the data unchanged. It never changes what is sent. `ReadOnlyLink(repaired_count=...)` marks `BlockResult.repaired`.
- `ReadOnlyLink(order_matched=True)` (RTU framing) marks every ok block after the run's first no-reply failure as `BlockResult.unconfirmed`: a late reply can shift every later reply by one block, and nothing shows when the shift ends. Values that repeat at the same address across runs remain good evidence, because a shift would move them between addresses. The report labels it, the transcript records it, and the exit status counts it as not ok.

## Open Questions

- The vendor's full MWH366 register table (still being sought). Live probing of the reference unit showed the MWH298 map, faults included (E3 at discrete input 51); MWH367 and MWH381 boards are untested.
- Why the reference setup's gateway loses the first byte of every reply (missing bus bias or gateway turnaround). Not blocking; see `docs/boards/mwh366.md`.

## Test strategy

- No hardware and no network, as today; reuse `FakeClock`, `FakeClient`, `FakeLink`.
- `test_model.py`: one failing-construction test per B2 case; `ReadRules` allow/deny tables for both rule sets.
- `test_boards.py`: registry (B1); `mwh366` facts (B4); `mwh298` facts (B5) including the pinned intended allowlist and a count of registers per table equal to today's (coils 3, discrete inputs 18, holding 14, input 21); both unverified (B3.3).
- `test_codec.py`: with a profile copied via `dataclasses.replace(PROFILE, verification=Verification.VERIFIED)`, the existing encode cases pass; with the shipped profile every encode raises `PermissionError`.
- Hypothesis: for any profile in the registry, every block in `standard_plan` and `extended_plan` has a count the read rules allow.
- `test_probe_report.py`: the pinned `mwh298` report; an `mwh366` run showing the board line, `not defined for this board`, omitted summary items and raw-only register lines.

## Verification commands

```
uv run pytest tests/unit/test_model.py tests/unit/test_boards.py -q
uv run pytest tests/unit/test_codec.py tests/unit/test_faults.py tests/unit/test_modbus_map_doc.py -q
uv run pytest tests/unit/test_readonly_link.py tests/unit/test_probe.py tests/unit/test_probe_report.py -q
uv run python -m app.modbus.probe --help
make check
```

No command here connects to a heat pump or gateway.
