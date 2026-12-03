"""The write-check sender (write-check W2). No network, no hardware."""

from __future__ import annotations

import ast
import asyncio
from pathlib import Path

import pytest

from app.modbus import write_check_link
from app.modbus.model import Table
from app.modbus.readonly_link import QUIET_AFTER_FAILURE_S, BlockSpec, FailReason, Outcome
from app.modbus.write_check_link import FUNCTION_CODES, WriteCheckLink
from tests.unit.fakes import FakeClock, FakeWritableClient, ack, error, lost, no_reply, registers

C, H, INP = Table.COIL, Table.HOLDING, Table.INPUT
HOLD = BlockSpec(H, 0, 3)
COILS = BlockSpec(C, 0, 48)


def make(actions, *, order_matched=False, clock=None):
    clock = clock or FakeClock()
    client = FakeWritableClient(clock, actions)
    link = WriteCheckLink(
        client,
        unit_id=1,
        read_blocks=frozenset({HOLD, COILS}),
        write_targets={(C, 0): frozenset({0, 1}), (H, 1): frozenset({0, 1, 2, 3})},
        min_gap_s=0.06,
        sleep=clock.sleep,
        monotonic=clock.monotonic,
        order_matched=order_matched,
    )
    return link, client, clock


def run(coro):
    return asyncio.run(coro)


def test_reads_an_allowed_block():
    link, client, _ = make([registers([1, 2, 3])])
    result = run(link.read_block(HOLD))
    assert (result.outcome, result.values) == (Outcome.OK, (1, 2, 3))
    assert client.calls[0].method == "read_holding_registers"


def test_refuses_a_block_outside_the_poll_plan_and_sends_nothing():
    link, client, _ = make([])
    with pytest.raises(ValueError):
        run(link.read_block(BlockSpec(INP, 0, 3)))
    assert client.calls == []


@pytest.mark.parametrize(("table", "address"), [(H, 0), (H, 200), (C, 1), (H, 2)])
def test_refuses_a_write_outside_the_targets_and_sends_nothing(table, address):
    link, client, _ = make([])
    with pytest.raises(ValueError):
        run(link.write(table, address, 1))
    assert client.calls == []


@pytest.mark.parametrize("raw", [2, -1])
def test_coil_write_needs_zero_or_one(raw):
    link, client, _ = make([])
    with pytest.raises(ValueError):
        run(link.write(C, 0, raw))
    assert client.calls == []


@pytest.mark.parametrize("raw", [4, 0x10000, -1])
def test_a_raw_value_outside_the_target_range_is_refused_and_nothing_sent(raw):
    link, client, _ = make([])
    with pytest.raises(ValueError):
        run(link.write(H, 1, raw))
    assert client.calls == []


def test_connected_reflects_a_silently_dropped_client():
    link, client, _ = make([])
    assert link.connected
    client.connected = False
    assert not link.connected
    assert not link.connection_lost


def test_a_read_only_table_cannot_be_a_target():
    with pytest.raises(ValueError):
        WriteCheckLink(
            FakeWritableClient(FakeClock()),
            unit_id=1,
            read_blocks=frozenset(),
            write_targets={(INP, 0): frozenset({0})},
            min_gap_s=0.06,
        )


def test_coil_write_uses_function_05_and_holding_write_06():
    link, client, _ = make([ack(), ack()])
    assert run(link.write(C, 0, 1)).outcome is Outcome.OK
    assert run(link.write(H, 1, 3)).outcome is Outcome.OK
    assert [(c.method, c.address, c.value) for c in client.calls] == [
        ("write_coil", 0, True),
        ("write_register", 1, 3),
    ]
    assert [r["function_code"] for r in link.requests] == [5, 6]


def test_requests_are_spaced_by_the_minimum_gap():
    link, client, _ = make([registers([0, 0, 0]), ack(), registers([0, 0, 0])])

    async def go():
        await link.read_block(HOLD)
        await link.write(H, 1, 2)
        await link.read_block(HOLD)

    run(go())
    starts = [c.time for c in client.calls]
    assert all(b - a >= 0.06 - 1e-9 for a, b in zip(starts, starts[1:], strict=False))


def test_quiet_time_after_a_failed_request():
    link, client, clock = make([no_reply(), ack()])
    first = run(link.write(H, 1, 2))
    assert first.reason is FailReason.NO_REPLY
    assert QUIET_AFTER_FAILURE_S in clock.sleeps
    run(link.write(H, 1, 2))
    assert client.calls[1].time - client.calls[0].time >= QUIET_AFTER_FAILURE_S


def test_an_unexpected_client_error_still_applies_gap_and_quiet_time():
    class BoomError(RuntimeError):
        pass

    link, client, clock = make([registers([0, 0, 0]), ack()])

    async def broken(*a, **k):
        raise BoomError

    real = client.write_register
    client.write_register = broken  # type: ignore[method-assign]
    with pytest.raises(BoomError):
        run(link.write(H, 1, 2))
    assert QUIET_AFTER_FAILURE_S in clock.sleeps
    client.write_register = real  # type: ignore[method-assign]
    before = clock.monotonic()
    run(link.write(H, 1, 0))
    assert client.calls[-1].time - before >= 0


def test_a_stop_after_the_gap_sends_nothing():
    from app.modbus.write_check_link import WriteAbortedError

    link, client, _ = make([ack(), ack()])
    run(link.write(H, 1, 1))
    with pytest.raises(WriteAbortedError):
        run(link.write(H, 1, 2, abort_if=lambda: True))
    assert len(client.calls) == 1
    run(link.write(H, 1, 0))  # a restore passes no abort_if
    assert len(client.calls) == 2


def test_an_unexpected_error_is_recorded_as_a_failed_request():
    link, client, _ = make([])

    async def broken(*a, **k):
        raise ValueError("x")

    client.write_register = broken  # type: ignore[method-assign]
    client.read_holding_registers = broken  # type: ignore[method-assign]
    with pytest.raises(ValueError):
        run(link.write(H, 1, 2))
    with pytest.raises(ValueError):
        run(link.read_block(HOLD))
    assert [
        (r["function_code"], r["address"], r.get("value"), r.get("count"), r["outcome"]) for r in link.requests
    ] == [
        (6, 1, 2, None, "failed"),
        (3, 0, None, 3, "failed"),
    ]


def test_an_unexpected_read_error_applies_quiet_time():
    link, client, clock = make([])

    async def broken(*a, **k):
        raise ValueError("x")

    client.read_holding_registers = broken  # type: ignore[method-assign]
    with pytest.raises(ValueError):
        run(link.read_block(HOLD))
    assert QUIET_AFTER_FAILURE_S in clock.sleeps


def test_a_refused_write_is_an_answer():
    link, _, clock = make([error(2)])
    result = run(link.write(H, 1, 3))
    assert (result.outcome, result.exception_code) == (Outcome.REFUSED, 2)
    assert QUIET_AFTER_FAILURE_S not in clock.sleeps


def test_a_gateway_exception_is_a_failure():
    link, _, _ = make([error(0x0B)])
    result = run(link.write(H, 1, 3))
    assert (result.outcome, result.reason, result.exception_code) == (Outcome.FAILED, FailReason.GATEWAY_EXCEPTION, 11)


def test_connection_loss_ends_the_link_without_sending_more():
    link, client, _ = make([lost()])
    assert run(link.write(H, 1, 3)).reason is FailReason.CONNECTION_LOST
    assert run(link.read_block(HOLD)).reason is FailReason.CONNECTION_LOST
    assert run(link.write(C, 0, 1)).reason is FailReason.CONNECTION_LOST
    assert len(client.calls) == 1
    assert link.connection_lost


def test_nothing_is_retried():
    link, client, _ = make([no_reply(), no_reply()])
    run(link.write(H, 1, 3))
    run(link.read_block(HOLD))
    assert len(client.calls) == 2


def test_rtu_marks_everything_after_a_timeout_unconfirmed():
    link, _, _ = make([no_reply(), ack(), registers([0, 3, 0])], order_matched=True)
    run(link.read_block(HOLD))
    assert run(link.write(H, 1, 3)).unconfirmed
    assert run(link.read_block(HOLD)).unconfirmed


def test_tcp_does_not_mark_after_a_timeout():
    link, _, _ = make([no_reply(), registers([0, 3, 0])])
    run(link.write(H, 1, 3))
    assert not run(link.read_block(HOLD)).unconfirmed


def test_every_request_is_recorded():
    link, _, _ = make([registers([0, 1, 112]), ack(), error(3)])
    run(link.read_block(HOLD))
    run(link.write(H, 1, 2))
    run(link.write(H, 1, 3))
    assert link.requests == [
        {
            "function_code": 3,
            "table": "holding",
            "address": 0,
            "count": 3,
            "outcome": "ok",
            "values": [0, 1, 112],
            "reason": None,
            "exception_code": None,
            "unconfirmed": False,
        },
        {
            "function_code": 6,
            "table": "holding",
            "address": 1,
            "value": 2,
            "outcome": "ok",
            "reason": None,
            "exception_code": None,
            "unconfirmed": False,
        },
        {
            "function_code": 6,
            "table": "holding",
            "address": 1,
            "value": 3,
            "outcome": "refused",
            "reason": None,
            "exception_code": 3,
            "unconfirmed": False,
        },
    ]


def test_function_codes_never_include_multi_writes():
    assert set(FUNCTION_CODES.values()) == {1, 2, 3, 4, 5, 6}


def test_module_calls_only_reads_and_single_writes():
    """W2.1: no other client method name, and no 15 or 16, appears in the sender."""
    tree = ast.parse(Path(write_check_link.__file__).read_text())
    allowed = {"read_coils", "read_discrete_inputs", "read_holding_registers", "read_input_registers"}
    allowed |= {"write_coil", "write_register"}
    strings = {n.value for n in ast.walk(tree) if isinstance(n, ast.Constant) and isinstance(n.value, str)}
    client_like = {s for s in strings if s.startswith(("read_", "write_"))}
    assert client_like <= allowed
    attributes = {n.attr for n in ast.walk(tree) if isinstance(n, ast.Attribute)}
    assert not {a for a in attributes if a.startswith("write_") and a not in allowed}
    assert "write_coils" not in strings | attributes
    assert "write_registers" not in strings | attributes


def test_a_malformed_read_reply_is_recorded_and_raised():
    """Review finding 4: the classify_reply handler."""
    link, client, clock = make([ack()])  # a write-style reply to a read: no registers
    with pytest.raises(AttributeError):
        run(link.read_block(HOLD))
    assert link.requests[-1]["outcome"] == "failed"
    assert QUIET_AFTER_FAILURE_S in clock.sleeps


class _OddWriteReply(FakeWritableClient):
    async def write_register(self, address, value, *, device_id):
        await self._call("write_register", address, 1, device_id, value)
        return object()  # no isError


def test_a_malformed_write_reply_is_recorded_and_raised():
    """Review finding 4: the reply.isError() handler."""
    clock = FakeClock()
    client = _OddWriteReply(clock, [ack()])
    link = WriteCheckLink(
        client,
        unit_id=1,
        read_blocks=frozenset({HOLD}),
        write_targets={(H, 1): frozenset({0, 1, 2, 3})},
        min_gap_s=0.06,
        sleep=clock.sleep,
        monotonic=clock.monotonic,
    )
    with pytest.raises(AttributeError):
        run(link.write(H, 1, 2))
    assert link.requests[-1]["outcome"] == "failed"
    assert QUIET_AFTER_FAILURE_S in clock.sleeps
