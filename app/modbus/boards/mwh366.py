"""Board profile for the Fairland MWH366 / MWH367 / MWH381 control boards.

The vendor protocol header for this family was found, but not its register table. On the
reference unit (TiLAB AXCR21V, MWH366-V9) repeated read-only probes on 2026-11-29 showed the
board serving the MWH216 / MWH298 register map: every register of that map returned a
plausible value, and inlet temperature, setpoint and fault E3 matched the pump's display
(`docs/boards/mwh366.md`). So the registers, value names and faults are taken from the
`mwh298` profile, with these differences:

- read rules from this family's header (up to 8 registers from any first address); the
  probe plan uses blocks of 3, because no 8-register read was ever answered;
- unit id range 1 to 16, and holding 200 (slave number) from the header;
- holding 1 uses the MWH298 names: on the reference unit smart read 0 and silence read 1,
  which contradicts the MWH366 header (0 silence, 1 smart, 2 turbo);
- the intended write allowlist is the mwh298 one: power, operating mode, power mode and the
  three setpoints. The write check of 2026-12-03 confirmed every value of each on the AXCR21V,
  except turbo, which was acknowledged but read back as smart without water flow.

Nothing here performs I/O. The profile is verified on the reference unit (change verify-mwh366).
"""

from __future__ import annotations

from dataclasses import replace

from app.modbus.boards import mwh298
from app.modbus.model import (
    BlockDef,
    BoardProfile,
    Evidence,
    ReadRules,
    Register,
    Table,
    Verification,
)

_C, _D, _H, _I = Table.COIL, Table.DISCRETE_INPUT, Table.HOLDING, Table.INPUT

_INTENDED_WRITABLE = frozenset(
    {"power", "operating_mode", "power_mode", "target_temp_auto", "target_temp_heating", "target_temp_cooling"}
)
_REGISTER_STARTS = tuple(range(0, 33, 3))  # 0, 3, ..., 30: registers 0-32

_ADDED = (
    Register(
        "unit_id",
        _H,
        200,
        "Slave number",
        raw_min=1,
        raw_max=16,
        device_writable=True,
        poll=False,
        notes="From the MWH366 header. Reads 0 on the AXCR21V. Never written by the app.",
    ),
    Register(
        "supply_voltage",
        _I,
        30,
        "Supply voltage",
        unit="V",
        evidence=Evidence.COMMUNITY,
        notes="Older vendor table revision; reads about 231 V on the AXCR21V.",
    ),
    Register(
        "compressor_restart_delay",
        _I,
        31,
        "Compressor restart delay",
        unit="s",
        evidence=Evidence.COMMUNITY,
        notes="Older vendor table revision.",
    ),
)


def _from_mwh298(register: Register) -> Register:
    return replace(register, app_writable=register.app_writable and register.key in _INTENDED_WRITABLE, poll=True)


REGISTERS: tuple[Register, ...] = tuple(_from_mwh298(r) for r in mwh298.REGISTERS) + _ADDED

PROFILE = BoardProfile(
    key="mwh366",
    name="MWH366 / MWH367 / MWH381",
    boards=("MWH366", "MWH367", "MWH381"),
    example_models=("TiLAB TurboSilence AXCR21V",),
    default_unit_id=1,
    unit_id_range=(1, 16),
    read_rules=ReadRules(
        bit_count=48,
        bit_starts=(0, 48),
        register_max_count=8,
        register_fixed_count=False,
        register_starts=None,
        min_gap_s=0.06,
    ),
    registers=REGISTERS,
    value_names=mwh298.PROFILE.value_names,
    setpoint_by_operating_mode=mwh298.PROFILE.setpoint_by_operating_mode,
    faults=mwh298.PROFILE.faults,
    fault_block_start=mwh298.PROFILE.fault_block_start,
    probe_blocks=(
        BlockDef(_C, 0, 48),
        BlockDef(_D, 0, 48),
        BlockDef(_D, 48, 48),
        # 3-register blocks: on the reference unit no 8-register read was ever answered, 1 and 3 were.
        *(BlockDef(_H, s, 3) for s in (*_REGISTER_STARTS, 200)),
        *(BlockDef(_I, s, 3) for s in _REGISTER_STARTS),
    ),
    probe_extended_blocks=(),
    # The smallest plan of 3-register blocks covering every mapped register except the slave number.
    # No refusals are recorded on the reference unit, so the plan follows the mapped registers
    # rather than the 0-32 probe sweep.
    poll_blocks=(
        BlockDef(_C, 0, 48),
        BlockDef(_D, 0, 48),
        BlockDef(_D, 48, 48),
        *(BlockDef(_H, s, 3) for s in (0, 3, 6, 9, 17, 25)),
        *(BlockDef(_I, s, 3) for s in (0, 3, 6, 9, 12, 15, 18, 30)),
    ),
    text_fields=(),
    raw_fields=(),
    verification=Verification.VERIFIED,
    sources=("docs/hardware/mwh366-v9.md", "docs/boards/mwh366.md (probe observations)", "the mwh298 profile"),
)
