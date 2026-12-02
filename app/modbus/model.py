"""Types shared by every board profile: registers, read rules, faults and the profile itself.

Nothing here performs I/O. A `BoardProfile` is immutable and validates itself at
construction, so an inconsistent profile fails at import and cannot ship.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from enum import StrEnum


class Table(StrEnum):
    """The four Modbus data tables."""

    COIL = "coil"
    DISCRETE_INPUT = "discrete_input"
    INPUT = "input"
    HOLDING = "holding"


BIT_TABLES: frozenset[Table] = frozenset({Table.COIL, Table.DISCRETE_INPUT})


class Codec(StrEnum):
    """How a raw register value maps to an engineering value."""

    BOOL = "bool"
    RAW = "raw"
    TEMP_TYPE1 = "temp_type1"  # degC = (raw - 60) / 2
    TEMP_TYPE2 = "temp_type2"  # degC = raw / 2
    DECI = "deci"  # value = raw / 10


class Evidence(StrEnum):
    """Where an entry comes from. None of it is verified on the AXCR21V yet."""

    VENDOR_FIELD = "vendor+field"  # vendor protocol table, and used by a community implementation
    VENDOR = "vendor"  # vendor protocol table only
    COMMUNITY = "community"  # community implementation only; absent from the vendor table


READ_FUNCTION_CODE: dict[Table, int] = {
    Table.COIL: 0x01,
    Table.DISCRETE_INPUT: 0x02,
    Table.HOLDING: 0x03,
    Table.INPUT: 0x04,
}

WRITE_FUNCTION_CODE: dict[Table, int] = {
    Table.COIL: 0x05,
    Table.HOLDING: 0x06,
}


@dataclass(frozen=True, slots=True)
class Register:
    """One addressable point in a board's map."""

    key: str
    table: Table
    address: int
    name: str
    codec: Codec = Codec.RAW
    unit: str = ""
    raw_min: int | None = None
    raw_max: int | None = None
    raw_step: int = 1
    device_writable: bool = False
    app_writable: bool = False  # the *intended* allowlist; a profile must also be verified to allow it
    evidence: Evidence = Evidence.VENDOR
    notes: str = ""
    zero_means_unsupported: bool = False
    poll: bool = True  # False: not read each cycle (service parameter, or not reachable by the board's read shapes)

    def __post_init__(self) -> None:
        if self.address < 0:
            raise ValueError(f"{self.key}: negative address")
        if self.device_writable and self.table not in WRITE_FUNCTION_CODE:
            raise ValueError(f"{self.key}: {self.table} is a read-only table")
        if self.app_writable and not self.device_writable:
            raise ValueError(f"{self.key}: app_writable requires device_writable")
        if self.app_writable and self.table is Table.HOLDING and (self.raw_min is None or self.raw_max is None):
            raise ValueError(f"{self.key}: an app-writable holding register needs a raw range")
        if self.table in BIT_TABLES and self.codec is not Codec.BOOL:
            raise ValueError(f"{self.key}: bit tables use the bool codec")


class FaultKind(StrEnum):
    FAILURE = "failure"
    PROTECTION = "protection"  # the unit is protecting itself; not a device failure


@dataclass(frozen=True, slots=True)
class Fault:
    address: int
    code: str
    description: str
    kind: FaultKind = FaultKind.FAILURE
    short: str = ""  # one or two words for the Home Assistant text sensor


@dataclass(frozen=True, slots=True)
class BlockDef:
    """One read: a table, a first address and a count."""

    table: Table
    start: int
    count: int


@dataclass(frozen=True, slots=True)
class ReadRules:
    """What a board accepts as a read request."""

    bit_count: int  # bits per coil / discrete input read
    bit_starts: tuple[int, ...]
    register_max_count: int
    register_fixed_count: bool  # True: a register read is exactly register_max_count
    register_starts: Mapping[Table, tuple[int, ...]] | None  # None: any first address
    min_gap_s: float

    def count_allowed(self, block: BlockDef) -> bool:
        if block.table in BIT_TABLES:
            return block.count == self.bit_count
        if self.register_fixed_count:
            return block.count == self.register_max_count
        return 1 <= block.count <= self.register_max_count

    def start_allowed(self, block: BlockDef) -> bool:
        if block.table in BIT_TABLES:
            return block.start in self.bit_starts
        return self.register_starts is None or block.start in self.register_starts.get(block.table, ())

    def allows(self, block: BlockDef) -> bool:
        return self.count_allowed(block) and self.start_allowed(block)


@dataclass(frozen=True, slots=True)
class TextField:
    """A span of registers shown in the report outside the register table."""

    label: str
    table: Table
    first: int
    last: int  # inclusive; first == last for a raw field


class Verification(StrEnum):
    UNVERIFIED = "unverified"
    VERIFIED = "verified"


@dataclass(frozen=True, slots=True)
class BoardProfile:
    """Everything the app knows about one board family."""

    key: str
    name: str  # e.g. "MWH366 / MWH367 / MWH381"
    boards: tuple[str, ...]
    example_models: tuple[str, ...]
    default_unit_id: int
    unit_id_range: tuple[int, int]  # inclusive
    read_rules: ReadRules
    registers: tuple[Register, ...]
    value_names: Mapping[str, Mapping[int, str]]  # register key -> raw value -> name
    setpoint_by_operating_mode: Mapping[int, str]  # raw operating mode -> register key
    faults: Mapping[int, Fault]  # discrete input address -> fault
    fault_block_start: int | None
    probe_blocks: tuple[BlockDef, ...]
    probe_extended_blocks: tuple[BlockDef, ...]
    poll_blocks: tuple[BlockDef, ...]  # the ordered reads of one poll cycle
    text_fields: tuple[TextField, ...]  # rendered as text, two renderings
    raw_fields: tuple[TextField, ...]  # labelled raw values not in `registers`
    verification: Verification
    sources: tuple[str, ...]

    def __post_init__(self) -> None:
        keys = [r.key for r in self.registers]
        if len(set(keys)) != len(keys):
            dup = sorted({k for k in keys if keys.count(k) > 1})
            raise ValueError(f"{self.key}: duplicate register key {dup}")
        places = [(r.table, r.address) for r in self.registers]
        if len(set(places)) != len(places):
            dup_places = sorted({f"{t.value} {a}" for t, a in places if places.count((t, a)) > 1})
            raise ValueError(f"{self.key}: duplicate register address {dup_places}")

        for block in self.probe_blocks:
            if not self.read_rules.allows(block):
                raise ValueError(f"{self.key}: probe block {block} breaks the read rules")
        for block in self.probe_extended_blocks:
            if not self.read_rules.count_allowed(block):
                raise ValueError(f"{self.key}: extended probe block {block} has a count the read rules forbid")

        for block in self.poll_blocks:
            if not self.read_rules.allows(block):
                raise ValueError(f"{self.key}: poll block {block} breaks the read rules")
        for register in self.registers:
            if register.poll and not self.covered_by_poll(register):
                raise ValueError(f"{self.key}: register '{register.key}' is not covered by the poll plan")
            if register.app_writable and not self.covered_by_poll(register):
                raise ValueError(f"{self.key}: writable register '{register.key}' is not covered by the poll plan")

        known = set(keys)
        for key in self.value_names:
            if key not in known:
                raise ValueError(f"{self.key}: value names refer to unknown register '{key}'")
        for key in self.setpoint_by_operating_mode.values():
            if key not in known:
                raise ValueError(f"{self.key}: setpoint mapping refers to unknown register '{key}'")
        for field in (*self.text_fields, *self.raw_fields):
            if field.first > field.last:
                raise ValueError(f"{self.key}: field '{field.label}' has first > last")
            if field.table in BIT_TABLES:
                raise ValueError(f"{self.key}: field '{field.label}' is on a bit table")

        if self.faults:
            if self.fault_block_start is None:
                raise ValueError(f"{self.key}: faults defined without a fault block start")
            low, high = self.fault_block_start, self.fault_block_start + self.read_rules.bit_count - 1
            for address in self.faults:
                if not low <= address <= high:
                    raise ValueError(f"{self.key}: fault address {address} is outside {low}..{high}")

        low_id, high_id = self.unit_id_range
        if not low_id <= self.default_unit_id <= high_id:
            raise ValueError(f"{self.key}: default unit id {self.default_unit_id} is outside {low_id}..{high_id}")

    def register(self, key: str) -> Register:
        """The register with this key; KeyError if the profile does not define it."""
        for register in self.registers:
            if register.key == key:
                return register
        raise KeyError(key)

    def has(self, key: str) -> bool:
        return any(r.key == key for r in self.registers)

    def by_table(self, table: Table) -> tuple[Register, ...]:
        """All registers of one table, in address order."""
        return tuple(sorted((r for r in self.registers if r.table is table), key=lambda r: r.address))

    def at(self, table: Table, address: int) -> Register | None:
        for register in self.registers:
            if register.table is table and register.address == address:
                return register
        return None

    def poll_block_for(self, register: Register) -> BlockDef | None:
        """The first poll-plan block that covers this register, or None."""
        for block in self.poll_blocks:
            if block.table is register.table and block.start <= register.address < block.start + block.count:
                return block
        return None

    def covered_by_poll(self, register: Register) -> bool:
        return self.poll_block_for(register) is not None

    @property
    def intended_writable_keys(self) -> frozenset[str]:
        return frozenset(r.key for r in self.registers if r.app_writable)

    def may_write(self, key: str) -> bool:
        """True only when the profile is verified and the register is on its intended allowlist."""
        return self.verification is Verification.VERIFIED and key in self.intended_writable_keys
