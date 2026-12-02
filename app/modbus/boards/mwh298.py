"""Board profile for the Fairland MWH216 / MWH298 control boards.

The register map was built from the vendor protocol for these boards and from
community implementations. Provenance of every entry is recorded in
`docs/boards/mwh298.md`. Nothing here performs I/O.
"""

from __future__ import annotations

from dataclasses import replace

from app.modbus.model import (
    BlockDef,
    BoardProfile,
    Codec,
    Evidence,
    Fault,
    FaultKind,
    ReadRules,
    Register,
    Table,
    TextField,
    Verification,
)


def _coil(key: str, address: int, name: str, **kw) -> Register:
    return Register(key, Table.COIL, address, name, codec=Codec.BOOL, device_writable=True, **kw)


def _di(key: str, address: int, name: str, **kw) -> Register:
    return Register(key, Table.DISCRETE_INPUT, address, name, codec=Codec.BOOL, **kw)


def _hr(key: str, address: int, name: str, raw_min: int, raw_max: int, **kw) -> Register:
    return Register(key, Table.HOLDING, address, name, raw_min=raw_min, raw_max=raw_max, device_writable=True, **kw)


def _ir(key: str, address: int, name: str, **kw) -> Register:
    return Register(key, Table.INPUT, address, name, **kw)


_FIELD = Evidence.VENDOR_FIELD
_T1 = Codec.TEMP_TYPE1
_T2 = Codec.TEMP_TYPE2

_MAP: tuple[Register, ...] = (
    # ---- Coils (read 0x01, write 0x05) ----
    _coil("power", 0, "Power switch", app_writable=True, evidence=_FIELD),
    _coil("forced_defrost", 1, "Compulsory defrosting", notes="Write 1 to enter. Not written by the app."),
    _coil(
        "factory_reset",
        2,
        "Restore factory values",
        notes="Marked reserved by the vendor. Never write.",
    ),
    # ---- Discrete inputs (read 0x02) ----
    _di("running", 0, "On/off state", evidence=_FIELD),
    _di("defrosting", 1, "Defrosting"),
    _di("din1", 2, "Digital input DIN1", notes="Function unverified."),
    _di("din2", 3, "Digital input DIN2", notes="Function unverified."),
    _di("din3", 4, "Digital input DIN3", notes="Function unverified."),
    _di("din4", 5, "Digital input DIN4", notes="Function unverified."),
    _di("din5", 6, "Digital input DIN5", notes="Function unverified."),
    _di("out1", 7, "Output OUT1", notes="Function unverified."),
    _di("out2", 8, "Output OUT2", notes="Function unverified."),
    _di("out3", 9, "Output OUT3", notes="Function unverified."),
    _di("out4", 10, "Output OUT4", notes="Function unverified."),
    _di("out5", 11, "Output OUT5", notes="Function unverified."),
    _di("out6", 12, "Output OUT6", notes="Function unverified."),
    _di("out7", 13, "Output OUT7", notes="Function unverified."),
    _di("out8", 14, "Output OUT8", notes="Function unverified."),
    _di("out9", 15, "Output OUT9", notes="Function unverified."),
    _di(
        "fault_indicator",
        16,
        "Malfunction / protection indicator",
        evidence=_FIELD,
        notes="Some boards leave this at 0; combine with the fault block (48-95).",
    ),
    _di("compressor_demand", 17, "Compressor running demand"),
    # ---- Holding registers (read 0x03, write 0x06) ----
    _hr(
        "operating_mode",
        0,
        "Function selection",
        0,
        2,
        app_writable=True,
        evidence=_FIELD,
        notes="0 auto, 1 heating, 2 cooling.",
    ),
    _hr(
        "power_mode",
        1,
        "Working mode selection",
        0,
        3,
        app_writable=True,
        evidence=_FIELD,
        notes="0 smart, 1 silence, 2 super silence (community), 3 turbo (not on all models).",
    ),
    _hr(
        "target_temp_auto",
        2,
        "Auto mode target temperature",
        84,
        140,
        raw_step=2,
        codec=_T1,
        unit="°C",
        app_writable=True,
        evidence=_FIELD,
    ),  # fmt: skip
    _hr(
        "target_temp_heating",
        3,
        "Heating mode target temperature",
        96,
        140,
        raw_step=2,
        codec=_T1,
        unit="°C",
        app_writable=True,
        evidence=_FIELD,
    ),  # fmt: skip
    _hr(
        "target_temp_cooling",
        4,
        "Cooling mode target temperature",
        84,
        120,
        raw_step=2,
        codec=_T1,
        unit="°C",
        app_writable=True,
        evidence=_FIELD,
    ),  # fmt: skip
    _hr(
        "pump_mode",
        5,
        "Water pump working mode (P0)",
        0,
        2,
        notes="0 continuous, 1 water temperature control, 2 time / water temperature control.",
    ),  # fmt: skip
    _hr("pump_time", 6, "Water pump working time (P1)", 10, 120, raw_step=5, unit="min"),
    _hr("defrost_interval", 7, "Compressor run time before defrost", 30, 90, unit="min"),
    _hr("defrost_entry_temp", 8, "Defrost entry temperature (P3)", 26, 60, raw_step=2, codec=_T1, unit="°C"),
    _hr("defrost_max_time", 9, "Maximum defrost run time (P4)", 1, 12, unit="min"),
    _hr("defrost_exit_temp", 10, "Defrost exit temperature (P5)", 76, 120, raw_step=2, codec=_T1, unit="°C"),
    _hr("eev_superheat_heating", 17, "Expansion valve superheat, heating", 40, 100, raw_step=2, codec=_T1, unit="°C"),
    _hr("eev_superheat_cooling", 18, "Expansion valve superheat, cooling", 40, 100, raw_step=2, codec=_T1, unit="°C"),
    _hr("power_off_memory", 25, "Power-off restart memory", 0, 1, notes="1 restores the pre-power-down state."),
    # ---- Input registers (read 0x04) ----
    _ir("compressor_speed_pct", 0, "Compressor running speed", unit="%", evidence=_FIELD),
    _ir("compressor_target_freq", 1, "Compressor target frequency", unit="Hz"),
    _ir("pfc_voltage", 2, "PFC voltage", unit="V", evidence=_FIELD),
    _ir("inlet_temp", 3, "Water inlet temperature (AIN1)", codec=_T1, unit="°C", evidence=_FIELD),
    _ir("outlet_temp", 4, "Water outlet temperature (AIN2)", codec=_T1, unit="°C", evidence=_FIELD),
    _ir("ambient_temp", 5, "Ambient temperature (AIN7)", codec=_T1, unit="°C", evidence=_FIELD),
    _ir("exhaust_temp", 6, "Gas exhaust temperature (AIN5)", codec=_T2, unit="°C"),
    _ir("evaporator_coil_temp", 7, "Outer coil temperature, evaporator (AIN3)", codec=_T1, unit="°C"),
    _ir("suction_temp", 8, "Gas return temperature (AIN6)", codec=_T1, unit="°C"),
    _ir(
        "exchanger_coil_temp", 9, "Inner coil temperature, heat exchanger (AIN4)", codec=_T1, unit="°C", evidence=_FIELD
    ),  # fmt: skip
    _ir("compressor_freq", 10, "Compressor frequency", unit="Hz", evidence=_FIELD),
    _ir("compressor_current", 11, "Compressor current", codec=Codec.DECI, unit="A", evidence=_FIELD),
    _ir("cooling_plate_temp", 12, "Cooling plate temperature", codec=_T2, unit="°C"),
    _ir("eev_opening", 13, "Expansion valve opening"),
    _ir("fan_speed", 14, "DC fan motor speed", unit="RPM"),
    _ir(
        "auto_temp_min",
        15,
        "Auto setpoint lower limit",
        codec=_T1,
        unit="°C",
        evidence=Evidence.COMMUNITY,
        zero_means_unsupported=True,
        notes="InverX only; reads 0 where unsupported.",
    ),  # fmt: skip
    _ir(
        "auto_temp_max",
        16,
        "Auto setpoint upper limit",
        codec=_T1,
        unit="°C",
        evidence=Evidence.COMMUNITY,
        zero_means_unsupported=True,
        notes="InverX only; reads 0 where unsupported.",
    ),  # fmt: skip
    _ir(
        "heating_temp_min",
        17,
        "Heating setpoint lower limit",
        codec=_T1,
        unit="°C",
        evidence=Evidence.COMMUNITY,
        zero_means_unsupported=True,
        notes="InverX only; reads 0 where unsupported.",
    ),  # fmt: skip
    _ir(
        "heating_temp_max",
        18,
        "Heating setpoint upper limit",
        codec=_T1,
        unit="°C",
        evidence=Evidence.COMMUNITY,
        zero_means_unsupported=True,
        notes="InverX only; reads 0 where unsupported.",
    ),  # fmt: skip
    _ir(
        "cooling_temp_min",
        19,
        "Cooling setpoint lower limit",
        codec=_T1,
        unit="°C",
        evidence=Evidence.COMMUNITY,
        zero_means_unsupported=True,
        notes="InverX only; reads 0 where unsupported.",
    ),  # fmt: skip
    _ir(
        "cooling_temp_max",
        20,
        "Cooling setpoint upper limit",
        codec=_T1,
        unit="°C",
        evidence=Evidence.COMMUNITY,
        zero_means_unsupported=True,
        notes="InverX only; reads 0 where unsupported.",
    ),  # fmt: skip
)


_P = FaultKind.PROTECTION

# The vendor's fixed read shapes cannot reach these (holding 25, and the InverX-only setpoint limits,
# which only the probe's --extended flag reads), so the poll plan leaves them out.
_NOT_POLLED = frozenset(
    {
        "power_off_memory",
        "auto_temp_min",
        "auto_temp_max",
        "heating_temp_min",
        "heating_temp_max",
        "cooling_temp_min",
        "cooling_temp_max",
    }
)
REGISTERS: tuple[Register, ...] = tuple(replace(r, poll=False) if r.key in _NOT_POLLED else r for r in _MAP)

FAULTS: dict[int, Fault] = {
    f.address: f
    for f in (
        Fault(48, "E0", "Unknown code E0 (not in the manufacturer list)", short="unknown"),
        Fault(49, "E1", "High pressure protection", short="high pressure"),
        Fault(50, "E2", "Low pressure protection", short="low pressure"),
        Fault(51, "E3", "No water flow", _P, short="no flow"),
        Fault(52, "E4", "3 phase sequence protection (three phase only)", short="phase sequence"),
        Fault(53, "E5", "Power abnormal", _P, short="power supply"),
        Fault(54, "E6", "Insufficient water flow or pump blocked", _P, short="low flow"),
        Fault(55, "E7", "Water outlet temperature too high or too low", short="outlet temp"),
        Fault(56, "E8", "High exhaust temperature protection", short="high exhaust"),
        Fault(57, "E9", "Unknown code E9 (not in the manufacturer list)", short="unknown"),
        Fault(58, "EA", "Evaporator overheat protection (cooling mode only)", short="evap overheat"),
        Fault(59, "Eb", "Ambient temperature too high or too low", _P, short="ambient temp"),
        Fault(61, "Ed", "Anti-freezing reminder", _P, short="anti-freeze"),
        Fault(64, "P0", "Controller communication failure", short="comms"),
        Fault(65, "P1", "Water inlet temperature sensor failure", short="inlet sensor"),
        Fault(66, "P2", "Water outlet temperature sensor failure", short="outlet sensor"),
        Fault(67, "P3", "Gas exhaust temperature sensor failure", short="exhaust sensor"),
        Fault(68, "P4", "Evaporator coil pipe temperature sensor failure", short="evap sensor"),
        Fault(69, "P5", "Gas return temperature sensor failure", short="return sensor"),
        Fault(70, "P6", "Cooling coil pipe temperature sensor failure", short="coil sensor"),
        Fault(71, "P7", "Ambient temperature sensor failure", short="ambient sensor"),
        Fault(72, "P8", "Cooling plate sensor failure", short="plate sensor"),
        Fault(73, "P9", "Current sensor failure", short="current sensor"),
        Fault(74, "PA", "Restart memory failure", short="restart memory"),
        Fault(80, "F0", "Unknown code F0 (not in the manufacturer list)", short="unknown"),
        Fault(81, "F1", "Compressor drive module failure", short="drive module"),
        Fault(82, "F2", "PFC module failure", short="PFC module"),
        Fault(83, "F3", "Compressor start failure", short="start failure"),
        Fault(84, "F4", "Compressor running failure", short="run failure"),
        Fault(85, "F5", "Inverter board over-current protection", short="inverter overcurrent"),
        Fault(86, "F6", "Inverter board overheat protection", short="inverter overheat"),
        Fault(87, "F7", "Current protection", short="current"),
        Fault(88, "F8", "Cooling plate overheat protection", short="plate overheat"),
        Fault(89, "F9", "Fan motor failure", short="fan motor"),
        Fault(90, "FA", "PFC module over-current protection", short="PFC overcurrent"),
        Fault(91, "Fb", "Power filter plate no-power protection", short="filter board"),
    )
}

_H, _I, _C, _D = Table.HOLDING, Table.INPUT, Table.COIL, Table.DISCRETE_INPUT

PROFILE = BoardProfile(
    key="mwh298",
    name="MWH216 / MWH298",
    boards=("MWH216", "MWH298"),
    example_models=("Fairland InverX", "Fairland Inverter Plus", "Pool Systems IPS Pro"),
    default_unit_id=1,
    unit_id_range=(1, 247),
    read_rules=ReadRules(
        bit_count=48,
        bit_starts=(0, 48),
        register_max_count=3,
        register_fixed_count=True,
        register_starts={_H: (0, 3, 6, 9, 12, 15, 18), _I: (0, 3, 6, 9, 12)},
        min_gap_s=0.06,
    ),
    registers=REGISTERS,
    value_names={
        "operating_mode": {0: "auto", 1: "heating", 2: "cooling"},
        "power_mode": {0: "smart", 1: "silence", 2: "super silence", 3: "turbo"},
    },
    setpoint_by_operating_mode={0: "target_temp_auto", 1: "target_temp_heating", 2: "target_temp_cooling"},
    faults=FAULTS,
    fault_block_start=48,
    probe_blocks=(
        BlockDef(_C, 0, 48),
        BlockDef(_D, 0, 48),
        BlockDef(_D, 48, 48),
        *(BlockDef(_H, s, 3) for s in (0, 3, 6, 9, 12, 15, 18)),
        *(BlockDef(_I, s, 3) for s in (0, 3, 6, 9, 12)),
    ),
    poll_blocks=(
        BlockDef(_C, 0, 48),
        BlockDef(_D, 0, 48),
        BlockDef(_D, 48, 48),
        *(BlockDef(_H, s, 3) for s in (0, 3, 6, 9, 12, 15, 18)),
        *(BlockDef(_I, s, 3) for s in (0, 3, 6, 9, 12)),
    ),
    probe_extended_blocks=(
        BlockDef(_H, 24, 3),
        *(BlockDef(_I, s, 3) for s in (15, 18, 21, 24, 27, 30)),
    ),
    text_fields=(
        TextField("board version (unverified)", _I, 21, 25),
        TextField("model code (unverified)", _I, 26, 29),
    ),
    raw_fields=(
        TextField("supply voltage (unverified)", _I, 30, 30),
        TextField("compressor restart delay s (unverified)", _I, 31, 31),
    ),
    verification=Verification.UNVERIFIED,
    sources=(
        "Fairland MWH216 / MWH298 Modbus protocol",
        "community implementations listed in docs/boards/mwh298.md",
    ),
)
