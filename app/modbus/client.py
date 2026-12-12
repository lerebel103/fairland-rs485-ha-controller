"""The controller's single Modbus sender (spec modbus-client).

`ModbusClient` is the only code that builds requests for the controller. It serialises every
request behind one lock and one clock (the board's minimum gap, reads and writes alike), polls the
profile's `poll_blocks` into immutable snapshots, reconnects on demand with exponential backoff,
and writes only what `codec.encode` permits, confirming each write by reading the value back.

`ReadOnlyLink`, used by the probe, is a separate class on purpose: its guarantee that no write is
reachable stays easy to see. Only reply classification and the connection helper are shared.
"""

from __future__ import annotations

import asyncio
import logging
import math
import time
from collections.abc import Awaitable, Callable, Collection, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from enum import StrEnum
from types import MappingProxyType
from typing import Any, Protocol

from pymodbus.exceptions import ConnectionException, ModbusException

from app.modbus import codec
from app.modbus.model import BIT_TABLES, BlockDef, BoardProfile, Table
from app.modbus.readonly_link import (
    GATEWAY_EXCEPTION_CODES,
    QUIET_AFTER_FAILURE_S,
    READ_METHODS,
    BlockResult,
    BlockSpec,
    FailReason,
    Framing,
    Outcome,
    classify_reply,
    open_client,
    open_serial_client,
)

BACKOFF_START_S = 1.0
BACKOFF_MAX_S = 60.0
DEFAULT_TIMEOUT_S = 0.5
DEFAULT_RETRIES = 2
TIMEOUT_RANGE_S = (0.2, 30.0)
RETRIES_RANGE = (0, 5)

logger = logging.getLogger(__name__)


class ModbusLink(Protocol):
    """The part of pymodbus' AsyncModbusTcpClient that the controller uses."""

    @property
    def connected(self) -> bool: ...
    async def read_coils(self, address: int, *, count: int, device_id: int) -> Any: ...
    async def read_discrete_inputs(self, address: int, *, count: int, device_id: int) -> Any: ...
    async def read_holding_registers(self, address: int, *, count: int, device_id: int) -> Any: ...
    async def read_input_registers(self, address: int, *, count: int, device_id: int) -> Any: ...
    async def write_coil(self, address: int, value: bool, *, device_id: int) -> Any: ...
    async def write_register(self, address: int, value: int, *, device_id: int) -> Any: ...
    def close(self) -> None: ...


Connector = Callable[[], Awaitable[ModbusLink]]
BetweenBlocks = Callable[[], Awaitable[Collection[str]]]  # awaited between blocks; returns the keys it wrote

REFUSED = "refused"  # `WriteResult.reason` when the pump answered a write with an exception


@dataclass(frozen=True, slots=True)
class PollSnapshot:
    """One poll cycle. A register in a block that did not answer cleanly is absent, never stale."""

    values: Mapping[str, int | bool]  # raw values by register key; bits as bool
    blocks: tuple[BlockResult, ...]
    taken_at: datetime  # UTC, when the poll started
    complete: bool  # every block answered and none is unconfirmed


class WriteStatus(StrEnum):
    CONFIRMED = "confirmed"
    MISMATCH = "mismatch"
    FAILED = "failed"


@dataclass(frozen=True, slots=True)
class WriteResult:
    key: str
    status: WriteStatus
    written: int  # the raw value sent
    read_back: int | None = None  # the raw value read back; set for CONFIRMED and MISMATCH
    reason: str | None = None  # a `FailReason` value or "refused"; set for FAILED
    exception_code: int | None = None


class ModbusClient:
    def __init__(
        self,
        profile: BoardProfile,
        *,
        # TCP gateway parameters
        host: str = "",
        port: int = 502,
        # Serial device parameters
        serial_port: str = "",
        baudrate: int = 9600,
        parity: str = "N",
        bytesize: int = 8,
        stopbits: int = 1,
        # Common parameters
        unit_id: int | None = None,
        framing: Framing = Framing.TCP,
        timeout: float = DEFAULT_TIMEOUT_S,
        retries: int = DEFAULT_RETRIES,
        connector: Connector | None = None,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
        monotonic: Callable[[], float] = time.monotonic,
        now: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self._profile = profile
        self._unit_id = profile.default_unit_id if unit_id is None else unit_id
        low, high = profile.unit_id_range
        if not low <= self._unit_id <= high:
            raise ValueError(f"unit id {self._unit_id} is outside {low}..{high} for board {profile.key}")
        # A serial device always speaks RTU, so the RTU-only stale-stream and unconfirmed-reply
        # handling must apply whatever framing the caller passed.
        self._framing = Framing.RTU if serial_port else framing

        self._timeout = timeout
        self._retries = retries

        # Set up the connector
        if connector is not None:
            self._connector: Connector = connector
        else:
            # Determine if we're using TCP or serial
            if serial_port:
                # Serial RTU mode
                self._connector = lambda: open_serial_client(
                    serial_port, baudrate, parity, bytesize, stopbits, self._timeout
                )
            else:
                # TCP mode: the address is read at each connect, so `reconnect` can change it
                self._connector = lambda: open_client(self._host, self._port, self._timeout, framing)

        self._serial = bool(serial_port)
        self._host = host
        self._port = port
        self._sleep = sleep
        self._monotonic = monotonic
        self._now = now

        self._lock = asyncio.Lock()
        self._address_changes = 0  # counts `reconnect` calls; a poll pass spanning one is discarded
        self._client: ModbusLink | None = None
        self._last_end: float | None = None
        self._next_attempt_at = 0.0
        self._backoff_s = BACKOFF_START_S
        self._timed_out = False  # a request timed out on this connection
        self._unproven = False  # connected, but no request answered yet

    @property
    def profile(self) -> BoardProfile:
        return self._profile

    @property
    def connected(self) -> bool:
        return self._client is not None and self._client.connected

    @property
    def timeout(self) -> float:
        return self._timeout

    @property
    def retries(self) -> int:
        return self._retries

    def close(self) -> None:
        self._drop()

    def set_retries(self, retries: int) -> None:
        """Use a new number of read repeats from the next read on (spec C8); ValueError changes nothing."""
        low, high = RETRIES_RANGE
        if isinstance(retries, bool) or not isinstance(retries, int) or not low <= retries <= high:
            raise ValueError(f"retries must be an integer from {low} to {high}, got {retries!r}")
        self._retries = retries

    async def set_timeout(self, seconds: float) -> None:
        """Use a new reply timeout (spec C8): wait for the request in flight, close the link.

        The next read connects with the new timeout, without waiting for an earlier backoff. The
        gateway address is untouched, so a poll pass in progress is not voided.
        """
        low, high = TIMEOUT_RANGE_S
        if (
            isinstance(seconds, bool)
            or not isinstance(seconds, int | float)
            or not math.isfinite(seconds)
            or not low <= seconds <= high
        ):
            raise ValueError(f"timeout must be a number from {low:g} to {high:g} seconds, got {seconds!r}")
        async with self._lock:
            self._timeout = float(seconds)
            self._drop()
            self._next_attempt_at = 0.0
            self._backoff_s = BACKOFF_START_S
            self._unproven = False

    async def reconnect(self, host: str, port: int) -> None:
        """Switch a TCP client to a new gateway address (spec C6); ValueError for a serial client.

        Waits for the request in flight, closes the link and sets the address. The next read
        connects to it at once; failures to connect back off as usual. Unit id, framing and
        write rules are untouched, and a request is never sent to the old address afterwards.
        """
        if self._serial:
            raise ValueError("a serial client has no gateway address to change")
        async with self._lock:
            self._drop()
            self._address_changes += 1
            self._host = host
            self._port = port
            self._next_attempt_at = 0.0
            self._backoff_s = BACKOFF_START_S
            self._unproven = False

    # ---- reads ---------------------------------------------------------------------------

    async def read_block(self, block: BlockDef) -> BlockResult:
        """Read one block of the poll plan; ValueError (and nothing sent) for any other block.

        Every plan block satisfies the board's read rules (B7.1), so a block off the plan is either
        forbidden by the rules or a read the controller never needs.
        """
        if block not in self._profile.poll_blocks:
            raise ValueError(f"block {block} is not in the poll plan of board {self._profile.key}")
        async with self._lock:
            self._flush_stale_stream()
            return await self._read_locked(_spec(block))

    async def poll(self, between_blocks: BetweenBlocks | None = None) -> PollSnapshot:
        """Read every block of the poll plan, in order, and return what answered cleanly.

        A `reconnect` during the pass makes the whole pass void: its readings came from two
        gateways, so none is returned and the rest of the pass is not read.

        `between_blocks`, when given, is awaited after every block except the last (outside the
        lock, so a write can be sent then). It returns the keys of the registers it wrote; the
        block covering each one that was already read in this pass is read again, so the snapshot
        never holds a reading older than the write (spec C9).
        """
        taken_at = self._now()
        async with self._lock:
            self._flush_stale_stream()
        changes = self._address_changes
        results: list[BlockResult] = []
        lost = False
        blocks = self._profile.poll_blocks
        for i, block in enumerate(blocks):
            spec = _spec(block)
            if lost:
                results.append(_failed(spec, FailReason.CONNECTION_LOST))
                continue
            async with self._lock:
                if self._address_changes != changes:
                    result = _failed(spec, FailReason.CONNECTION_LOST)
                else:
                    result = await self._read_locked(spec)
            lost = result.reason is FailReason.CONNECTION_LOST
            results.append(result)
            if between_blocks is None or lost or i == len(blocks) - 1 or self._address_changes != changes:
                continue
            written = await between_blocks()  # outside self._lock: a write takes it
            # A block after this one is read later, in its place, so it already comes after the write.
            again = sorted({j for key in written if (j := self._covering_index(key)) is not None and j <= i})
            for n, j in enumerate(again):
                async with self._lock:
                    if self._address_changes != changes:
                        break  # the whole pass is voided below
                    results[j] = await self._read_locked(_spec(blocks[j]))
                lost = lost or results[j].reason is FailReason.CONNECTION_LOST
                if lost:
                    # The link is gone: a block still waiting for its re-read must not keep the reading
                    # taken before the write (C9.3), so it is reported like the blocks never sent (C9.6).
                    for k in again[n + 1 :]:
                        results[k] = _failed(_spec(blocks[k]), FailReason.CONNECTION_LOST)
                    break
        if self._address_changes != changes:
            results = [_failed(_spec(block), FailReason.CONNECTION_LOST) for block in blocks]
        return self._snapshot(results, taken_at)

    def _covering_index(self, key: str) -> int | None:
        """Plan index of the block covering this register; None for an unknown key or one off the plan."""
        try:
            block = self._profile.poll_block_for(self._profile.register(key))
        except KeyError:
            return None
        return None if block is None else self._profile.poll_blocks.index(block)

    def _snapshot(self, results: list[BlockResult], taken_at: datetime) -> PollSnapshot:
        values: dict[str, int | bool] = {}
        for result in results:
            if result.outcome is not Outcome.OK or result.unconfirmed or result.values is None:
                continue
            spec = result.spec
            for register in self._profile.registers:
                if register.table is spec.table and spec.start <= register.address < spec.start + spec.count:
                    raw = result.values[register.address - spec.start]
                    values[register.key] = bool(raw) if spec.table in BIT_TABLES else raw
        complete = all(r.outcome is Outcome.OK and not r.unconfirmed for r in results)
        return PollSnapshot(MappingProxyType(values), tuple(results), taken_at, complete)

    async def _read_locked(self, spec: BlockSpec) -> BlockResult:
        """One read, repeated up to `retries` times while the failure is repeatable (spec C7)."""
        result = await self._read_once(spec)
        repeats = 0
        while repeats < self._retries and _repeatable(result):
            repeats += 1
            if self._framing is Framing.RTU:
                self._drop()  # flush: a late reply to the failed attempt cannot match the repeat
            logger.debug("repeating %s %d (%d of %d)", spec.table, spec.start, repeats, self._retries)
            result = await self._read_once(spec)
        return result

    async def _read_once(self, spec: BlockSpec) -> BlockResult:
        if not await self._ensure_connected():
            return _failed(spec, FailReason.CONNECTION_LOST)
        await self._wait_gap()
        assert self._client is not None
        method = getattr(self._client, READ_METHODS[spec.table])
        try:
            reply = await method(spec.start, count=spec.count, device_id=self._unit_id)
        except ConnectionException, OSError:
            return self._after_loss(spec)
        except ModbusException:
            result = _failed(spec, FailReason.NO_REPLY)
        else:
            result = classify_reply(spec, reply)
            if result.outcome is Outcome.OK and self._framing is Framing.RTU and self._timed_out:
                # Replies are matched by order: after a timeout this one may answer an earlier request.
                result = BlockResult(spec, Outcome.OK, values=result.values, unconfirmed=True)
        self._last_end = self._monotonic()
        if result.outcome in (Outcome.OK, Outcome.REFUSED):
            self._request_answered()
        if result.reason is FailReason.NO_REPLY:
            self._timed_out = True
        if result.outcome is Outcome.FAILED:
            await self._sleep(QUIET_AFTER_FAILURE_S)
        return result

    # ---- connection ----------------------------------------------------------------------

    async def _ensure_connected(self) -> bool:
        """Connected now, or one reconnect attempt if the backoff wait has elapsed."""
        if self._client is not None and self._client.connected:
            return True
        self._drop()
        if self._monotonic() < self._next_attempt_at:
            return False
        try:
            self._client = await self._connector()
        except Exception:  # noqa: BLE001 - whatever the connector raises, the attempt failed
            self._back_off()
            return False
        self._timed_out = False
        self._unproven = True  # the backoff resets only once a request is answered on this connection
        return True

    def _back_off(self) -> None:
        self._next_attempt_at = self._monotonic() + self._backoff_s
        self._backoff_s = min(self._backoff_s * 2, BACKOFF_MAX_S)

    def _request_answered(self) -> None:
        self._unproven = False
        self._backoff_s = BACKOFF_START_S

    def _flush_stale_stream(self) -> None:
        """With RTU framing a late reply may be taken for the next request's; reopening flushes the stream."""
        if self._framing is Framing.RTU and self._timed_out:
            self._drop()

    def _drop(self) -> None:
        if self._client is not None:
            self._client.close()
        self._client = None
        self._timed_out = False

    def _after_loss(self, spec: BlockSpec) -> BlockResult:
        self._drop()
        self._last_end = self._monotonic()
        if self._unproven:
            self._back_off()  # lost before any request was answered: the link is not healthy yet
        else:
            self._next_attempt_at = self._last_end + QUIET_AFTER_FAILURE_S  # the quiet period, as after a failure
        return _failed(spec, FailReason.CONNECTION_LOST)

    async def _wait_gap(self) -> None:
        if self._last_end is None:
            return
        remaining = self._profile.read_rules.min_gap_s - (self._monotonic() - self._last_end)
        if remaining > 0:
            await self._sleep(remaining)

    # ---- writes --------------------------------------------------------------------------

    async def write(self, key: str, value: float | int | bool) -> WriteResult:
        """Write one allowlisted register once, then read it back.

        Raises PermissionError (profile unverified or key off its allowlist) or ValueError (bad
        value) before any I/O, connecting included. A write is never retried: after a timeout it
        may have been applied, and with one master a mismatch is reported instead of repaired.
        """
        raw = codec.encode(self._profile, key, value)
        register = self._profile.register(key)
        block = self._profile.poll_block_for(register)
        if block is None:  # unreachable for a validated profile; refuse rather than write blind
            raise PermissionError(f"{key}: not covered by the poll plan, so a write cannot be read back")

        async with self._lock:
            self._flush_stale_stream()
            if not await self._ensure_connected():
                return WriteResult(key, WriteStatus.FAILED, raw, reason=FailReason.CONNECTION_LOST)
            await self._wait_gap()
            assert self._client is not None
            try:
                if register.table is Table.COIL:
                    reply = await self._client.write_coil(register.address, bool(raw), device_id=self._unit_id)
                else:
                    reply = await self._client.write_register(register.address, raw, device_id=self._unit_id)
            except ConnectionException, OSError:
                self._after_loss(_spec(block))
                return WriteResult(key, WriteStatus.FAILED, raw, reason=FailReason.CONNECTION_LOST)
            except ModbusException:
                self._last_end = self._monotonic()
                self._timed_out = True
                await self._sleep(QUIET_AFTER_FAILURE_S)
                return WriteResult(key, WriteStatus.FAILED, raw, reason=FailReason.NO_REPLY)
            self._last_end = self._monotonic()
            self._request_answered()
            if reply.isError():
                code = reply.exception_code
                await self._sleep(QUIET_AFTER_FAILURE_S)
                reason = FailReason.GATEWAY_EXCEPTION if code in GATEWAY_EXCEPTION_CODES else REFUSED
                return WriteResult(key, WriteStatus.FAILED, raw, reason=reason, exception_code=code)

            back = await self._read_locked(_spec(block))
        if back.outcome is not Outcome.OK or back.unconfirmed or back.values is None:
            reason = back.reason.value if back.reason else REFUSED
            return WriteResult(key, WriteStatus.FAILED, raw, reason=reason, exception_code=back.exception_code)
        read_back = back.values[register.address - block.start]
        status = WriteStatus.CONFIRMED if read_back == raw else WriteStatus.MISMATCH
        return WriteResult(key, status, raw, read_back=read_back)


def _spec(block: BlockDef) -> BlockSpec:
    return BlockSpec(block.table, block.start, block.count)


def _repeatable(result: BlockResult) -> bool:
    return result.outcome is Outcome.FAILED and result.reason in (
        FailReason.NO_REPLY,
        FailReason.GATEWAY_EXCEPTION,
        FailReason.WRONG_LENGTH,
    )


def _failed(spec: BlockSpec, reason: FailReason) -> BlockResult:
    return BlockResult(spec, Outcome.FAILED, reason=reason)
