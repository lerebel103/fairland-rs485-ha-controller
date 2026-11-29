"""A fixed mwh298 probe run as plain data, used to pin the report text.

It has no imports from `app`, so the same rows can drive any version of the report code.
"""

from __future__ import annotations

_HOLDING = {0: 1, 1: 3, 2: 112, 3: 112, 4: 100, 13: 7}
_INPUT = {
    0: 50,
    2: 238,
    3: 108,
    4: 112,
    5: 96,
    6: 300,
    11: 53,
    15: 0,
    16: 84,
    21: ord("V"),
    22: ord("1"),
    23: ord("."),
    24: ord("0"),
    25: ord("2"),
    26: ord("A"),
    27: ord("C"),
    28: 0x4132,
    29: 0x0031,
    30: 238,
    31: 5,
}

STANDARD = (
    [("coil", 0, 48), ("discrete_input", 0, 48), ("discrete_input", 48, 48)]
    + [("holding", a, 3) for a in (0, 3, 6, 9, 12, 15, 18)]
    + [("input", a, 3) for a in (0, 3, 6, 9, 12)]
)
EXTENDED = [("holding", 24, 3)] + [("input", a, 3) for a in (15, 18, 21, 24, 27, 30)]


def _bits(table: str, start: int) -> tuple[int, ...]:
    ones = {
        ("coil", 0): {0, 5, 9},
        ("discrete_input", 0): {0, 1, 16},
        ("discrete_input", 48): {3, 12, 33},  # E3, unknown 60, F1
    }[(table, start)]
    return tuple(1 if i in ones else 0 for i in range(48))


def rows() -> list[dict]:
    """One dict per block: table, start, count, extended, outcome, values, reason, exception_code."""
    out = []
    for extended, plan in ((False, STANDARD), (True, EXTENDED)):
        for table, start, count in plan:
            row = {
                "table": table,
                "start": start,
                "count": count,
                "extended": extended,
                "outcome": "ok",
                "values": None,
                "reason": None,
                "exception_code": None,
            }
            if table in ("coil", "discrete_input"):
                row["values"] = _bits(table, start)
            else:
                data = _HOLDING if table == "holding" else _INPUT
                row["values"] = tuple(data.get(start + i, 0) for i in range(count))
            key = (table, start, extended)
            if key == ("holding", 15, False):
                row.update(outcome="refused", values=None, exception_code=2)
            elif key == ("input", 12, False):
                row.update(outcome="failed", values=None, reason="no_reply")
            elif key == ("input", 24, True):
                row.update(outcome="failed", values=None, reason="gateway_exception", exception_code=0x0B)
            elif key == ("input", 27, True):
                row.update(outcome="not_attempted", values=None)
            out.append(row)
    return out
