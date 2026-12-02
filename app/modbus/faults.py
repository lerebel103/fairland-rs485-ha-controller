"""Decoding of fault and protection bits read from a board's fault block."""

from __future__ import annotations

from collections.abc import Mapping, Sequence

from app.modbus.model import Fault

FAULT_BLOCK_SIZE = 48


def decode_faults(bits: Sequence[bool], faults: Mapping[int, Fault], start: int) -> list[Fault]:
    """Return the active faults from one read of the fault block that begins at `start`.

    A set bit at an address the table does not define is reported as an unknown
    fault so that it is never silently dropped.
    """
    if len(bits) < FAULT_BLOCK_SIZE:
        raise ValueError(f"expected {FAULT_BLOCK_SIZE} bits, got {len(bits)}")
    active: list[Fault] = []
    for offset in range(FAULT_BLOCK_SIZE):
        if not bits[offset]:
            continue
        address = start + offset
        active.append(
            faults.get(address)
            or Fault(address, f"DI{address}", f"Unknown fault at discrete input {address}", short="unknown")
        )
    return active
