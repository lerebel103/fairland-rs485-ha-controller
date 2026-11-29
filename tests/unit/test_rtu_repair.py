"""Restoring a lost leading unit-id byte on RTU replies (probe only, opt-in)."""

import pytest
from hypothesis import given
from hypothesis import strategies as st
from pymodbus.framer import FramerRTU
from pymodbus.pdu import DecodePDU

from app.modbus.rtu_repair import UnitIdRestorer, crc16, expected_reply_len


def frame(*body: int) -> bytes:
    data = bytes(body)
    return data + crc16(data)


READ_HOLDING_0_X3 = frame(1, 3, 0, 0, 0, 3)
REPLY_X3 = frame(1, 3, 6, 0, 0, 0, 0, 0, 112)  # values 0, 0, 112, as seen on the reference unit
READ_COILS = frame(1, 1, 0, 0, 0, 48)
REPLY_COILS = frame(1, 1, 6, 1, 0, 1, 0, 1, 0)


def restorer_after(request: bytes) -> UnitIdRestorer:
    r = UnitIdRestorer()
    assert r(True, request) == request
    return r


def test_crc_matches_a_known_frame():
    assert frame(1, 3, 0, 0, 0, 8).hex(" ") == "01 03 00 00 00 08 44 0c"


@pytest.mark.parametrize(
    ("request_", "length"),
    [(READ_HOLDING_0_X3, 11), (frame(1, 4, 0, 0, 0, 8), 21), (READ_COILS, 11), (frame(1, 2, 0, 48, 0, 48), 11)],
)
def test_expected_reply_len(request_, length):
    assert expected_reply_len(request_) == length


@pytest.mark.parametrize(
    "request_", [frame(1, 6, 0, 1, 0, 1), frame(1, 5, 0, 0, 0xFF, 0), b"\x01\x03", READ_HOLDING_0_X3[:-1] + b"\x00"]
)
def test_non_reads_and_bad_requests_have_no_expected_reply(request_):
    assert expected_reply_len(request_) is None


def test_a_complete_reply_passes_unchanged():
    r = restorer_after(READ_HOLDING_0_X3)
    assert r(False, REPLY_X3) == REPLY_X3
    assert r.restored == 0


def test_a_reply_missing_its_unit_id_is_restored():
    r = restorer_after(READ_HOLDING_0_X3)
    assert r(False, REPLY_X3[1:]) == REPLY_X3
    assert r.restored == 1


def test_a_coil_reply_missing_its_unit_id_is_restored_although_it_starts_with_01():
    r = restorer_after(READ_COILS)
    assert r(False, REPLY_COILS[1:]) == REPLY_COILS
    assert r.restored == 1


def test_an_exception_reply_missing_its_unit_id_is_restored():
    exception = frame(1, 0x83, 2)
    r = restorer_after(READ_HOLDING_0_X3)
    assert r(False, exception[1:]) == exception
    assert r.restored == 1


def test_a_complete_exception_reply_passes_unchanged():
    exception = frame(1, 0x83, 2)
    r = restorer_after(READ_HOLDING_0_X3)
    assert r(False, exception) == exception
    assert r.restored == 0


@pytest.mark.parametrize(
    "reply",
    [
        bytes.fromhex("20 10 10 10 10 10 10 17 52 fd"),  # bit-shifted garbage seen on the reference unit
        REPLY_X3[1:-1] + bytes([REPLY_X3[-1] ^ 1]),  # right length, bad CRC
        frame(1, 4, 6, 0, 0, 0, 0, 0, 112)[1:],  # valid frame for another function
        frame(1, 3, 4, 0, 0, 0, 0, 0, 112)[1:],  # right length, wrong byte count field
    ],
)
def test_anything_else_is_not_restored(reply):
    r = restorer_after(READ_HOLDING_0_X3)
    assert r(False, reply) == reply
    assert r.restored == 0


def test_a_reply_still_arriving_is_held_back():
    r = restorer_after(READ_HOLDING_0_X3)
    assert r(False, REPLY_X3[1:6]) == b""
    assert r(False, REPLY_X3[1:]) == REPLY_X3


def test_only_one_restore_per_request():
    r = restorer_after(READ_HOLDING_0_X3)
    r(False, REPLY_X3[1:])
    assert r(False, REPLY_X3[1:]) == REPLY_X3[1:]
    assert r.restored == 1


def test_nothing_is_changed_before_any_request():
    assert UnitIdRestorer()(False, REPLY_X3[1:]) == REPLY_X3[1:]


def test_the_restored_frame_decodes_with_pymodbus():
    r = restorer_after(READ_HOLDING_0_X3)
    used, dev_id, _, pdu = FramerRTU(DecodePDU(False)).decode(r(False, REPLY_X3[1:]))
    assert (used, dev_id, pdu) == (11, 1, REPLY_X3[1:-2])


@given(st.binary(min_size=1, max_size=30))
def test_property_a_restore_always_yields_a_frame_valid_for_the_request(reply):
    r = restorer_after(READ_HOLDING_0_X3)
    out = r(False, reply)
    if r.restored:
        assert out[0] == 1 and out[1] in (3, 0x83) and crc16(out[:-2]) == out[-2:]
        assert out[1:] == reply
    else:
        assert out in (reply, b"")
