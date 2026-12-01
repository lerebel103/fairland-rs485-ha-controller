"""ReadOnlyLink and open_client (spec 001, tasks 2-4)."""

import asyncio
from types import SimpleNamespace

import pytest
from hypothesis import given
from hypothesis import strategies as st
from pymodbus import FramerType
from pymodbus.exceptions import ModbusException

from app.modbus import readonly_link
from app.modbus.boards import mwh298
from app.modbus.model import Table
from app.modbus.readonly_link import (
    QUIET_AFTER_FAILURE_S,
    READ_METHODS,
    BlockResult,
    BlockSpec,
    FailReason,
    Outcome,
    ReadOnlyLink,
    open_client,
    open_serial_client,
)
from tests.unit.fakes import FakeClient, FakeClock, bits, error, lost, no_reply, registers

READ_BLOCK_SIZE = {Table.COIL: 48, Table.DISCRETE_INPUT: 48, Table.INPUT: 3, Table.HOLDING: 3}
GAP = 0.06


def spec(table, start, extended=False):
    """A block with the mwh298 count for its table."""
    return BlockSpec(table, start, READ_BLOCK_SIZE[table], extended)


ALL_SPECS = frozenset(BlockSpec(b.table, b.start, b.count) for b in mwh298.PROFILE.probe_blocks)


def make(*actions, unit_id=1):
    clock = FakeClock()
    client = FakeClient(clock, list(actions))
    link = ReadOnlyLink(
        client, unit_id=unit_id, allowed=ALL_SPECS, min_gap_s=GAP, sleep=clock.sleep, monotonic=clock.monotonic
    )
    return clock, client, link


def test_read_methods_are_exactly_the_four_reads():
    assert set(READ_METHODS.values()) == {
        "read_coils",
        "read_discrete_inputs",
        "read_holding_registers",
        "read_input_registers",
    }


async def test_bit_block_ok_is_cut_to_48_and_zero_one():
    pattern = [i % 3 == 0 for i in range(48)]
    _, client, link = make(bits(pattern))
    result = await link.read_block(spec(Table.COIL, 0))
    assert result.outcome is Outcome.OK
    assert result.values == tuple(int(b) for b in pattern)
    assert len(result.values) == 48
    assert client.calls[0].method == "read_coils"
    assert (client.calls[0].address, client.calls[0].count, client.calls[0].device_id) == (0, 48, 1)


@pytest.mark.parametrize(
    ("table", "start", "method"),
    [
        (Table.DISCRETE_INPUT, 48, "read_discrete_inputs"),
        (Table.HOLDING, 3, "read_holding_registers"),
        (Table.INPUT, 12, "read_input_registers"),
    ],
)
async def test_each_table_uses_its_read_method(table, start, method):
    action = bits([0] * 48) if table is Table.DISCRETE_INPUT else registers([7, 8, 9])
    _, client, link = make(action, unit_id=5)
    result = await link.read_block(spec(table, start))
    assert result.outcome is Outcome.OK
    call = client.calls[0]
    assert (call.method, call.address, call.count, call.device_id) == (method, start, READ_BLOCK_SIZE[table], 5)


async def test_register_values_returned():
    _, _, link = make(registers([1, 2, 3]))
    assert (await link.read_block(spec(Table.HOLDING, 0))).values == (1, 2, 3)


async def test_spacing_and_no_sleep_when_enough_time_passed():
    clock, client, link = make(registers([1, 2, 3]), registers([1, 2, 3]), registers([1, 2, 3]))
    await link.read_block(spec(Table.HOLDING, 0))
    await link.read_block(spec(Table.HOLDING, 3))
    assert clock.sleeps and clock.sleeps[0] == pytest.approx(0.06)
    assert client.calls[1].time - client.ends[0] >= 0.06 - 1e-9
    clock.now += 5
    clock.sleeps.clear()
    await link.read_block(spec(Table.HOLDING, 6))
    assert clock.sleeps == []


async def test_block_outside_allowed_raises_and_client_not_called():
    _, client, link = make()
    with pytest.raises(ValueError):
        await link.read_block(spec(Table.HOLDING, 1))
    with pytest.raises(ValueError):
        await link.read_block(spec(Table.HOLDING, 24, extended=True))
    assert client.calls == []


async def test_exception_0x02_is_refused_with_code_and_no_quiet_wait():
    clock, _, link = make(error(0x02))
    result = await link.read_block(spec(Table.HOLDING, 15))
    assert (result.outcome, result.exception_code, result.values) == (Outcome.REFUSED, 2, None)
    assert clock.sleeps == []


@pytest.mark.parametrize("code", [0x0A, 0x0B])
async def test_gateway_exceptions_are_failed(code):
    clock, _, link = make(error(code))
    result = await link.read_block(spec(Table.HOLDING, 0))
    assert (result.outcome, result.reason, result.exception_code) == (
        Outcome.FAILED,
        FailReason.GATEWAY_EXCEPTION,
        code,
    )
    assert clock.sleeps == [QUIET_AFTER_FAILURE_S]


async def test_no_reply_is_failed_with_quiet_wait():
    clock, _, link = make(no_reply())
    result = await link.read_block(spec(Table.INPUT, 0))
    assert (result.outcome, result.reason) == (Outcome.FAILED, FailReason.NO_REPLY)
    assert clock.sleeps == [QUIET_AFTER_FAILURE_S]


async def test_other_modbus_exception_is_no_reply():
    clock = FakeClock()
    client = FakeClient(clock, [])

    async def boom(*a, **k):
        raise ModbusException("odd")

    client.read_input_registers = boom
    link = ReadOnlyLink(
        client, unit_id=1, allowed=ALL_SPECS, min_gap_s=GAP, sleep=clock.sleep, monotonic=clock.monotonic
    )
    result = await link.read_block(spec(Table.INPUT, 0))
    assert (result.outcome, result.reason) == (Outcome.FAILED, FailReason.NO_REPLY)


async def test_too_few_bits_is_wrong_length():
    clock, _, link = make(bits([0] * 40))
    result = await link.read_block(spec(Table.COIL, 0))
    assert (result.outcome, result.reason) == (Outcome.FAILED, FailReason.WRONG_LENGTH)
    assert clock.sleeps == [QUIET_AFTER_FAILURE_S]


async def test_wrong_register_count_is_wrong_length():
    _, _, link = make(registers([1, 2]))
    result = await link.read_block(spec(Table.HOLDING, 0))
    assert (result.outcome, result.reason) == (Outcome.FAILED, FailReason.WRONG_LENGTH)


async def test_connection_exception_is_connection_lost_without_quiet_wait():
    clock, client, link = make(lost())
    result = await link.read_block(spec(Table.HOLDING, 0))
    assert (result.outcome, result.reason) == (Outcome.FAILED, FailReason.CONNECTION_LOST)
    assert link.connection_lost
    assert clock.sleeps == []
    again = await link.read_block(spec(Table.HOLDING, 3))
    assert again.reason is FailReason.CONNECTION_LOST
    assert len(client.calls) == 1


async def test_client_not_connected_before_request():
    _, client, link = make(registers([1, 2, 3]))
    client.connected = False
    result = await link.read_block(spec(Table.HOLDING, 0))
    assert result.reason is FailReason.CONNECTION_LOST
    assert link.connection_lost
    assert client.calls == []


async def test_one_call_per_block_and_close():
    _, client, link = make(no_reply())
    await link.read_block(spec(Table.HOLDING, 0))
    assert len(client.calls) == 1
    link.close()
    assert client.closed == 1


_ACTIONS = st.sampled_from(["ok", "no_reply", "error2", "error10", "lost", "short"])


def _action(kind, table):
    n = READ_BLOCK_SIZE[table]
    ok = bits([1] * n) if n == 48 else registers([1] * n)
    return {
        "ok": ok,
        "no_reply": no_reply(),
        "error2": error(2),
        "error10": error(10),
        "lost": lost(),
        "short": bits([1] * 3) if n == 48 else registers([1]),
    }[kind]


@given(st.lists(st.tuples(st.sampled_from(sorted(ALL_SPECS, key=lambda s: (s.table, s.start))), _ACTIONS), max_size=20))
def test_property_methods_spacing_and_quiet(steps):
    async def go():
        clock = FakeClock()
        client = FakeClient(clock, [_action(kind, spec.table) for spec, kind in steps])
        link = ReadOnlyLink(
            client, unit_id=1, allowed=ALL_SPECS, min_gap_s=GAP, sleep=clock.sleep, monotonic=clock.monotonic
        )
        sent: list[tuple[BlockSpec, BlockResult]] = []
        for spec, _ in steps:
            before = len(client.calls)
            result = await link.read_block(spec)
            if len(client.calls) > before:
                sent.append((spec, result))
        return client, sent

    client, sent = asyncio.run(go())
    assert len(client.calls) == len(sent)
    assert all(c.method in READ_METHODS.values() for c in client.calls)
    for call, (spec, _) in zip(client.calls, sent, strict=True):
        assert call.count == READ_BLOCK_SIZE[spec.table]
    for i in range(1, len(client.calls)):
        _, previous = sent[i - 1]
        quiet = previous.outcome is Outcome.FAILED and previous.reason is not FailReason.CONNECTION_LOST
        gap = client.calls[i].time - client.ends[i - 1]
        assert gap >= (QUIET_AFTER_FAILURE_S if quiet else 0.06) - 1e-9


# ---- open_client ----


class FakeTcpClient:
    instances: list[FakeTcpClient] = []
    behaviour = "ok"

    def __init__(self, host, **kwargs):
        self.host, self.kwargs, self.closed = host, kwargs, 0
        self.ctx = SimpleNamespace(max_until_disconnect=3, count_until_disconnect=3)
        FakeTcpClient.instances.append(self)

    async def connect(self):
        match FakeTcpClient.behaviour:
            case "ok":
                return True
            case "false":
                return False
            case "raise":
                raise OSError("refused")
            case "hang":
                await asyncio.sleep(10)

    def close(self):
        self.closed += 1


@pytest.fixture
def fake_tcp(monkeypatch):
    FakeTcpClient.instances = []
    FakeTcpClient.behaviour = "ok"
    monkeypatch.setattr(readonly_link, "AsyncModbusTcpClient", FakeTcpClient)
    return FakeTcpClient


async def test_open_client_builds_client_without_retries(fake_tcp):
    client = await open_client("gw.local", 4196, 3.0)
    assert client is fake_tcp.instances[0]
    assert client.host == "gw.local"
    assert client.kwargs == {
        "framer": FramerType.SOCKET,
        "port": 4196,
        "timeout": 3.0,
        "retries": 0,
        "reconnect_delay": 0,
    }
    assert client.closed == 0


async def test_open_client_with_rtu_framing_uses_the_rtu_framer(fake_tcp):
    client = await open_client("gw.local", 502, 3.0, readonly_link.Framing.RTU)
    assert client.kwargs["framer"] is FramerType.RTU
    assert client.kwargs["retries"] == 0
    assert "trace_packet" not in client.kwargs


async def test_open_client_passes_the_trace_hook(fake_tcp):
    def hook(sending, data):
        return data

    client = await open_client("gw.local", 502, 3.0, readonly_link.Framing.RTU, trace_packet=hook)
    assert client.kwargs["trace_packet"] is hook


@pytest.mark.parametrize("behaviour", ["false", "raise", "hang"])
async def test_open_client_failure_closes_and_raises(fake_tcp, behaviour):
    fake_tcp.behaviour = behaviour
    with pytest.raises(ConnectionError):
        await open_client("gw.local", 4196, 0.5 if behaviour != "hang" else 0.01)
    assert fake_tcp.instances[0].closed == 1


async def test_raw_oserror_is_connection_lost_and_later_blocks_not_sent():
    clock = FakeClock()
    client = FakeClient(clock, [])

    async def broken(*a, **k):
        raise BrokenPipeError("pipe")

    client.read_holding_registers = broken
    link = ReadOnlyLink(
        client, unit_id=1, allowed=ALL_SPECS, min_gap_s=GAP, sleep=clock.sleep, monotonic=clock.monotonic
    )
    result = await link.read_block(spec(Table.HOLDING, 0))
    assert (result.outcome, result.reason) == (Outcome.FAILED, FailReason.CONNECTION_LOST)
    assert link.connection_lost
    assert clock.sleeps == []


async def test_interrupt_during_spacing_sends_no_request_and_block_not_attempted():
    clock = FakeClock()
    client = FakeClient(clock, [registers([1, 2, 3]), registers([1, 2, 3])])
    stop = {"flag": False}

    async def sleep_then_interrupt(seconds):
        await clock.sleep(seconds)
        stop["flag"] = True

    link = ReadOnlyLink(
        client,
        unit_id=1,
        allowed=ALL_SPECS,
        min_gap_s=GAP,
        sleep=sleep_then_interrupt,
        monotonic=clock.monotonic,
        should_stop=lambda: stop["flag"],
    )
    await link.read_block(spec(Table.HOLDING, 0))
    result = await link.read_block(spec(Table.HOLDING, 3))
    assert result.outcome is Outcome.NOT_ATTEMPTED
    assert result.values is None
    assert len(client.calls) == 1


async def test_reads_eight_registers_in_one_request():
    clock = FakeClock()
    client = FakeClient(clock, [registers(list(range(8)))])
    wide = BlockSpec(Table.HOLDING, 200, 8)
    link = ReadOnlyLink(
        client, unit_id=1, allowed=frozenset({wide}), min_gap_s=GAP, sleep=clock.sleep, monotonic=clock.monotonic
    )
    result = await link.read_block(wide)
    assert result.outcome is Outcome.OK
    assert result.values == tuple(range(8))
    assert [(c.address, c.count) for c in client.calls] == [(200, 8)]


async def test_eight_registers_with_the_wrong_length_fail():
    clock = FakeClock()
    client = FakeClient(clock, [registers([1, 2, 3])])
    wide = BlockSpec(Table.INPUT, 0, 8)
    link = ReadOnlyLink(
        client, unit_id=1, allowed=frozenset({wide}), min_gap_s=GAP, sleep=clock.sleep, monotonic=clock.monotonic
    )
    assert (await link.read_block(wide)).reason is FailReason.WRONG_LENGTH


async def test_the_minimum_gap_is_the_one_given():
    clock = FakeClock()
    client = FakeClient(clock, [registers([1, 2, 3]), registers([1, 2, 3])])
    link = ReadOnlyLink(
        client, unit_id=1, allowed=ALL_SPECS, min_gap_s=0.25, sleep=clock.sleep, monotonic=clock.monotonic
    )
    await link.read_block(spec(Table.HOLDING, 0))
    await link.read_block(spec(Table.HOLDING, 3))
    assert clock.sleeps == [pytest.approx(0.25)]


async def test_a_block_is_marked_repaired_when_the_restore_count_moves():
    clock = FakeClock()
    count = {"n": 0}
    client = FakeClient(
        clock, [registers([1, 2, 3]), registers([4, 5, 6])], on_request=lambda i: count.update(n=1) if i == 0 else None
    )
    link = ReadOnlyLink(
        client,
        unit_id=1,
        allowed=ALL_SPECS,
        min_gap_s=GAP,
        sleep=clock.sleep,
        monotonic=clock.monotonic,
        repaired_count=lambda: count["n"],
    )
    first = await link.read_block(spec(Table.HOLDING, 0))
    second = await link.read_block(spec(Table.HOLDING, 3))
    assert (first.repaired, first.values) == (True, (1, 2, 3))
    assert second.repaired is False


async def test_a_failed_block_is_never_marked_repaired():
    clock = FakeClock()
    count = {"n": 0}
    client = FakeClient(clock, [no_reply()], on_request=lambda i: count.update(n=1))
    link = ReadOnlyLink(
        client,
        unit_id=1,
        allowed=ALL_SPECS,
        min_gap_s=GAP,
        sleep=clock.sleep,
        monotonic=clock.monotonic,
        repaired_count=lambda: count["n"],
    )
    result = await link.read_block(spec(Table.HOLDING, 0))
    assert result.outcome is Outcome.FAILED and result.repaired is False


async def test_open_client_stops_pymodbus_closing_after_repeated_timeouts(fake_tcp):
    client = await open_client("gw.local", 502, 3.0)
    assert client.ctx.max_until_disconnect >= 10**9
    assert client.ctx.count_until_disconnect >= 10**9


async def test_the_real_pymodbus_client_exposes_the_disconnect_counter():
    from pymodbus.client import AsyncModbusTcpClient

    client = AsyncModbusTcpClient("127.0.0.1", port=1, retries=0)
    try:
        readonly_link._never_close_on_timeouts(client)
        assert client.ctx.count_until_disconnect == client.ctx.max_until_disconnect == 10**9
    finally:
        client.close()


def test_a_client_without_the_counter_fails_loudly():
    with pytest.raises(RuntimeError, match="disconnect counter"):
        readonly_link._never_close_on_timeouts(SimpleNamespace(ctx=SimpleNamespace()))


def order_matched_link(*actions, order_matched=True):
    clock = FakeClock()
    client = FakeClient(clock, list(actions))
    link = ReadOnlyLink(
        client,
        unit_id=1,
        allowed=ALL_SPECS,
        min_gap_s=GAP,
        sleep=clock.sleep,
        monotonic=clock.monotonic,
        order_matched=order_matched,
    )
    return link


async def test_a_late_reply_after_a_timeout_is_marked_unconfirmed():
    # holding 0 times out; its late reply (1, 2, 3) is what arrives for holding 3,
    # and holding 3's own reply (4, 5, 6) is what arrives for holding 6
    link = order_matched_link(no_reply(), registers([1, 2, 3]), registers([4, 5, 6]), registers([7, 8, 9]))
    first = await link.read_block(spec(Table.HOLDING, 0))
    second = await link.read_block(spec(Table.HOLDING, 3))
    third = await link.read_block(spec(Table.HOLDING, 6))
    fourth = await link.read_block(spec(Table.HOLDING, 9))
    assert first.reason is FailReason.NO_REPLY
    assert (second.outcome, second.values, second.unconfirmed) == (Outcome.OK, (1, 2, 3), True)
    assert (third.values, third.unconfirmed) == ((4, 5, 6), True)  # the offset can carry on
    assert fourth.unconfirmed is True


async def test_blocks_before_the_first_timeout_are_confirmed():
    link = order_matched_link(registers([1, 2, 3]), no_reply(), registers([4, 5, 6]))
    assert (await link.read_block(spec(Table.HOLDING, 0))).unconfirmed is False
    await link.read_block(spec(Table.HOLDING, 3))
    assert (await link.read_block(spec(Table.HOLDING, 6))).unconfirmed is True


@pytest.mark.parametrize("previous", [registers([1]), error(2), registers([1, 2, 3])])
async def test_only_a_timeout_makes_the_next_reply_unconfirmed(previous):
    # wrong length, refused and ok all consumed their own reply
    link = order_matched_link(previous, registers([4, 5, 6]))
    await link.read_block(spec(Table.HOLDING, 0))
    assert (await link.read_block(spec(Table.HOLDING, 3))).unconfirmed is False


async def test_with_transaction_ids_a_reply_after_a_timeout_is_confirmed():
    link = order_matched_link(no_reply(), registers([1, 2, 3]), order_matched=False)
    await link.read_block(spec(Table.HOLDING, 0))
    assert (await link.read_block(spec(Table.HOLDING, 3))).unconfirmed is False


# ---- open_serial_client ----


class FakeSerialClient:
    instances: list[FakeSerialClient] = []
    behaviour = "ok"

    def __init__(self, **kwargs):
        self.kwargs, self.closed = kwargs, 0
        self.ctx = SimpleNamespace(max_until_disconnect=3, count_until_disconnect=3)
        FakeSerialClient.instances.append(self)

    async def connect(self):
        match FakeSerialClient.behaviour:
            case "ok":
                return True
            case "false":
                return False
            case "raise":
                raise OSError("no such device")
            case "hang":
                await asyncio.sleep(10)

    def close(self):
        self.closed += 1


@pytest.fixture
def fake_serial(monkeypatch):
    FakeSerialClient.instances = []
    FakeSerialClient.behaviour = "ok"
    monkeypatch.setattr(readonly_link, "AsyncModbusSerialClient", FakeSerialClient)
    return FakeSerialClient


async def test_open_serial_client_uses_rtu_framing_and_the_serial_parameters(fake_serial):
    client = await open_serial_client("/dev/ttyUSB0", 19200, "E", 7, 2, 1.5)
    assert client is fake_serial.instances[0]
    assert client.kwargs == {
        "port": "/dev/ttyUSB0",
        "framer": FramerType.RTU,
        "baudrate": 19200,
        "parity": "E",
        "bytesize": 7,
        "stopbits": 2,
        "timeout": 1.5,
        "retries": 0,
        "reconnect_delay": 0,
    }
    assert client.closed == 0


async def test_open_serial_client_defaults_are_9600_8n1(fake_serial):
    client = await open_serial_client("/dev/ttyUSB0")
    assert (client.kwargs["baudrate"], client.kwargs["parity"]) == (9600, "N")
    assert (client.kwargs["bytesize"], client.kwargs["stopbits"], client.kwargs["timeout"]) == (8, 1, 3.0)


async def test_open_serial_client_passes_the_trace_hook(fake_serial):
    def hook(sending, data):
        return data

    client = await open_serial_client("/dev/ttyUSB0", trace_packet=hook)
    assert client.kwargs["trace_packet"] is hook


async def test_open_serial_client_switches_the_disconnect_counter_off(fake_serial):
    client = await open_serial_client("/dev/ttyUSB0")
    assert client.ctx.max_until_disconnect >= 10**9 and client.ctx.count_until_disconnect >= 10**9


@pytest.mark.parametrize("behaviour", ["false", "raise", "hang"])
async def test_open_serial_client_failure_closes_and_raises(fake_serial, behaviour):
    fake_serial.behaviour = behaviour
    with pytest.raises(ConnectionError, match="serial port /dev/ttyUSB0"):
        await open_serial_client("/dev/ttyUSB0", timeout=0.01)
    assert fake_serial.instances[0].closed == 1


async def test_open_serial_client_cancellation_closes(fake_serial):
    fake_serial.behaviour = "hang"
    task = asyncio.ensure_future(open_serial_client("/dev/ttyUSB0", timeout=10))
    await asyncio.sleep(0.01)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert fake_serial.instances[0].closed == 1
