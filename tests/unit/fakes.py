"""Test doubles for the probe and the controller client: no test opens a socket or really sleeps."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass
from types import SimpleNamespace
from typing import Any

import aiomqtt
from pymodbus.exceptions import ConnectionException, ModbusIOException

from app.ha.ports import CommandRejectedError
from app.modbus.readonly_link import BlockResult, BlockSpec


class FakeClock:
    def __init__(self, start: float = 1000.0) -> None:
        self.now = start
        self.sleeps: list[float] = []

    def monotonic(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds

    async def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        self.now += seconds


@dataclass(frozen=True)
class Action:
    kind: str
    payload: Any = None


def bits(values: list[int | bool]) -> Action:
    return Action("bits", list(values))


def registers(values: list[int]) -> Action:
    return Action("registers", list(values))


def error(code: int) -> Action:
    return Action("error", code)


def ack() -> Action:
    """A normal reply to a write."""
    return Action("ack")


def no_reply() -> Action:
    return Action("no_reply")


def lost() -> Action:
    return Action("lost")


@dataclass(frozen=True)
class Call:
    method: str
    address: int
    count: int
    device_id: int
    time: float
    value: Any = None  # the value of a write


_MEMBERS = {
    "connected",
    "read_coils",
    "read_discrete_inputs",
    "read_holding_registers",
    "read_input_registers",
    "close",
}


class FakeClient:
    """Implements `ReadClient`. Any other attribute access fails the test."""

    def __init__(
        self,
        clock: FakeClock,
        actions: list[Action] | None = None,
        on_request: Callable[[int], None] | None = None,
    ) -> None:
        self._clock = clock
        self._actions = list(actions or [])
        self._on_request = on_request
        self.calls: list[Call] = []
        self.ends: list[float] = []
        self.closed = 0
        self._connected = True

    def script(self, *actions: Action) -> None:
        self._actions.extend(actions)

    def __getattr__(self, name: str) -> Any:
        raise AssertionError(f"the link used a client member outside ReadClient: {name}")

    @property
    def connected(self) -> bool:
        return self._connected

    @connected.setter
    def connected(self, value: bool) -> None:
        self._connected = value

    def close(self) -> None:
        self.closed += 1

    async def _call(self, method: str, address: int, count: int, device_id: int, value: Any = None) -> Any:
        index = len(self.calls)
        self.calls.append(Call(method, address, count, device_id, self._clock.now, value))
        if self._on_request is not None:
            self._on_request(index)
        action = self._actions.pop(0)
        self.ends.append(self._clock.now)
        match action.kind:
            case "bits":
                padded = list(action.payload) + [False] * (-len(action.payload) % 8)
                return SimpleNamespace(isError=lambda: False, bits=padded)
            case "registers":
                return SimpleNamespace(isError=lambda: False, registers=action.payload)
            case "ack":
                return SimpleNamespace(isError=lambda: False)
            case "error":
                return SimpleNamespace(isError=lambda: True, exception_code=action.payload)
            case "no_reply":
                raise ModbusIOException("no reply")
            case "lost":
                self._connected = False
                raise ConnectionException("lost")
        raise AssertionError(action.kind)

    async def read_coils(self, address: int, *, count: int, device_id: int) -> Any:
        return await self._call("read_coils", address, count, device_id)

    async def read_discrete_inputs(self, address: int, *, count: int, device_id: int) -> Any:
        return await self._call("read_discrete_inputs", address, count, device_id)

    async def read_holding_registers(self, address: int, *, count: int, device_id: int) -> Any:
        return await self._call("read_holding_registers", address, count, device_id)

    async def read_input_registers(self, address: int, *, count: int, device_id: int) -> Any:
        return await self._call("read_input_registers", address, count, device_id)


class FakeWritableClient(FakeClient):
    """Adds the two write calls the controller client uses. The probe's fake deliberately lacks them."""

    async def write_coil(self, address: int, value: bool, *, device_id: int) -> Any:
        return await self._call("write_coil", address, 1, device_id, value)

    async def write_register(self, address: int, value: int, *, device_id: int) -> Any:
        return await self._call("write_register", address, 1, device_id, value)


class FakeSettings:
    """Implements `SettingsPort`; records `update()` calls and applies them."""

    def __init__(
        self,
        gateway_host: str | None = None,
        gateway_port: int = 4196,
        poll_interval_s: int = 5,
        modbus_timeout: float = 0.5,
        modbus_retries: int = 2,
    ) -> None:
        self.gateway_host = gateway_host
        self.gateway_port = gateway_port
        self.poll_interval_s = poll_interval_s
        self.modbus_timeout = modbus_timeout
        self.modbus_retries = modbus_retries
        self.updates: list[dict[str, str | int | float]] = []

    def update(self, **changes: str | int | float) -> None:
        self.updates.append(dict(changes))
        for name, value in changes.items():
            setattr(self, name, value)


class FakeCommands:
    """A `CommandPort` that records what was queued. Set `reject` to make `enqueue` refuse."""

    def __init__(self, *, reject: bool = False) -> None:
        self.calls: list[tuple[str, bool | int | float]] = []
        self.reject = reject

    def enqueue_all(self, commands) -> None:
        if self.reject:
            raise CommandRejectedError("queue full")
        self.calls.extend(commands)


class FakeGateway:
    """Implements `GatewayPort`; records `reconnect()`, `set_timeout()` and `set_retries()` calls."""

    def __init__(self) -> None:
        self.reconnects: list[tuple[str, int]] = []
        self.timeouts: list[float] = []
        self.retries: list[int] = []
        self.fail_apply = False

    async def reconnect(self, host: str, port: int) -> None:
        self.reconnects.append((host, port))

    async def set_timeout(self, seconds: float) -> None:
        if self.fail_apply:
            raise RuntimeError("apply failed")
        self.timeouts.append(seconds)

    def set_retries(self, retries: int) -> None:
        if self.fail_apply:
            raise RuntimeError("apply failed")
        self.retries.append(retries)


class FakeLink:
    """A `BlockReader` returning scripted results and recording the specs asked for."""

    def __init__(self, results: list[BlockResult] | Callable[[BlockSpec], BlockResult]) -> None:
        self._results = results
        self.asked: list[BlockSpec] = []

    async def read_block(self, spec: BlockSpec) -> BlockResult:
        self.asked.append(spec)
        if callable(self._results):
            return self._results(spec)
        return self._results.pop(0)


@dataclass(frozen=True)
class FakeIncoming:
    topic: str
    payload: bytes
    retain: bool = False


class _FakeContext:
    def __init__(self, fake: FakeMqtt) -> None:
        self._fake = fake

    async def __aenter__(self) -> FakeMqtt:
        fake = self._fake
        fake.connects += 1
        if fake.connect_failures > 0:
            fake.connect_failures -= 1
            raise aiomqtt.MqttError("fake connect failure")
        fake.connected = True
        fake.incoming = asyncio.Queue()
        return fake

    async def __aexit__(self, *exc: object) -> None:
        self._fake.connected = False
        self._fake.disconnects += 1


class FakeMqtt:
    """Implements `MqttSession` and is itself the `Connector`; no socket is ever opened.

    `events` is the ordered log of publishes and subscriptions; each connect starts a fresh
    incoming queue. `publishes` and `subscriptions` are derived views.
    """

    def __init__(self) -> None:
        self.events: list[tuple] = []
        self.wills: list[Any] = []
        self.brokers: list[Any] = []
        self.connects = 0
        self.disconnects = 0
        self.connected = False
        self.connect_failures = 0
        self.publish_failures = 0
        self.incoming: asyncio.Queue[FakeIncoming | None] = asyncio.Queue()

    def __call__(self, broker: Any, will: Any) -> _FakeContext:
        self.brokers.append(broker)
        self.wills.append(will)
        return _FakeContext(self)

    @property
    def publishes(self) -> list[tuple[str, str | bytes, int, bool]]:
        return [e[1:] for e in self.events if e[0] == "publish"]

    @property
    def subscriptions(self) -> list[tuple[str, int]]:
        return [e[1:] for e in self.events if e[0] == "subscribe"]

    def published(self, topic: str) -> list[tuple[str | bytes, int, bool]]:
        return [(p, q, r) for t, p, q, r in self.publishes if t == topic]

    def fail_next_publish(self, count: int = 1) -> None:
        self.publish_failures += count

    def inject(self, topic: str, payload: bytes | str, retain: bool = False) -> None:
        data = payload.encode() if isinstance(payload, str) else payload
        self.incoming.put_nowait(FakeIncoming(topic, data, retain))

    async def publish(self, topic: str, payload: str | bytes, *, qos: int, retain: bool) -> None:
        if self.publish_failures > 0:
            self.publish_failures -= 1
            raise aiomqtt.MqttError("fake publish failure")
        self.events.append(("publish", topic, payload, qos, retain))

    async def subscribe(self, topic: str, qos: int) -> None:
        self.events.append(("subscribe", topic, qos))

    async def messages(self) -> AsyncIterator[FakeIncoming]:
        while True:
            item = await self.incoming.get()
            if item is None:
                return
            yield item
