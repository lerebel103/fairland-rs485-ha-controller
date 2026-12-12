"""The MQTT shell: one session, discovery, state publishing and command intake (spec P1, P2.3, P2.4, P3, P11).

Everything with logic lives in the pure modules next to this one; this class sequences them
over an `MqttSession`. Tests use a fake session, `aiomqtt_connector` is the real one.

QoS: retained messages (discovery, availability, settings state) use QoS 1. Non-retained
state and diagnostics use QoS 0: a lost reading is replaced by the next poll, and QoS 1
would only queue stale ones behind a slow broker.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import random
import re
from collections.abc import AsyncIterator, Awaitable, Callable, Mapping
from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass, field, replace
from typing import TYPE_CHECKING, Protocol

import aiomqtt

from app.ha import topics
from app.ha.controls import ControlHandler, build_controls
from app.ha.discovery import (
    HOST_PATTERN,
    build_discovery,
    control_discovery_topics,
    retired_discovery_topics,
    superseded_discovery_topics,
)
from app.ha.keys import Keys
from app.ha.ports import PollSnapshot, SettingsPort
from app.ha.settings import INTERVAL, RETRIES, TIMEOUT, SettingsHandler
from app.ha.state import (
    Diagnostics,
    Message,
    PumpLink,
    advance_diagnostics,
    advance_link,
    availability_message,
    build_state_messages,
    control_state_messages,
    unnamed_values,
)
from app.log_throttle import LogThrottle, safe_text

if TYPE_CHECKING:
    from app.modbus.model import BoardProfile

log = logging.getLogger(__name__)

BACKOFF_START_S = 1.0
BACKOFF_CAP_S = 60.0
BIRTH_DELAY_MAX_S = 5.0
KEEPALIVE_S = 60
SETTING_HOST, SETTING_PORT, SETTING_USERNAME, SETTING_PASSWORD = (
    "mqtt_host",
    "mqtt_port",
    "mqtt_username",
    "mqtt_password",
)


# --- broker configuration -----------------------------------------------------------------------


class BrokerConfigError(ValueError):
    """A broker setting is missing or invalid. Names the setting, never its value."""

    def __init__(self, setting: str) -> None:
        super().__init__(f"MQTT broker setting '{setting}' is missing or invalid")
        self.setting = setting


@dataclass(frozen=True, slots=True)
class BrokerConfig:
    host: str
    port: int
    username: str | None
    password: str | None = field(repr=False)


def _optional_text(value: object, setting: str) -> str | None:
    if value is None or value == "":
        return None
    if not isinstance(value, str):
        raise BrokerConfigError(setting)
    return value


def validate_broker(host: object, port: object, username: object, password: object) -> BrokerConfig:
    """Check the raw settings; raise `BrokerConfigError` naming the first bad one (P1.5)."""
    if not isinstance(host, str) or re.fullmatch(HOST_PATTERN, host) is None or "/" in host:
        raise BrokerConfigError(SETTING_HOST)
    if isinstance(port, str) and port.isascii() and port.isdigit() and len(port) <= 5:
        port = int(port)
    if not isinstance(port, int) or isinstance(port, bool) or not 1 <= port <= 65535:
        raise BrokerConfigError(SETTING_PORT)
    user = _optional_text(username, SETTING_USERNAME)
    secret = _optional_text(password, SETTING_PASSWORD)
    if secret is not None and user is None:
        raise BrokerConfigError(SETTING_USERNAME)
    return BrokerConfig(host, port, user, secret)


# --- session seam -------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Will:
    topic: str
    payload: str
    qos: int
    retain: bool


class IncomingMessage(Protocol):
    topic: str
    payload: bytes
    retain: bool


class MqttSession(Protocol):
    async def publish(self, topic: str, payload: str | bytes, *, qos: int, retain: bool) -> None: ...

    async def subscribe(self, topic: str, qos: int) -> None: ...

    def messages(self) -> AsyncIterator[IncomingMessage]: ...


Connector = Callable[[BrokerConfig, Will], AbstractAsyncContextManager[MqttSession]]


@dataclass(frozen=True, slots=True)
class _Incoming:
    topic: str
    payload: bytes
    retain: bool


class _AiomqttSession:
    def __init__(self, client: aiomqtt.Client) -> None:
        self._client = client

    async def publish(self, topic: str, payload: str | bytes, *, qos: int, retain: bool) -> None:
        await self._client.publish(topic, payload, qos=qos, retain=retain)

    async def subscribe(self, topic: str, qos: int) -> None:
        await self._client.subscribe(topic, qos=qos)

    async def messages(self) -> AsyncIterator[IncomingMessage]:
        async for message in self._client.messages:
            payload = message.payload
            if isinstance(payload, str):
                data = payload.encode()
            elif isinstance(payload, bytes | bytearray):
                data = bytes(payload)
            else:
                data = b""
            yield _Incoming(message.topic.value, data, bool(message.retain))


@contextlib.asynccontextmanager
async def aiomqtt_connector(broker: BrokerConfig, will: Will) -> AsyncIterator[MqttSession]:
    """The only place the aiomqtt client is built."""
    client = aiomqtt.Client(
        hostname=broker.host,
        port=broker.port,
        username=broker.username,
        password=broker.password,
        will=aiomqtt.Will(will.topic, will.payload, qos=will.qos, retain=will.retain),
        keepalive=KEEPALIVE_S,
    )
    async with client:
        yield _AiomqttSession(client)


def backoff_delay(attempt: int) -> float:
    """1 s doubling per failed attempt, capped at 60 s (P1.3)."""
    if attempt >= 6:
        return BACKOFF_CAP_S
    return min(BACKOFF_START_S * 2 ** max(attempt, 0), BACKOFF_CAP_S)


# --- the bridge ---------------------------------------------------------------------------------


class HaBridge:
    def __init__(
        self,
        profile: BoardProfile,
        node: str,
        version: str,
        broker: BrokerConfig,
        connector: Connector,
        settings_handler: SettingsHandler,
        settings: SettingsPort,
        *,
        control_handler: ControlHandler | None = None,
        throttle: LogThrottle | None = None,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
        rng: Callable[[], float] = random.random,
        backoff: Callable[[int], float] = backoff_delay,
    ) -> None:
        self._profile = profile
        self._node = node
        self._version = version
        self._broker = broker
        self._connector = connector
        self._handler = settings_handler
        self._settings = settings
        self._controls = build_controls(profile)
        self._control_handler = control_handler
        self._control_topics = frozenset(control_handler.command_topics) if control_handler is not None else frozenset()
        self._throttle = throttle or LogThrottle(log)
        self._sleep = sleep
        self._rng = rng
        self._backoff = backoff
        self._will = Will(topics.app_availability(node), "offline", 1, True)
        self._commands = {
            topics.setting_command(node, key) for key in ("gateway_host", "gateway_port", INTERVAL, TIMEOUT, RETRIES)
        }
        self._slot: PollSnapshot | None = None
        self._latest: PollSnapshot | None = None  # the newest offered pass, merged with later read-backs
        self._event = asyncio.Event()
        self._publish_lock = asyncio.Lock()  # one publisher at a time: a replay never overtakes a newer snapshot
        self._stop = asyncio.Event()
        self._closing = False
        self._attempt = 0
        self._session: MqttSession | None = None
        self._link = PumpLink(0, False)
        self._diag = Diagnostics(0, 0, 0, None, profile.key)
        self._cache_state: list[Message] = []
        self._cache_avail: Message | None = None
        self._published_state = False  # the first state message of this run has been logged
        self._pump_sent: str | None = None  # last pump availability payload sent in this session

    # -- public ------------------------------------------------------------------------------

    def offer(self, snapshot: PollSnapshot) -> None:
        """Hand over the newest snapshot. Never blocks; an unpublished older one is replaced (P11.2)."""
        # Link and diagnostics account for every pass, even one that is replaced before it is
        # published, so an outage of the broker does not hide failed passes.
        unnamed = unnamed_values(self._profile, snapshot)
        if unnamed:
            self._throttle.warning(Keys.UNNAMED, "raw value has no name in the board profile: %s", ", ".join(unnamed))
        self._link = advance_link(self._link, snapshot)
        if self._control_handler is not None:
            self._control_handler.observe(snapshot.values, self._link.online)
        self._diag = advance_diagnostics(self._diag, snapshot, len(unnamed))
        self._latest = snapshot
        self._slot = snapshot
        self._event.set()

    def offer_values(self, values: Mapping[str, float | int | bool]) -> None:
        """Publish values a write just read back, without counting a pass (spec K8).

        Link, diagnostics and poll timing stay as the last pass left them (K8.3). Ignored until a
        pass has been offered (K8.4).
        """
        if self._latest is None or not values:
            return
        merged = replace(self._latest, values={**self._latest.values, **values})
        self._latest = merged
        if self._control_handler is not None:
            self._control_handler.observe(merged.values, self._link.online)
        self._slot = merged
        self._event.set()

    async def shutdown(self) -> None:
        """Publish `offline` retained and make `run()` return. Discovery is left in place (P1.4)."""
        self._closing = True
        session = self._session
        if session is not None:
            try:
                await session.publish(self._will.topic, "offline", qos=1, retain=True)
            except aiomqtt.MqttError as exc:
                self._throttle.warning(Keys.PUBLISH, "could not publish offline on shutdown: %s", safe_text(exc))
        self._stop.set()

    async def run(self) -> None:
        self._attempt = 0
        while not self._stop.is_set():
            in_session = False
            try:
                async with self._connector(self._broker, self._will) as session:
                    in_session = True
                    self._session = session
                    try:
                        await self._serve(session)
                    except asyncio.CancelledError:
                        await self._offline_on_cancel(session)
                        raise
                    finally:
                        self._session = None
            except aiomqtt.MqttError as exc:
                if in_session:
                    self._throttle.warning(Keys.PUBLISH, "MQTT session lost: %s", safe_text(exc))
                else:
                    self._throttle.warning(Keys.CONNECT, "cannot connect to the MQTT broker: %s", safe_text(exc))
            if self._stop.is_set():
                break
            delay = self._backoff(self._attempt)
            self._attempt += 1
            self._throttle.warning(Keys.RETRY, "retrying the MQTT connection in %.0f s", delay)
            await self._pause(delay)

    # -- session -----------------------------------------------------------------------------

    async def _offline_on_cancel(self, session: MqttSession) -> None:
        """Best effort: a clean disconnect does not fire the last will, so `online` would stay retained."""
        if self._closing:
            return
        with contextlib.suppress(Exception):
            async with asyncio.timeout(2):
                await session.publish(self._will.topic, "offline", qos=1, retain=True)

    async def _pause(self, delay: float) -> None:
        await self._race(self._sleep(delay), self._stop.wait())

    @staticmethod
    async def _race(*coros: Awaitable[object]) -> None:
        """Wait for the first to finish, cancel the rest, re-raise a failure of the finished one."""
        tasks = [asyncio.ensure_future(c) for c in coros]
        try:
            done, _ = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
        finally:
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
        for task in done:
            task.result()

    async def _serve(self, session: MqttSession) -> None:
        self._pump_sent = None
        await self._publish_discovery(session)
        await self._send_all(session, self._handler.startup_messages())
        taken = self._take()
        if taken is not None:
            await self._process(session, taken)  # the newest snapshot goes out before `online` (P11.3)
        else:
            await self._publish_cached(session)
        for topic in (*sorted(self._commands), *sorted(self._control_topics), topics.HA_STATUS_TOPIC):
            await session.subscribe(topic, 1)
        await self._pub(session, self._will.topic, "online", retain=True)
        log.info(
            "connected to the MQTT broker at %s:%d as %s; discovery and availability published for device '%s'",
            self._broker.host,
            self._broker.port,
            safe_text(self._broker.username or "anonymous"),
            self._node,
        )
        self._attempt = 0  # only now is the broker known to accept our publishes
        self._throttle.clear(Keys.CONNECT)
        self._throttle.clear(Keys.RETRY)
        await self._race(self._read(session), self._publisher(session), self._stop.wait())

    async def _read(self, session: MqttSession) -> None:
        async for message in session.messages():
            await self._on_message(session, message)

    async def _publisher(self, session: MqttSession) -> None:
        while True:
            await self._event.wait()
            snapshot = self._take()
            if snapshot is None:
                continue
            try:
                await self._process(session, snapshot)
            except aiomqtt.MqttError:
                raise
            except Exception as exc:
                self._throttle.error(Keys.HANDLER, "could not publish a snapshot: %s", safe_text(exc))

    def _take(self) -> PollSnapshot | None:
        snapshot, self._slot = self._slot, None
        self._event.clear()
        return snapshot

    # -- publishing --------------------------------------------------------------------------

    async def _pub(self, session: MqttSession, topic: str, payload: str, *, retain: bool) -> None:
        if self._closing:
            return
        await session.publish(topic, payload, qos=1 if retain else 0, retain=retain)

    async def _send_all(self, session: MqttSession, messages: list[Message]) -> None:
        for message in messages:
            await self._pub(session, message.topic, message.payload, retain=message.retain)

    async def _publish_discovery(self, session: MqttSession) -> None:
        entries = build_discovery(self._profile, self._node, self._version, self._handler.interval, self._settings)
        for topic, payload in entries:
            await self._pub(session, topic, json.dumps(payload), retain=True)
        if not self._controls:  # K1.1: remove what an earlier run with a writable profile left behind
            for topic in control_discovery_topics(self._profile, self._node):
                await self._pub(session, topic, "", retain=True)
        for topic in retired_discovery_topics(self._node):  # entities earlier versions published (P9.5)
            await self._pub(session, topic, "", retain=True)
        for topic in superseded_discovery_topics(self._profile, self._node):  # P8.7: sensors a control replaced
            await self._pub(session, topic, "", retain=True)

    async def _publish_cached(self, session: MqttSession) -> None:
        async with self._publish_lock:
            if self._cache_avail is None:
                # No pass yet: overwrite whatever `online` a previous run left retained (the link starts offline)
                self._cache_avail = availability_message(self._node, self._link.online)
            await self._send_all(session, [self._cache_avail])
            self._pump_sent = self._cache_avail.payload
            await self._send_all(session, self._cache_state)

    async def _process(self, session: MqttSession, snapshot: PollSnapshot) -> None:
        async with self._publish_lock:
            self._cache_state = build_state_messages(self._profile, self._node, snapshot, self._diag)
            self._cache_state += control_state_messages(self._profile, self._node, snapshot.values, self._controls)
            self._cache_avail = availability_message(self._node, self._link.online)
            if self._cache_avail.payload != self._pump_sent:
                await self._send_all(session, [self._cache_avail])
                log.info(
                    "heat pump is %s (%d blocks read, %d failed)",
                    self._cache_avail.payload,
                    snapshot.blocks_ok,
                    snapshot.blocks_failed,
                )
                self._pump_sent = self._cache_avail.payload
            await self._send_all(session, self._cache_state)
            if not self._published_state:
                self._published_state = True
                log.info("published the first heat pump state to Home Assistant (%d messages)", len(self._cache_state))

    # -- incoming ----------------------------------------------------------------------------

    async def _on_message(self, session: MqttSession, message: IncomingMessage) -> None:
        try:
            if message.topic == topics.HA_STATUS_TOPIC:
                if message.payload == b"online" and not message.retain:
                    await self._sleep(self._rng() * BIRTH_DELAY_MAX_S)
                    await self._publish_discovery(session)
                    await self._send_all(session, self._handler.startup_messages())
                    await self._publish_cached(session)
            elif message.topic in self._control_topics and self._control_handler is not None:
                replies = self._control_handler.handle(message.topic, message.payload, message.retain)
                async with self._publish_lock:
                    await self._send_all(session, replies)
            elif message.topic in self._commands:
                replies = await self._handler.handle(message.topic, message.payload, message.retain)
                await self._send_all(session, replies)
                if self._handler.last_change == INTERVAL:
                    await self._publish_discovery(session)  # new expire_after (P2.5)
        except aiomqtt.MqttError:
            raise
        except Exception as exc:
            self._throttle.error(Keys.HANDLER, "message handler failed: %s", safe_text(exc))
