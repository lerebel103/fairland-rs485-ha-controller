"""Validators and command handler for the connection settings (spec S2-S5).

Each validator takes the raw MQTT payload and returns the parsed value or
raises ``ValueError``; nothing else escapes. Payloads are never stripped.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import math
import re
from collections.abc import Awaitable, Callable

from app.ha import topics
from app.ha.discovery import HOST_PATTERN
from app.ha.keys import Keys
from app.ha.ports import GatewayPort, SettingRejectedError, SettingsPort
from app.ha.state import Message
from app.log_throttle import LogThrottle, safe_text

log = logging.getLogger(__name__)

_DIGITS = re.compile(r"[0-9]{1,5}")


def _decode(raw: str | bytes) -> str:
    if isinstance(raw, str):
        return raw
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise ValueError("payload is not valid UTF-8") from exc


def validate_host(raw: str | bytes) -> str:
    s = _decode(raw)
    if "://" in s or "/" in s or re.fullmatch(HOST_PATTERN, s) is None:
        raise ValueError("invalid host")
    return s


def _validate_int(raw: str | bytes, lo: int, hi: int) -> int:
    s = _decode(raw)
    if not s.isascii() or _DIGITS.fullmatch(s) is None:
        raise ValueError("not an integer")
    value = int(s)
    if not lo <= value <= hi:
        raise ValueError(f"out of range {lo}..{hi}")
    return value


def validate_port(raw: str | bytes) -> int:
    return _validate_int(raw, 1, 65535)


def validate_interval(raw: str | bytes) -> int:
    return _validate_int(raw, 1, 30)


_TIMEOUT_TEXT = re.compile(r"[0-9]{1,2}(\.[0-9])?")


def validate_timeout(raw: str | bytes) -> float:
    s = _decode(raw)
    if not s.isascii() or _TIMEOUT_TEXT.fullmatch(s) is None:
        raise ValueError("not a timeout")
    value = float(s)
    if not 0.2 <= value <= 30:
        raise ValueError("out of range 0.2..30")
    return value


def validate_retries(raw: str | bytes) -> int:
    return _validate_int(raw, 0, 5)


DEFAULT_PORT = 4196
DEFAULT_INTERVAL_S = 5
DEFAULT_TIMEOUT_S = 0.5
DEFAULT_RETRIES = 2
RECONNECT_DEBOUNCE_S = 2.0

HOST, PORT, INTERVAL = "gateway_host", "gateway_port", "poll_interval"
TIMEOUT, RETRIES = "modbus_timeout", "modbus_retries"
# setting key -> attribute name used by SettingsPort.update()
_STORE_NAME = {
    HOST: "gateway_host",
    PORT: "gateway_port",
    INTERVAL: "poll_interval_s",
    TIMEOUT: "modbus_timeout",
    RETRIES: "modbus_retries",
}
_VALIDATORS = {
    HOST: validate_host,
    PORT: validate_port,
    INTERVAL: validate_interval,
    TIMEOUT: validate_timeout,
    RETRIES: validate_retries,
}


class SettingsHandler:
    """Applies setting commands: validate, persist, echo, and debounce the gateway reconnect.

    Holds its own effective values. After `handle`, `last_change` is the key of the setting that
    changed (`gateway_host`, `gateway_port`, `poll_interval`, `modbus_timeout` or `modbus_retries`),
    or None when nothing changed;
    the bridge uses `poll_interval` to republish discovery with the new `expire_after`.
    """

    def __init__(
        self,
        settings: SettingsPort,
        gateway: GatewayPort,
        node: str,
        *,
        throttle: LogThrottle | None = None,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ) -> None:
        self._settings = settings
        self._gateway = gateway
        self._node = node
        self._throttle = throttle or LogThrottle(log)
        self._sleep = sleep
        self._reconnect_task: asyncio.Task[None] | None = None
        self._apply_tasks: set[asyncio.Task[None]] = set()  # timeout applies still waiting for the client
        self.last_change: str | None = None

        host = settings.gateway_host
        self._host: str | None = host or None
        if self._host is None:
            self._throttle.warning(Keys.HOST_MISSING, "gateway host is not configured; no connection will be opened")
        port = settings.gateway_port
        port_ok = isinstance(port, int) and not isinstance(port, bool) and 1 <= port <= 65535
        self._port = port if port_ok else DEFAULT_PORT
        interval = settings.poll_interval_s
        if isinstance(interval, int) and not isinstance(interval, bool) and 1 <= interval <= 30:
            self._interval = interval
        else:
            self._interval = DEFAULT_INTERVAL_S
            self._throttle.warning(
                Keys.INTERVAL_RANGE, "stored poll interval is missing or outside 1..30; using %d s", DEFAULT_INTERVAL_S
            )
        timeout = settings.modbus_timeout
        if (
            isinstance(timeout, int | float)
            and not isinstance(timeout, bool)
            and math.isfinite(timeout)
            and 0.2 <= timeout <= 30
        ):
            self._timeout = float(timeout)
        else:
            self._timeout = DEFAULT_TIMEOUT_S
            self._throttle.warning(
                Keys.TIMEOUT_RANGE, "stored Modbus timeout is missing or outside 0.2..30; using %g s", DEFAULT_TIMEOUT_S
            )
        retries = settings.modbus_retries
        if isinstance(retries, int) and not isinstance(retries, bool) and 0 <= retries <= 5:
            self._retries = retries
        else:
            self._retries = DEFAULT_RETRIES
            self._throttle.warning(
                Keys.RETRIES_RANGE, "stored Modbus retries are missing or outside 0..5; using %d", DEFAULT_RETRIES
            )

    @property
    def host(self) -> str | None:
        return self._host

    @property
    def port(self) -> int:
        return self._port

    @property
    def interval(self) -> int:
        return self._interval

    @property
    def timeout(self) -> float:
        return self._timeout

    @property
    def retries(self) -> int:
        return self._retries

    def _value(self, key: str) -> str | int | float | None:
        return {
            HOST: self._host,
            PORT: self._port,
            INTERVAL: self._interval,
            TIMEOUT: self._timeout,
            RETRIES: self._retries,
        }[key]

    def _echo(self, key: str) -> list[Message]:
        value = self._value(key)
        if value is None:
            return []
        text = f"{value:g}" if key == TIMEOUT else str(value)
        return [Message(topics.setting_state(self._node, key), text, True)]

    def startup_messages(self) -> list[Message]:
        return [m for key in (HOST, PORT, INTERVAL, TIMEOUT, RETRIES) for m in self._echo(key)]

    async def handle(self, topic: str, payload: bytes, retained: bool) -> list[Message]:
        self.last_change = None
        key = next((k for k in _VALIDATORS if topic == topics.setting_command(self._node, k)), None)
        if key is None:
            self._throttle.warning(Keys.SETTING_UNKNOWN, "command on unknown settings topic ignored")
            return []
        if retained:
            self._throttle.warning(Keys.SETTING_RETAINED, "retained settings command ignored")
            return self._echo(key)
        try:
            value = _VALIDATORS[key](payload)
        except ValueError:
            self._throttle.warning(
                Keys.SETTING_INVALID,
                "rejected %s command: %s",
                key,
                safe_text(payload.decode("utf-8", errors="replace")),
            )
            return self._echo(key)
        if value == self._value(key):
            return self._echo(key)

        try:
            self._settings.update(**{_STORE_NAME[key]: value})
        except SettingRejectedError as exc:
            # The store refused it: keep the old value, tell Home Assistant, do not reconnect
            self._throttle.warning(Keys.SETTING_REJECTED, "%s was refused by the config: %s", key, safe_text(exc))
            return self._echo(key)
        except Exception:
            self._throttle.error(Keys.PERSIST_FAILED, "could not persist %s; the new value stays in effect", key)
        if key == HOST:
            self._host = value  # type: ignore[assignment]
        elif key == PORT:
            self._port = value  # type: ignore[assignment]
        elif key == INTERVAL:
            self._interval = value  # type: ignore[assignment]
        elif key == TIMEOUT:
            self._timeout = value  # type: ignore[assignment]
        else:
            self._retries = value  # type: ignore[assignment]
        self.last_change = key
        if key in (HOST, PORT):
            self._schedule_reconnect()
        elif key in (TIMEOUT, RETRIES):
            await self._apply_to_gateway(key, value)
        return self._echo(key)

    async def _apply_to_gateway(self, key: str, value: float | int) -> None:
        if key != TIMEOUT:
            await self._apply(key, value)
            return
        # A timeout change waits for the client's lock (one read and its repeats). The config and this
        # handler already hold the new value, so a cancelled handler (the MQTT session failed) must not
        # strand the client on the old one: the apply runs as a tracked task that outlives the handler.
        task = asyncio.get_running_loop().create_task(self._apply(key, value))
        self._apply_tasks.add(task)
        task.add_done_callback(self._apply_tasks.discard)
        await asyncio.shield(task)

    async def _apply(self, key: str, value: float | int) -> None:
        try:
            if key == TIMEOUT:
                await self._gateway.set_timeout(float(value))
            else:
                self._gateway.set_retries(int(value))
        except Exception:
            self._throttle.warning(
                Keys.APPLY_FAILED, "could not apply %s to the gateway; the setting stays as entered", key
            )

    def _schedule_reconnect(self) -> None:
        if self._reconnect_task is not None and not self._reconnect_task.done():
            self._reconnect_task.cancel()
        self._reconnect_task = asyncio.get_running_loop().create_task(self._reconnect_later())

    async def _reconnect_later(self) -> None:
        await self._sleep(RECONNECT_DEBOUNCE_S)
        if self._host is None:
            return
        try:
            await self._gateway.reconnect(self._host, self._port)
        except Exception:
            self._throttle.warning(Keys.RECONNECT_FAILED, "gateway reconnect failed; the setting stays as entered")

    async def aclose(self) -> None:
        pending = [t for t in (self._reconnect_task, *self._apply_tasks) if t is not None and not t.done()]
        for task in pending:
            task.cancel()
        for task in pending:
            with contextlib.suppress(asyncio.CancelledError):
                await task
