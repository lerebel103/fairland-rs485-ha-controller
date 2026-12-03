"""The one request sender of the write-check program (change `write-check`).

`WriteCheckLink` reads blocks of the selected board's poll plan and writes single values to the
write-check candidates, and nothing else. It reaches the Modbus client only through
`READ_METHODS` and `WRITE_METHODS`: the four reads, `write_coil` (function 05) and
`write_register` (function 06). Multi-value writes (15, 16) cannot be issued through it. It applies
the board's request spacing, the quiet time after a failure and the probe's reply classification,
and it records every request it sends for the transcript.

Only `app.modbus.write_check` uses this module. The controller never imports it.
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from typing import Any, Protocol

from pymodbus.exceptions import ConnectionException, ModbusException

from app.modbus.model import Table
from app.modbus.readonly_link import (
    GATEWAY_EXCEPTION_CODES,
    QUIET_AFTER_FAILURE_S,
    READ_METHODS,
    BlockResult,
    BlockSpec,
    FailReason,
    Outcome,
    classify_reply,
)

WRITE_METHODS: dict[Table, str] = {Table.COIL: "write_coil", Table.HOLDING: "write_register"}
FUNCTION_CODES: dict[str, int] = {
    "read_coils": 1,
    "read_discrete_inputs": 2,
    "read_holding_registers": 3,
    "read_input_registers": 4,
    "write_coil": 5,
    "write_register": 6,
}


class WriteClient(Protocol):
    """The part of pymodbus' AsyncModbusTcpClient that the link uses."""

    @property
    def connected(self) -> bool: ...

    async def read_coils(self, address: int, *, count: int, device_id: int) -> Any: ...
    async def read_discrete_inputs(self, address: int, *, count: int, device_id: int) -> Any: ...
    async def read_holding_registers(self, address: int, *, count: int, device_id: int) -> Any: ...
    async def read_input_registers(self, address: int, *, count: int, device_id: int) -> Any: ...
    async def write_coil(self, address: int, value: bool, *, device_id: int) -> Any: ...
    async def write_register(self, address: int, value: int, *, device_id: int) -> Any: ...
    def close(self) -> None: ...


@dataclass(frozen=True, slots=True)
class WriteOutcome:
    table: Table
    address: int
    raw: int
    outcome: Outcome  # OK (acknowledged), REFUSED (Modbus exception from the pump) or FAILED
    reason: FailReason | None = None  # set only when FAILED
    exception_code: int | None = None  # set for REFUSED and for a gateway exception
    unconfirmed: bool = False  # RTU: acknowledged after an earlier timeout, so the ack may be stale


class WriteAbortedError(Exception):
    """A test write was not sent because a stop was requested while waiting for the bus gap."""


class WriteCheckLink:
    def __init__(
        self,
        client: WriteClient,
        *,
        unit_id: int,
        read_blocks: frozenset[BlockSpec],
        write_targets: Mapping[tuple[Table, int], frozenset[int]],
        min_gap_s: float,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
        monotonic: Callable[[], float] = time.monotonic,
        order_matched: bool = False,
    ) -> None:
        for table, _ in write_targets:
            if table not in WRITE_METHODS:
                raise ValueError(f"{table} is not writable")
        self._client = client
        self._unit_id = unit_id
        self._read_blocks = read_blocks
        self._write_targets = dict(write_targets)
        self._min_gap_s = min_gap_s
        self._sleep = sleep
        self._monotonic = monotonic
        self._order_matched = order_matched
        self._timed_out_before = False
        self._last_end: float | None = None
        self._connection_lost = False
        self.requests: list[dict[str, Any]] = []

    @property
    def connection_lost(self) -> bool:
        return self._connection_lost

    @property
    def connected(self) -> bool:
        return not self._connection_lost and self._client.connected

    def close(self) -> None:
        self._client.close()

    async def read_block(self, spec: BlockSpec) -> BlockResult:
        if spec not in self._read_blocks:
            raise ValueError(f"block {spec} is not in the allowed set")
        if self._connection_lost or not self._client.connected:
            self._connection_lost = True
            result = BlockResult(spec, Outcome.FAILED, reason=FailReason.CONNECTION_LOST)
            self._record(READ_METHODS[spec.table], spec.table, spec.start, result=result, count=spec.count)
            return result
        await self._wait_gap()
        method = READ_METHODS[spec.table]
        try:
            reply = await getattr(self._client, method)(spec.start, count=spec.count, device_id=self._unit_id)
        except ConnectionException, OSError:
            self._connection_lost = True
            result = BlockResult(spec, Outcome.FAILED, reason=FailReason.CONNECTION_LOST)
        except ModbusException:
            result = BlockResult(spec, Outcome.FAILED, reason=FailReason.NO_REPLY)
        except BaseException:
            self._record_unexpected(method, spec.table, spec.start, count=spec.count)
            await self._after_unexpected()
            raise
        else:
            try:
                result = classify_reply(spec, reply)
            except BaseException:
                self._record_unexpected(method, spec.table, spec.start, count=spec.count)
                await self._after_unexpected()
                raise
            if result.outcome is Outcome.OK and self._order_matched and self._timed_out_before:
                result = BlockResult(spec, Outcome.OK, values=result.values, unconfirmed=True)
        await self._after(result.outcome, result.reason)
        self._record(method, spec.table, spec.start, result=result, count=spec.count)
        return result

    async def write(
        self, table: Table, address: int, raw: int, *, abort_if: Callable[[], bool] | None = None
    ) -> WriteOutcome:
        """Write one value. `abort_if` is checked after the spacing wait, just before sending: a test write
        passes the stop flag so an interrupt during the wait sends nothing; a restore write passes none."""
        allowed = self._write_targets.get((table, address))
        if allowed is None:
            raise ValueError(f"{table.value} {address} is not a write-check target")
        if raw not in allowed or (table is Table.COIL and raw not in (0, 1)) or not 0 <= raw <= 0xFFFF:
            raise ValueError(f"{table.value} {address}: raw value {raw} is not allowed for this target")
        method = WRITE_METHODS[table]
        if self._connection_lost or not self._client.connected:
            self._connection_lost = True
            outcome = WriteOutcome(table, address, raw, Outcome.FAILED, reason=FailReason.CONNECTION_LOST)
            self._record(method, table, address, write=outcome)
            return outcome
        await self._wait_gap()
        if abort_if is not None and abort_if():
            raise WriteAbortedError(f"{table.value} {address}: stop requested before sending")
        value: bool | int = bool(raw) if table is Table.COIL else raw
        try:
            reply = await getattr(self._client, method)(address, value, device_id=self._unit_id)
        except ConnectionException, OSError:
            self._connection_lost = True
            outcome = WriteOutcome(table, address, raw, Outcome.FAILED, reason=FailReason.CONNECTION_LOST)
        except ModbusException:
            outcome = WriteOutcome(table, address, raw, Outcome.FAILED, reason=FailReason.NO_REPLY)
        except BaseException:
            self._record_unexpected(method, table, address, value=raw)
            await self._after_unexpected()
            raise
        else:
            try:
                is_error = reply.isError()
                code = reply.exception_code if is_error else None
            except BaseException:
                self._record_unexpected(method, table, address, value=raw)
                await self._after_unexpected()
                raise
            if is_error:
                if code in GATEWAY_EXCEPTION_CODES:
                    outcome = WriteOutcome(
                        table, address, raw, Outcome.FAILED, reason=FailReason.GATEWAY_EXCEPTION, exception_code=code
                    )
                else:
                    outcome = WriteOutcome(table, address, raw, Outcome.REFUSED, exception_code=code)
            else:
                stale = self._order_matched and self._timed_out_before
                outcome = WriteOutcome(table, address, raw, Outcome.OK, unconfirmed=stale)
        await self._after(outcome.outcome, outcome.reason)
        self._record(method, table, address, write=outcome)
        return outcome

    async def _wait_gap(self) -> None:
        if self._last_end is not None:
            remaining = self._min_gap_s - (self._monotonic() - self._last_end)
            if remaining > 0:
                await self._sleep(remaining)

    async def _after_unexpected(self) -> None:
        """An exception the link cannot classify: keep the spacing and the quiet time for the recovery write."""
        self._last_end = self._monotonic()
        self._timed_out_before = True
        await self._sleep(QUIET_AFTER_FAILURE_S)

    async def _after(self, outcome: Outcome, reason: FailReason | None) -> None:
        self._last_end = self._monotonic()
        self._timed_out_before = self._timed_out_before or reason is FailReason.NO_REPLY
        if outcome is Outcome.FAILED and reason is not FailReason.CONNECTION_LOST:
            await self._sleep(QUIET_AFTER_FAILURE_S)

    def _record_unexpected(
        self, method: str, table: Table, address: int, *, count: int | None = None, value: int | None = None
    ) -> None:
        """An exception the link cannot classify: the request may have reached the pump, so it is on the record."""
        entry: dict[str, Any] = {"function_code": FUNCTION_CODES[method], "table": table.value, "address": address}
        if count is not None:
            entry["count"] = count
        if value is not None:
            entry["value"] = value
        entry |= {"outcome": Outcome.FAILED.value, "reason": "unexpected_error", "exception_code": None}
        self.requests.append(entry)

    def _record(
        self,
        method: str,
        table: Table,
        address: int,
        *,
        result: BlockResult | None = None,
        count: int | None = None,
        write: WriteOutcome | None = None,
    ) -> None:
        entry: dict[str, Any] = {"function_code": FUNCTION_CODES[method], "table": table.value, "address": address}
        if result is not None:
            entry |= {
                "count": count,
                "outcome": result.outcome.value,
                "values": list(result.values) if result.values is not None else None,
                "reason": result.reason.value if result.reason else None,
                "exception_code": result.exception_code,
                "unconfirmed": result.unconfirmed,
            }
        if write is not None:
            entry |= {
                "value": write.raw,
                "outcome": write.outcome.value,
                "reason": write.reason.value if write.reason else None,
                "exception_code": write.exception_code,
                "unconfirmed": write.unconfirmed,
            }
        self.requests.append(entry)
