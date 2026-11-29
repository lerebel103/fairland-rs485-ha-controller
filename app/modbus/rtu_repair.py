"""Restore a lost leading unit-id byte on RTU replies (probe only, opt-in).

Some transparent gateways start listening a moment after the pump starts its reply
and drop the first byte, which is always the unit id. `UnitIdRestorer` is a pymodbus
`trace_packet` hook. It puts the unit id back only when the result is exactly the reply
expected for the request just sent: same function code (or its exception), the byte
count the request implies, and a valid CRC over the whole restored frame. Anything
else is passed through unchanged, so a damaged reply still fails.
"""

from __future__ import annotations

_READ_FUNCTIONS = frozenset({0x01, 0x02, 0x03, 0x04})
_EXCEPTION_FRAME_LEN = 5  # unit, function | 0x80, code, crc lo, crc hi


def crc16(data: bytes) -> bytes:
    """Modbus RTU CRC, low byte first."""
    crc = 0xFFFF
    for byte in data:
        crc ^= byte
        for _ in range(8):
            crc = (crc >> 1) ^ 0xA001 if crc & 1 else crc >> 1
    return bytes([crc & 0xFF, crc >> 8])


def _crc_ok(frame: bytes) -> bool:
    return len(frame) >= 4 and crc16(frame[:-2]) == frame[-2:]


def expected_reply_len(request: bytes) -> int | None:
    """Length of a normal reply to an RTU read request, or None if it is not a read request."""
    if len(request) != 8 or request[1] not in _READ_FUNCTIONS or not _crc_ok(request):
        return None
    count = request[4] << 8 | request[5]
    data_len = (count + 7) // 8 if request[1] in (0x01, 0x02) else 2 * count
    return 3 + data_len + 2


class UnitIdRestorer:
    """pymodbus `trace_packet` hook. `restored` counts the replies it repaired."""

    def __init__(self) -> None:
        self._request: bytes | None = None
        self.restored = 0

    def __call__(self, sending: bool, data: bytes) -> bytes:
        if sending:
            self._request = data
            return data
        request = self._request
        expected = expected_reply_len(request) if request is not None else None
        if request is None or expected is None:
            return data
        unit, function = request[0], request[1]

        if len(data) == expected - 1 and data[0] == function and data[1] == expected - 5:
            fixed = bytes([unit]) + data
            if _crc_ok(fixed):
                return self._restored(fixed)
        if len(data) == _EXCEPTION_FRAME_LEN - 1 and data[0] == function | 0x80:
            fixed = bytes([unit]) + data
            if _crc_ok(fixed):
                return self._restored(fixed)

        # Hold back a reply that is still arriving, so the decoder does not discard it as garbage.
        # This also holds back unrelated fragments; that is harmless, because pymodbus clears its
        # receive buffer before the next request, and the current request then times out.
        complete_exception = len(data) >= _EXCEPTION_FRAME_LEN and data[1] == function | 0x80
        if len(data) < expected - 1 and not complete_exception:
            return b""
        return data

    def _restored(self, frame: bytes) -> bytes:
        self.restored += 1
        self._request = None
        return frame
