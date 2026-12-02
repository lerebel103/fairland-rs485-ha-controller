"""The one request sender of the read-only probe (spec 001).

`ReadOnlyLink` exposes a single operation, reading a block. It reaches the Modbus
client only through `READ_METHODS`, which holds the four read operations, so no write
can be issued through it. It adds the selected board's request spacing and classifies every
read into an outcome.
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from enum import StrEnum
from typing import Any, Protocol

from pymodbus import FramerType
from pymodbus.client import AsyncModbusSerialClient, AsyncModbusTcpClient
from pymodbus.exceptions import ConnectionException, ModbusException

from app.modbus.model import BIT_TABLES, Table

QUIET_AFTER_FAILURE_S = 1.0

READ_METHODS: dict[Table, str] = {
    Table.COIL: "read_coils",
    Table.DISCRETE_INPUT: "read_discrete_inputs",
    Table.HOLDING: "read_holding_registers",
    Table.INPUT: "read_input_registers",
}
GATEWAY_EXCEPTION_CODES: frozenset[int] = frozenset({0x0A, 0x0B})


class Framing(StrEnum):
    """How requests are framed on the TCP connection to the gateway."""

    TCP = "tcp"  # Modbus TCP (MBAP header); the gateway converts to RTU
    RTU = "rtu"  # RTU frames with CRC over TCP, for a transparent gateway


_FRAMER: dict[Framing, FramerType] = {Framing.TCP: FramerType.SOCKET, Framing.RTU: FramerType.RTU}


class Outcome(StrEnum):
    OK = "ok"
    REFUSED = "refused"
    FAILED = "failed"
    NOT_ATTEMPTED = "not_attempted"


class FailReason(StrEnum):
    NO_REPLY = "no_reply"
    GATEWAY_EXCEPTION = "gateway_exception"
    WRONG_LENGTH = "wrong_length"
    CONNECTION_LOST = "connection_lost"


@dataclass(frozen=True, slots=True)
class BlockSpec:
    table: Table
    start: int
    count: int
    extended: bool = False


@dataclass(frozen=True, slots=True)
class BlockResult:
    spec: BlockSpec
    outcome: Outcome
    values: tuple[int, ...] | None = None  # bits as 0/1; set only when outcome is OK
    reason: FailReason | None = None  # set only when outcome is FAILED
    exception_code: int | None = None  # set for REFUSED and for GATEWAY_EXCEPTION
    repaired: bool = False  # the reply's lost unit-id byte was restored (--restore-unit-id)
    unconfirmed: bool = False  # order-matched reply after a timeout in this run: it may answer an earlier request


class ReadClient(Protocol):
    """The part of pymodbus' AsyncModbusTcpClient that the link uses."""

    @property
    def connected(self) -> bool: ...
    async def read_coils(self, address: int, *, count: int, device_id: int) -> Any: ...
    async def read_discrete_inputs(self, address: int, *, count: int, device_id: int) -> Any: ...
    async def read_holding_registers(self, address: int, *, count: int, device_id: int) -> Any: ...
    async def read_input_registers(self, address: int, *, count: int, device_id: int) -> Any: ...
    def close(self) -> None: ...


async def open_client(
    host: str,
    port: int,
    timeout: float,
    framing: Framing = Framing.TCP,
    trace_packet: Callable[[bool, bytes], bytes] | None = None,
) -> ReadClient:
    """Connect once, with pymodbus' automatic retries and reconnection switched off.

    With RTU framing there are no transaction ids; replies are matched by order, which
    is safe because the link sends one request at a time.
    """
    extra = {"trace_packet": trace_packet} if trace_packet is not None else {}
    client = AsyncModbusTcpClient(
        host, framer=_FRAMER[framing], port=port, timeout=timeout, retries=0, reconnect_delay=0, **extra
    )
    _never_close_on_timeouts(client)
    try:
        connected = await asyncio.wait_for(client.connect(), timeout)
    except (TimeoutError, OSError, ModbusException) as exc:
        client.close()
        raise ConnectionError(f"could not connect to {host}:{port}") from exc
    except BaseException:
        client.close()
        raise
    if not connected:
        client.close()
        raise ConnectionError(f"could not connect to {host}:{port}")
    return client


async def open_serial_client(
    port: str,
    baudrate: int = 9600,
    parity: str = "N",
    bytesize: int = 8,
    stopbits: int = 1,
    timeout: float = 3.0,
    trace_packet: Callable[[bool, bytes], bytes] | None = None,
) -> ReadClient:
    """Connect to a serial RTU device with pymodbus' automatic retries and reconnection switched off.

    RTU frames have no transaction ids; replies are matched by order, which
    is safe because the link sends one request at a time. Pass a `UnitIdRestorer` as
    `trace_packet` to repair replies that lost their unit id byte.
    """
    extra = {"trace_packet": trace_packet} if trace_packet is not None else {}
    client = AsyncModbusSerialClient(
        port=port,
        framer=FramerType.RTU,
        baudrate=baudrate,
        parity=parity,
        bytesize=bytesize,
        stopbits=stopbits,
        timeout=timeout,
        retries=0,
        reconnect_delay=0,
        **extra,
    )
    _never_close_on_timeouts(client)
    try:
        connected = await asyncio.wait_for(client.connect(), timeout)
    except (TimeoutError, OSError, ModbusException) as exc:
        client.close()
        raise ConnectionError(f"could not connect to serial port {port}") from exc
    except BaseException:
        client.close()
        raise
    if not connected:
        client.close()
        raise ConnectionError(f"could not connect to serial port {port}")
    return client


_NEVER = 10**9


def _never_close_on_timeouts(client: Any) -> None:
    """Stop pymodbus closing the connection by itself after `retries + 3` timeouts in a row.

    With retries off that is the sixth timeout, which ended every run as "connection lost"
    although the gateway kept the connection open. The probe's own rules decide when to stop.
    pymodbus is pinned; the attribute check fails loudly if a new version renames them.
    """
    ctx = client.ctx
    if not (hasattr(ctx, "max_until_disconnect") and hasattr(ctx, "count_until_disconnect")):
        raise RuntimeError("pymodbus no longer exposes its disconnect counter; review open_client")
    ctx.max_until_disconnect = ctx.count_until_disconnect = _NEVER


class ReadOnlyLink:
    def __init__(
        self,
        client: ReadClient,
        *,
        unit_id: int,
        allowed: frozenset[BlockSpec],
        min_gap_s: float,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
        monotonic: Callable[[], float] = time.monotonic,
        should_stop: Callable[[], bool] = lambda: False,
        repaired_count: Callable[[], int] = lambda: 0,
        order_matched: bool = False,
    ) -> None:
        self._client = client
        self._unit_id = unit_id
        self._allowed = allowed
        self._min_gap_s = min_gap_s
        self._sleep = sleep
        self._monotonic = monotonic
        self._should_stop = should_stop
        self._repaired_count = repaired_count
        self._order_matched = order_matched
        self._timed_out_before = False
        self._last_end: float | None = None
        self._connection_lost = False

    @property
    def connection_lost(self) -> bool:
        return self._connection_lost

    def close(self) -> None:
        self._client.close()

    async def read_block(self, spec: BlockSpec) -> BlockResult:
        if spec not in self._allowed:
            raise ValueError(f"block {spec} is not in the allowed set")
        if self._connection_lost or not self._client.connected:
            self._connection_lost = True
            return _failed(spec, FailReason.CONNECTION_LOST)

        if self._last_end is not None:
            remaining = self._min_gap_s - (self._monotonic() - self._last_end)
            if remaining > 0:
                await self._sleep(remaining)
                if self._should_stop():
                    # Interrupted while waiting: an in-flight request may finish, a new one must not start.
                    return BlockResult(spec, Outcome.NOT_ATTEMPTED)

        repaired_before = self._repaired_count()
        result = await self._request(spec)
        self._last_end = self._monotonic()
        if result.outcome is Outcome.OK:
            # RTU framing has no transaction id. Once a request has timed out, its late reply can be
            # taken by the next same-shaped request, whose own reply is then taken by the one after,
            # and nothing in the replies shows when that offset ends. So with order matching every
            # ok block after the first timeout of the run is unconfirmed.
            unconfirmed = self._order_matched and self._timed_out_before
            repaired = self._repaired_count() != repaired_before
            if unconfirmed or repaired:
                result = BlockResult(spec, Outcome.OK, values=result.values, repaired=repaired, unconfirmed=unconfirmed)
        self._timed_out_before = self._timed_out_before or result.reason is FailReason.NO_REPLY

        if result.outcome is Outcome.FAILED and result.reason is not FailReason.CONNECTION_LOST:
            await self._sleep(QUIET_AFTER_FAILURE_S)
        return result

    async def _request(self, spec: BlockSpec) -> BlockResult:
        method = getattr(self._client, READ_METHODS[spec.table])
        try:
            reply = await method(spec.start, count=spec.count, device_id=self._unit_id)
        except ConnectionException:
            self._connection_lost = True
            return _failed(spec, FailReason.CONNECTION_LOST)
        except ModbusException:
            return _failed(spec, FailReason.NO_REPLY)
        except OSError:
            # A raw socket error from the library: the connection is gone.
            self._connection_lost = True
            return _failed(spec, FailReason.CONNECTION_LOST)

        return classify_reply(spec, reply)


def classify_reply(spec: BlockSpec, reply: Any) -> BlockResult:
    """Turn a pymodbus read reply into a block result: ok, refused, or failed (gateway exception, wrong length)."""
    if reply.isError():
        code = reply.exception_code
        if code in GATEWAY_EXCEPTION_CODES:
            return _failed(spec, FailReason.GATEWAY_EXCEPTION, code)
        return BlockResult(spec, Outcome.REFUSED, exception_code=code)

    if spec.table in BIT_TABLES:
        if len(reply.bits) < spec.count:
            return _failed(spec, FailReason.WRONG_LENGTH)
        values = tuple(int(bool(b)) for b in reply.bits[: spec.count])
    else:
        if len(reply.registers) != spec.count:
            return _failed(spec, FailReason.WRONG_LENGTH)
        values = tuple(int(r) for r in reply.registers)
    return BlockResult(spec, Outcome.OK, values=values)


def _failed(spec: BlockSpec, reason: FailReason, exception_code: int | None = None) -> BlockResult:
    return BlockResult(spec, Outcome.FAILED, reason=reason, exception_code=exception_code)
