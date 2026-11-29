"""Tests for fault block decoding."""

import pytest

from app.modbus.boards import mwh298
from app.modbus.faults import FAULT_BLOCK_SIZE, decode_faults

FAULTS = mwh298.PROFILE.faults
START = mwh298.PROFILE.fault_block_start


def _bits(*addresses: int) -> list[bool]:
    bits = [False] * FAULT_BLOCK_SIZE
    for address in addresses:
        bits[address - START] = True
    return bits


def test_no_faults():
    assert decode_faults(_bits(), FAULTS, START) == []


def test_known_faults_in_address_order():
    assert [f.code for f in decode_faults(_bits(81, 51), FAULTS, START)] == ["E3", "F1"]


def test_reserved_bit_is_reported_not_dropped():
    (fault,) = decode_faults(_bits(60), FAULTS, START)
    assert fault.address == 60
    assert "Unknown" in fault.description


def test_empty_table_reports_every_set_bit_as_unknown():
    (fault,) = decode_faults(_bits(51), {}, START)
    assert fault.code == "DI51"


def test_start_offsets_the_addresses():
    (fault,) = decode_faults([True] + [False] * 47, {}, 100)
    assert fault.address == 100


def test_short_read_is_rejected():
    with pytest.raises(ValueError):
        decode_faults([False] * 8, FAULTS, START)
