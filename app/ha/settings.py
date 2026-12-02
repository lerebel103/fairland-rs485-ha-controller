"""Validators and command handler for the connection settings (spec S2-S5).

Each validator takes the raw MQTT payload and returns the parsed value or
raises ``ValueError``; nothing else escapes. Payloads are never stripped.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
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


DEFAULT_PORT = 4196
DEFAULT_INTERVAL_S = 5
RECONNECT_DEBOUNCE_S = 2.0

HOST, PORT, INTERVAL = "gateway_host", "gateway_port", "poll_interval"
# setting key -> attribute name used by SettingsPort.update()
_STORE_NAME = {HOST: "gateway_host", PORT: "gateway_port", INTERVAL: "poll_interval_s"}
_VALIDATORS = {HOST: validate_host, PORT: validate_port, INTERVAL: validate_interval}


class SettingsHandler:
    """Applies setting commands: validate, persist, echo, and debounce the gateway reconnect.

    Holds its own effective values. After `handle`, `last_change` is the key of the setting that
    changed (`gateway_host`, `gateway_port` or `poll_interval`), or None when nothing changed;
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

    @property
    def host(self) -> str | None:
        return self._host

    @property
    def port(self) -> int:
        return self._port

    @property
    def interval(self) -> int:
        return self._interval

    def _value(self, key: str) -> str | int | None:
        return {HOST: self._host, PORT: self._port, INTERVAL: self._interval}[key]

    def _echo(self, key: str) -> list[Message]:
        value = self._value(key)
        if value is None:
            return []
        return [Message(topics.setting_state(self._node, key), str(value), True)]

    def startup_messages(self) -> list[Message]:
        return [m for key in (HOST, PORT, INTERVAL) for m in self._echo(key)]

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
        else:
            self._interval = value  # type: ignore[assignment]
        self.last_change = key
        if key in (HOST, PORT):
            self._schedule_reconnect()
        return self._echo(key)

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
        task = self._reconnect_task
        if task is not None and not task.done():
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task
