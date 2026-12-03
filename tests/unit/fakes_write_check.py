"""A fake pump for the write-check program: a register image that answers reads and single writes.

Faults are scripted per request index or per target, so a test can make the pump refuse a value,
time out, drop the connection, overwrite a value after it was accepted, or change a neighbour.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from types import SimpleNamespace
from typing import Any

from pymodbus.exceptions import ConnectionException, ModbusIOException

from app.modbus.model import BoardProfile, Table
from tests.unit.fakes import FakeClock

Image = dict[tuple[Table, int], int]


def image_from(profile: BoardProfile, values: dict[str, int] | None = None) -> Image:
    """Every register of every poll block at 0, then each register at its minimum, then `values`."""
    image: Image = {}
    for block in profile.poll_blocks:
        for address in range(block.start, block.start + block.count):
            image[(block.table, address)] = 0
    for register in profile.registers:
        if register.raw_min is not None:
            image[(register.table, register.address)] = register.raw_min
    for key, raw in (values or {}).items():
        register = profile.register(key)
        image[(register.table, register.address)] = raw
    return image


@dataclass
class FakePump:
    """Implements `WriteClient` over a register image."""

    clock: FakeClock
    image: Image
    refuse: Callable[[Table, int, int], int | None] = lambda t, a, v: None  # exception code, or None to accept
    after_write: Callable[[FakePump, Table, int, int], None] = lambda p, t, a, v: None  # side effects
    fail_at: dict[int, str] = field(default_factory=dict)  # request index -> "no_reply" | "lost" | "gateway"
    drop_writes: set[tuple[Table, int, int]] = field(default_factory=set)  # acknowledged but not applied
    revert_on_read: dict[tuple[Table, int], int] = field(default_factory=dict)  # after N reads, restore old value
    late: dict[tuple[Table, int, int], int] = field(default_factory=dict)  # write applied only after N reads
    drop_after_calls: int | None = None  # the connection silently drops once this many requests were made
    connected: bool = True
    calls: list[tuple[str, int, Any]] = field(default_factory=list)
    closed: int = 0
    _pending_revert: dict[tuple[Table, int], tuple[int, int]] = field(default_factory=dict)
    _pending_apply: dict[tuple[Table, int], tuple[int, int]] = field(default_factory=dict)

    def close(self) -> None:
        self.closed += 1

    def _fault(self) -> None:
        index = len(self.calls) - 1
        match self.fail_at.get(index):
            case "no_reply":
                raise ModbusIOException("no reply")
            case "lost":
                self.connected = False
                raise ConnectionException("lost")
            case "gateway":
                raise _GatewayError

    async def _read(self, name: str, table: Table, address: int, count: int) -> Any:
        self.calls.append((name, address, count))
        try:
            self._fault()
        except _GatewayError:
            return SimpleNamespace(isError=lambda: True, exception_code=0x0B)
        for target, (reads_left, old) in list(self._pending_revert.items()):
            if target[0] is table and address <= target[1] < address + count:
                if reads_left <= 0:
                    self.image[target] = old
                    del self._pending_revert[target]
                else:
                    self._pending_revert[target] = (reads_left - 1, old)
        for target, (reads_left, raw) in list(self._pending_apply.items()):
            if target[0] is table and address <= target[1] < address + count:
                if reads_left <= 1:
                    self.image[target] = raw
                    del self._pending_apply[target]
                else:
                    self._pending_apply[target] = (reads_left - 1, raw)
        values = [self.image.get((table, a), 0) for a in range(address, address + count)]
        if self.drop_after_calls is not None and len(self.calls) >= self.drop_after_calls:
            self.connected = False
        if table in (Table.COIL, Table.DISCRETE_INPUT):
            return SimpleNamespace(isError=lambda: False, bits=[bool(v) for v in values])
        return SimpleNamespace(isError=lambda: False, registers=values)

    async def _write(self, name: str, table: Table, address: int, raw: int) -> Any:
        self.calls.append((name, address, raw))
        try:
            self._fault()
        except _GatewayError:
            return SimpleNamespace(isError=lambda: True, exception_code=0x0B)
        code = self.refuse(table, address, raw)
        if code is not None:
            return SimpleNamespace(isError=lambda: True, exception_code=code)
        if (table, address, raw) in self.late:
            self._pending_apply[(table, address)] = (self.late[(table, address, raw)], raw)
        elif (table, address, raw) not in self.drop_writes:
            old = self.image.get((table, address), 0)
            self.image[(table, address)] = raw
            if (table, address) in self.revert_on_read:
                self._pending_revert[(table, address)] = (self.revert_on_read[(table, address)], old)
            self.after_write(self, table, address, raw)
        return SimpleNamespace(isError=lambda: False)

    async def read_coils(self, address: int, *, count: int, device_id: int) -> Any:
        return await self._read("read_coils", Table.COIL, address, count)

    async def read_discrete_inputs(self, address: int, *, count: int, device_id: int) -> Any:
        return await self._read("read_discrete_inputs", Table.DISCRETE_INPUT, address, count)

    async def read_holding_registers(self, address: int, *, count: int, device_id: int) -> Any:
        return await self._read("read_holding_registers", Table.HOLDING, address, count)

    async def read_input_registers(self, address: int, *, count: int, device_id: int) -> Any:
        return await self._read("read_input_registers", Table.INPUT, address, count)

    async def write_coil(self, address: int, value: bool, *, device_id: int) -> Any:
        return await self._write("write_coil", Table.COIL, address, int(value))

    async def write_register(self, address: int, value: int, *, device_id: int) -> Any:
        return await self._write("write_register", Table.HOLDING, address, value)

    def writes(self) -> list[tuple[str, int, Any]]:
        return [c for c in self.calls if c[0].startswith("write_")]


class _GatewayError(Exception):
    pass
