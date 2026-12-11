"""MQTT bridge against a fake session (spec P1.1-P1.5, P2.3, P2.4, P3.2, P3.3, P11.1-P11.3). No network."""

from __future__ import annotations

import asyncio
import json
import logging
from collections.abc import Callable
from dataclasses import replace
from datetime import UTC, datetime

import aiomqtt
import pytest

from app.ha import bridge, topics
from app.ha.bridge import (
    BrokerConfig,
    BrokerConfigError,
    HaBridge,
    Will,
    aiomqtt_connector,
    backoff_delay,
    validate_broker,
)
from app.ha.controls import ControlHandler
from app.ha.discovery import (
    build_discovery,
    control_discovery_topics,
    retired_discovery_topics,
    superseded_discovery_topics,
)
from app.ha.ports import PollSnapshot
from app.ha.settings import SettingsHandler
from app.log_throttle import LogThrottle
from app.modbus.boards.mwh366 import PROFILE
from app.modbus.model import Verification
from tests.unit.fakes import FakeCommands, FakeGateway, FakeMqtt, FakeSettings

NODE = "pool_heat_pump"
VERSION = "1.2.3"
BROKER = BrokerConfig("broker.local", 1883, "user", "s3cret-pw")
AVAIL = topics.app_availability(NODE)
PUMP_AVAIL = topics.pump_availability(NODE)
INLET = topics.state_topic(NODE, "sensor", "inlet_temp")
SETTING_KEYS = ("gateway_host", "gateway_port", "poll_interval", "modbus_timeout", "modbus_retries")
COMMANDS = [topics.setting_command(NODE, k) for k in SETTING_KEYS]
SETTING_STATES = [topics.setting_state(NODE, k) for k in SETTING_KEYS]


def snap(inlet: float = 20.0, ok: int = 1, **extra: float | int) -> PollSnapshot:
    return PollSnapshot(
        taken_at=datetime(2025, 1, 1, tzinfo=UTC),
        duration_s=0.5,
        blocks_ok=ok,
        blocks_failed=0 if ok else 1,
        values={"inlet_temp": inlet, **extra},
        active_faults=(),
        faults_read=False,
    )


class Env:
    def __init__(
        self,
        handler_cls: type[SettingsHandler] = SettingsHandler,
        mqtt: FakeMqtt | None = None,
        profile=PROFILE,
        with_controls: bool = False,
    ) -> None:
        self.commands = FakeCommands()
        self.mqtt = mqtt or FakeMqtt()
        self.settings = FakeSettings(gateway_host="gw.local")
        self.sleeps: list[float] = []
        self.throttle = LogThrottle(logging.getLogger("test.bridge"))
        self.handler = handler_cls(self.settings, FakeGateway(), NODE, throttle=self.throttle, sleep=self.sleep)
        self.controls = ControlHandler(profile, NODE, self.commands, throttle=self.throttle) if with_controls else None
        self.bridge = HaBridge(
            profile,
            NODE,
            VERSION,
            BROKER,
            self.mqtt,
            self.handler,
            self.settings,
            control_handler=self.controls,
            throttle=self.throttle,
            sleep=self.sleep,
            rng=lambda: 0.5,
        )
        self.task: asyncio.Task[None] | None = None

    async def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        await asyncio.sleep(0)

    def start(self) -> None:
        self.task = asyncio.get_running_loop().create_task(self.bridge.run())

    async def stop(self) -> None:
        if self.task is not None:
            self.task.cancel()
            await asyncio.gather(self.task, return_exceptions=True)

    async def until(self, predicate: Callable[[], bool]) -> None:
        for _ in range(500):
            if predicate():
                return
            await asyncio.sleep(0)
        raise AssertionError("condition not reached")

    async def online(self, count: int = 1) -> None:
        await self.until(lambda: len(self.mqtt.published(AVAIL)) >= count)


@pytest.fixture
async def env():
    e = Env()
    yield e
    await e.stop()


def discovery_topics() -> list[str]:
    # Discovery, then the empty payloads that remove sensors a control replaced (P8.7)
    published = [t for t, _ in build_discovery(PROFILE, NODE, VERSION, 5, FakeSettings())]
    return published + retired_discovery_topics(NODE) + superseded_discovery_topics(PROFILE, NODE)


async def test_startup_order_and_online_last(env: Env) -> None:
    env.start()
    await env.online()
    events = env.mqtt.events
    kinds = [(e[0], e[1]) for e in events]
    disc = discovery_topics()
    n = len(disc)
    assert [e[1] for e in events[:n]] == disc
    assert all(e[0] == "publish" and e[3] == 1 and e[4] is True for e in events[:n])
    assert [e[1] for e in events[n : n + 5]] == SETTING_STATES
    assert all(e[4] is True and e[3] == 1 for e in events[n : n + 3])
    subs = [e for e in events if e[0] == "subscribe"]
    assert {e[1] for e in subs} == {*COMMANDS, topics.HA_STATUS_TOPIC}
    assert events[-1] == ("publish", AVAIL, "online", 1, True)
    assert kinds.index(("publish", AVAIL)) == len(events) - 1
    assert max(i for i, e in enumerate(events) if e[0] == "subscribe") < len(events) - 1


async def test_discovery_payloads_are_valid_json(env: Env) -> None:
    env.start()
    await env.online()
    published = {t for t, _ in build_discovery(PROFILE, NODE, VERSION, 5, FakeSettings())}
    payloads = [p for t, p, _, _ in env.mqtt.publishes if t in published]
    assert payloads and all(isinstance(json.loads(p), dict) for p in payloads)


async def test_last_will_fields(env: Env) -> None:
    env.start()
    await env.online()
    assert env.mqtt.wills == [Will(AVAIL, "offline", 1, True)]
    assert env.mqtt.brokers == [BROKER]


async def test_birth_online_republishes_once_with_random_delay(env: Env) -> None:
    env.start()
    await env.online()
    env.bridge.offer(snap(21.5))
    await env.until(lambda: env.mqtt.published(INLET))
    before = len(env.mqtt.events)
    env.mqtt.inject(topics.HA_STATUS_TOPIC, b"online")
    await env.until(lambda: len(env.mqtt.events) > before and env.mqtt.published(PUMP_AVAIL) != [])
    await env.until(lambda: len(env.mqtt.published(INLET)) == 2)
    assert env.sleeps == [2.5]
    again = env.mqtt.events[before:]
    assert {e[1] for e in again if e[0] == "publish"} >= {*discovery_topics(), *SETTING_STATES, INLET, PUMP_AVAIL}
    assert [e[1] for e in again].count(discovery_topics()[0]) == 1


async def test_birth_offline_does_not_republish(env: Env) -> None:
    env.start()
    await env.online()
    before = len(env.mqtt.events)
    env.mqtt.inject(topics.HA_STATUS_TOPIC, b"offline")
    env.mqtt.inject(topics.HA_STATUS_TOPIC, b"")
    env.mqtt.inject(COMMANDS[2], b"5")  # marker: handled after the two above
    await env.until(lambda: len(env.mqtt.events) > before)
    assert env.sleeps == []
    assert [e[1] for e in env.mqtt.events[before:]] == [SETTING_STATES[2]]


async def test_setting_command_echoes_retained_state(env: Env) -> None:
    env.start()
    await env.online()
    env.mqtt.inject(COMMANDS[1], b"5000")
    await env.until(lambda: len(env.mqtt.published(SETTING_STATES[1])) == 2)
    assert env.mqtt.published(SETTING_STATES[1])[-1] == ("5000", 1, True)
    assert env.settings.updates == [{"gateway_port": 5000}]


async def test_interval_change_republishes_discovery_with_new_expiry(env: Env) -> None:
    env.start()
    await env.online()
    env.mqtt.inject(COMMANDS[2], b"10")
    sensor = topics.discovery_topic("sensor", NODE, "inlet_temp")
    await env.until(lambda: len(env.mqtt.published(sensor)) == 2)
    assert json.loads(env.mqtt.published(sensor)[-1][0])["expire_after"] == 100


async def test_handler_exception_is_contained(env: Env) -> None:
    class Boom(SettingsHandler):
        async def handle(self, topic, payload, retained):
            if payload == b"boom":
                raise RuntimeError("boom")
            return await super().handle(topic, payload, retained)

    e = Env(Boom)
    try:
        e.start()
        await e.online()
        e.mqtt.inject(COMMANDS[2], b"boom")
        e.mqtt.inject(COMMANDS[2], b"9")
        await e.until(lambda: len(e.mqtt.published(SETTING_STATES[2])) == 2)
        assert e.mqtt.connects == 1
    finally:
        await e.stop()


async def test_snapshot_publishing_qos_and_retention(env: Env) -> None:
    env.start()
    await env.online()
    env.bridge.offer(snap(22.0, ok=1))
    await env.until(lambda: env.mqtt.published(INLET))
    assert env.mqtt.published(INLET) == [("22.0", 0, False)]  # sensor state: not retained (P3.1)
    # availability: retained (P3.3)
    assert env.mqtt.published(PUMP_AVAIL) == [("offline", 1, True), ("online", 1, True)]
    diag = [p for p in env.mqtt.publishes if p[0].startswith(f"fairland/{NODE}/diagnostic/")]
    assert diag and all(p[3] is False for p in diag)
    env.bridge.offer(snap(23.0))
    await env.until(lambda: len(env.mqtt.published(INLET)) == 2)
    assert len(env.mqtt.published(PUMP_AVAIL)) == 2  # offline at startup, online once; then only on change


async def test_pump_availability_goes_offline_after_three_failed_passes(env: Env) -> None:
    env.start()
    await env.online()
    failed = topics.diagnostic_state(NODE, "failed_passes")
    env.bridge.offer(snap())
    await env.until(lambda: ("online", 1, True) in env.mqtt.published(PUMP_AVAIL))
    for n in range(1, 4):
        env.bridge.offer(snap(ok=0))
        await env.until(lambda n=n: len(env.mqtt.published(failed)) == n + 1)
    assert env.mqtt.published(PUMP_AVAIL) == [("offline", 1, True), ("online", 1, True), ("offline", 1, True)]


async def test_unnamed_enum_value_is_counted_as_decode_error(env: Env) -> None:
    env.start()
    await env.online()
    env.bridge.offer(snap(operating_mode=99))
    topic = topics.diagnostic_state(NODE, "decode_errors")
    await env.until(lambda: env.mqtt.published(topic))
    assert env.mqtt.published(topic) == [("1", 0, False)]


async def test_reconnects_after_publish_error_and_republishes_everything() -> None:
    e = Env()
    try:
        e.start()
        await e.online()
        e.mqtt.fail_next_publish()
        e.bridge.offer(snap())
        await e.online(2)
        assert e.mqtt.connects == 2
        assert e.sleeps == [1.0]
        # the second session repeats the whole sequence and ends with `online`
        second = e.mqtt.events[e.mqtt.events.index(("publish", AVAIL, "online", 1, True)) + 1 :]
        assert [x[1] for x in second if x[0] == "publish"][: len(discovery_topics())] == discovery_topics()
        assert second[-1] == ("publish", AVAIL, "online", 1, True)
        assert e.mqtt.disconnects == 1
    finally:
        await e.stop()


async def test_publish_error_during_startup_never_marks_online() -> None:
    e = Env()
    e.mqtt.fail_next_publish()
    try:
        e.start()
        await e.online()
        assert e.mqtt.connects == 2
        # the failed first session published no `online`
        assert len(e.mqtt.published(AVAIL)) == 1
    finally:
        await e.stop()


async def test_backoff_grows_and_resets_after_successful_connect() -> None:
    e = Env()
    e.mqtt.connect_failures = 3
    try:
        e.start()
        await e.online()
        assert e.sleeps == [1.0, 2.0, 4.0]
        e.mqtt.fail_next_publish()
        e.bridge.offer(snap())
        await e.online(2)
        assert e.sleeps == [1.0, 2.0, 4.0, 1.0]
    finally:
        await e.stop()


def test_backoff_delay_doubles_and_caps_at_sixty() -> None:
    assert [backoff_delay(n) for n in range(8)] == [1, 2, 4, 8, 16, 32, 60, 60]
    assert backoff_delay(10_000) == 60


async def test_only_newest_snapshot_is_published_after_outage() -> None:
    e = Env()
    e.mqtt.connect_failures = 2
    for value in (10.0, 11.0, 12.5):
        e.bridge.offer(snap(value))
    try:
        e.start()
        await e.online()
        assert e.mqtt.published(INLET) == [("12.5", 0, False)]
        # discovery, settings state and the snapshot all precede `online`
        events = e.mqtt.events
        assert events[-1][1] == AVAIL
        assert INLET in [x[1] for x in events[:-1]]
        assert e.mqtt.connects == 3
    finally:
        await e.stop()


async def test_offer_keeps_a_single_slot() -> None:
    e = Env()
    for value in range(1000):
        e.bridge.offer(snap(float(value)))
    assert e.bridge._slot is not None and e.bridge._slot.values["inlet_temp"] == 999.0


async def test_cached_state_is_published_before_online_on_reconnect() -> None:
    e = Env()
    try:
        e.start()
        await e.online()
        e.bridge.offer(snap(30.0))
        await e.until(lambda: e.mqtt.published(INLET))
        e.mqtt.fail_next_publish()
        e.bridge.offer(snap(31.0))  # processed, publish fails -> reconnect
        await e.online(2)
        assert e.mqtt.published(INLET)[-1][0] == "31.0"
        assert e.mqtt.events[-1][1] == AVAIL
    finally:
        await e.stop()


async def test_shutdown_publishes_offline_and_clears_no_discovery(env: Env) -> None:
    env.start()
    await env.online()
    before = len(env.mqtt.events)
    await env.bridge.shutdown()
    await asyncio.wait_for(env.task, 1)
    assert env.mqtt.events[before:] == [("publish", AVAIL, "offline", 1, True)]
    cleared = {p[0] for p in env.mqtt.publishes if p[1] in ("", b"")}
    # only the replaced and retired entities, at startup
    assert cleared == set(superseded_discovery_topics(PROFILE, NODE)) | set(retired_discovery_topics(NODE))
    assert env.mqtt.disconnects == 1
    assert env.mqtt.connects == 1


async def test_shutdown_stops_publishing_snapshots(env: Env) -> None:
    env.start()
    await env.online()
    await env.bridge.shutdown()
    env.bridge.offer(snap())
    await asyncio.wait_for(env.task, 1)
    assert env.mqtt.published(INLET) == []
    assert env.mqtt.events[-1] == ("publish", AVAIL, "offline", 1, True)


async def test_shutdown_when_not_connected_is_safe() -> None:
    e = Env()
    await e.bridge.shutdown()
    await asyncio.wait_for(e.bridge.run(), 1)
    assert e.mqtt.connects == 0


async def test_shutdown_during_backoff_ends_run() -> None:
    e = Env()
    e.mqtt.connect_failures = 1_000_000
    try:
        e.start()
        await e.until(lambda: e.mqtt.connects >= 2)
        await e.bridge.shutdown()
        await asyncio.wait_for(e.task, 1)
        assert e.mqtt.publishes == []
    finally:
        await e.stop()


async def test_shutdown_publish_error_is_swallowed(env: Env) -> None:
    env.start()
    await env.online()
    env.mqtt.fail_next_publish()
    await env.bridge.shutdown()
    await asyncio.wait_for(env.task, 1)


# --- broker configuration (P1.5) -------------------------------------------------------------


def test_valid_broker_config() -> None:
    cfg = validate_broker("broker.local", 1883, "u", "p")
    assert cfg == BrokerConfig("broker.local", 1883, "u", "p")
    assert validate_broker("10.0.0.2", "8883", None, None) == BrokerConfig("10.0.0.2", 8883, None, None)
    assert validate_broker("h", 1, "", "") == BrokerConfig("h", 1, None, None)


@pytest.mark.parametrize(
    ("args", "setting"),
    [
        ((None, 1883, None, None), "mqtt_host"),
        (("", 1883, None, None), "mqtt_host"),
        (("http://x", 1883, None, None), "mqtt_host"),
        (("h", None, None, None), "mqtt_port"),
        (("h", 0, None, None), "mqtt_port"),
        (("h", 65536, None, None), "mqtt_port"),
        (("h", "abc", None, None), "mqtt_port"),
        (("h", True, None, None), "mqtt_port"),
        (("h", 1883, None, "pw-only"), "mqtt_username"),
        (("h", 1883, 5, None), "mqtt_username"),
        (("h", 1883, "u", 7), "mqtt_password"),
    ],
)
def test_invalid_broker_config_names_the_setting(args: tuple, setting: str) -> None:
    with pytest.raises(BrokerConfigError) as exc:
        validate_broker(*args)
    assert exc.value.setting == setting
    assert setting in str(exc.value)
    assert "pw-only" not in str(exc.value)


def test_password_never_in_repr_or_error_text() -> None:
    cfg = BrokerConfig("h", 1, "u", "s3cret-pw")
    assert "s3cret-pw" not in repr(cfg) and "s3cret-pw" not in str(cfg)
    with pytest.raises(BrokerConfigError) as exc:
        validate_broker("h", 0, "u", "s3cret-pw")
    assert "s3cret-pw" not in str(exc.value) and "s3cret-pw" not in repr(exc.value)


async def test_connection_failures_never_log_the_password(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG)
    e = Env()
    e.mqtt.connect_failures = 2
    try:
        e.start()
        await e.online()
    finally:
        await e.stop()
    assert "s3cret-pw" not in caplog.text
    assert caplog.text  # the failures were logged


def test_bridge_imports_nothing_from_modbus() -> None:
    import ast
    import inspect

    tree = ast.parse(inspect.getsource(bridge))
    runtime = [n for n in tree.body if isinstance(n, ast.Import | ast.ImportFrom)]  # TYPE_CHECKING block excluded
    names = [n.module if isinstance(n, ast.ImportFrom) else a.name for n in runtime for a in n.names]
    assert not [n for n in names if n and n.startswith("app.modbus")]


# --- the real connector, with the aiomqtt client replaced (no network) -----------------------


async def test_aiomqtt_connector_wraps_client(monkeypatch: pytest.MonkeyPatch) -> None:
    created: list[FakeClient] = []

    class FakeTopic:
        value = "a/b"

    class FakeMessage:
        topic = FakeTopic()
        payload = b"x"
        retain = True

    class FakeClient:
        def __init__(self, **kwargs) -> None:
            self.kwargs = kwargs
            self.calls: list[tuple] = []
            self.entered = self.exited = False
            self.messages = self._messages()
            created.append(self)

        async def _messages(self):
            yield FakeMessage()

        async def __aenter__(self):
            self.entered = True
            return self

        async def __aexit__(self, *exc) -> None:
            self.exited = True

        async def publish(self, topic, payload, qos=0, retain=False) -> None:
            self.calls.append(("publish", topic, payload, qos, retain))

        async def subscribe(self, topic, qos=0) -> None:
            self.calls.append(("subscribe", topic, qos))

    monkeypatch.setattr(aiomqtt, "Client", FakeClient)
    async with aiomqtt_connector(BROKER, Will(AVAIL, "offline", 1, True)) as session:
        await session.publish("t", "p", qos=1, retain=True)
        await session.subscribe("s", 1)
        received = [m async for m in session.messages()]
    client = created[0]
    assert client.entered and client.exited
    assert client.calls == [("publish", "t", "p", 1, True), ("subscribe", "s", 1)]
    assert (client.kwargs["hostname"], client.kwargs["port"]) == ("broker.local", 1883)
    assert (client.kwargs["username"], client.kwargs["password"]) == ("user", "s3cret-pw")
    assert client.kwargs["keepalive"] == 60
    will = client.kwargs["will"]
    assert (will.topic, will.payload, will.qos, will.retain) == (AVAIL, "offline", 1, True)
    assert [(m.topic, m.payload, m.retain) for m in received] == [("a/b", b"x", True)]


# --- hardening ---------------------------------------------------------------------------------
async def test_cancel_while_connected_publishes_offline_retained(env: Env) -> None:
    env.start()
    await env.online()
    await env.stop()
    assert env.mqtt.published(AVAIL)[-1] == ("offline", 1, True)


async def test_cancel_offline_publish_failure_is_swallowed(env: Env) -> None:
    env.start()
    await env.online()
    env.mqtt.fail_next_publish()
    env.task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await env.task
    assert env.mqtt.published(AVAIL)[-1] == ("online", 1, True)


async def test_backoff_not_reset_when_broker_accepts_connections_but_rejects_publishes() -> None:
    e = Env()
    e.mqtt.fail_next_publish(3)  # the first three sessions die on their first publish
    try:
        e.start()
        await e.online()
        assert e.sleeps == [1.0, 2.0, 4.0]
    finally:
        await e.stop()


# ---- progress is visible in the log ---------------------------------------------------------------


async def test_connecting_and_the_first_state_are_logged_once_without_the_password(env: Env, caplog) -> None:
    with caplog.at_level(logging.INFO, logger="app.ha.bridge"):
        env.start()
        await env.online()
        env.bridge.offer(snap())
        await env.until(lambda: env.mqtt.published(INLET))
        env.bridge.offer(snap(21.0))
        await env.until(lambda: len(env.mqtt.published(INLET)) >= 2)
    text = caplog.text
    assert text.count("connected to the MQTT broker at broker.local:1883 as user") == 1
    assert text.count("published the first heat pump state") == 1
    assert text.count("heat pump is online") == 1
    assert "s3cret-pw" not in text


# ---- review fixes: retained availability and poll accounting ---------------------------------------


async def test_startup_overwrites_a_retained_pump_online_before_announcing_the_app(env: Env) -> None:
    env.start()
    await env.online()
    sent = [(t, p) for t, p, _q, _r in env.mqtt.publishes if t in (PUMP_AVAIL, AVAIL)]
    assert sent == [(PUMP_AVAIL, "offline"), (AVAIL, "online")]


async def test_failed_passes_during_a_broker_outage_are_all_counted() -> None:
    e = Env()
    failed = topics.diagnostic_state(NODE, "failed_passes")
    e.start()
    await e.online()
    e.bridge.offer(snap())
    await e.until(lambda: ("online", 1, True) in e.mqtt.published(PUMP_AVAIL))
    e.mqtt.fail_next_publish()  # the broker goes away
    e.bridge.offer(snap(ok=0))
    await e.until(lambda: e.mqtt.connects >= 2)
    for _ in range(2):  # more failed passes arrive while the newest replaces the one before
        e.bridge.offer(snap(ok=0))
    await e.until(lambda: e.mqtt.published(PUMP_AVAIL)[-1][0] == "offline")
    assert e.mqtt.published(failed)[-1][0] == "3"
    await e.stop()


CONTROL_KEYS = (
    "power",
    "operating_mode",
    "power_mode",
    "target_temp_auto",
    "target_temp_heating",
    "target_temp_cooling",
)
CLIMATE_TOPICS = [topics.control_command(NODE, f"climate/{f}") for f in ("mode", "temperature", "preset")]
CONTROL_TOPICS = [topics.control_command(NODE, k) for k in CONTROL_KEYS] + CLIMATE_TOPICS
STATE = {"power": True, "operating_mode": 1, "power_mode": 0, "target_temp_heating": 28.0}


async def test_controls_are_subscribed_and_a_command_reaches_the_port() -> None:
    env = Env(with_controls=True)
    env.start()
    await env.online()
    assert {e[1] for e in env.mqtt.events if e[0] == "subscribe"} == {
        *COMMANDS,
        *CONTROL_TOPICS,
        topics.HA_STATUS_TOPIC,
    }
    env.bridge.offer(snap(**STATE))
    await env.until(lambda: env.mqtt.published(topics.control_state(NODE, "power")))
    assert env.mqtt.published(topics.control_state(NODE, "power")) == [("ON", 0, False)]
    env.mqtt.inject(topics.control_command(NODE, "power_mode"), "Turbo")
    await env.until(lambda: env.commands.calls)
    assert env.commands.calls == [("power_mode", 3)]
    assert env.mqtt.published(topics.control_state(NODE, "power_mode")) == [
        ("Smart", 0, False)
    ]  # no state for the command
    await env.stop()


async def test_a_rejected_command_republishes_the_current_state_and_a_retained_one_is_ignored() -> None:
    env = Env(with_controls=True)
    env.start()
    await env.online()
    env.bridge.offer(snap(**STATE))
    await env.until(lambda: env.mqtt.published(topics.control_state(NODE, "power")))
    env.mqtt.inject(topics.control_command(NODE, "power"), "off")
    env.mqtt.inject(topics.control_command(NODE, "power"), "OFF", retain=True)
    await env.until(lambda: len(env.mqtt.published(topics.control_state(NODE, "power"))) >= 3)
    assert env.commands.calls == []
    assert all(p == "ON" for p, _, _ in env.mqtt.published(topics.control_state(NODE, "power")))
    await env.stop()


async def test_without_a_control_handler_no_control_topic_is_subscribed_and_commands_are_ignored() -> None:
    env = Env()
    env.start()
    await env.online()
    assert {e[1] for e in env.mqtt.events if e[0] == "subscribe"} == {*COMMANDS, topics.HA_STATUS_TOPIC}
    env.mqtt.inject(topics.control_command(NODE, "power"), "OFF")
    await asyncio.sleep(0)
    assert env.commands.calls == []
    await env.stop()


async def test_unverified_profile_clears_control_discovery_and_subscribes_nothing() -> None:
    unverified = replace(PROFILE, verification=Verification.UNVERIFIED)
    env = Env(profile=unverified, with_controls=True)
    env.start()
    await env.online()
    cleared = control_discovery_topics(unverified, NODE)
    assert len(cleared) == 7
    for topic in cleared:
        assert env.mqtt.published(topic) == [("", 1, True)]
    assert {e[1] for e in env.mqtt.events if e[0] == "subscribe"} == {*COMMANDS, topics.HA_STATUS_TOPIC}
    await env.stop()


async def test_a_writable_profile_discovers_controls_and_clears_only_replaced_sensors(env: Env) -> None:
    """K1.2, P8.7"""
    env.start()
    await env.online()
    published = [t for t, p, _, _ in env.mqtt.publishes if p == ""]
    assert sorted(published) == sorted(superseded_discovery_topics(PROFILE, NODE) + retired_discovery_topics(NODE))
    assert len(published) == 7
    assert env.mqtt.published(f"homeassistant/switch/{NODE}_control_power/config")


async def test_birth_message_republishes_control_discovery_and_state() -> None:
    env = Env(with_controls=True)
    env.start()
    await env.online()
    env.bridge.offer(snap(**STATE))
    await env.until(lambda: env.mqtt.published(topics.control_state(NODE, "power")))
    topic = f"homeassistant/switch/{NODE}_control_power/config"
    before = len(env.mqtt.published(topic))
    env.mqtt.inject(topics.HA_STATUS_TOPIC, "online")
    await env.until(lambda: len(env.mqtt.published(topic)) > before)
    await env.until(lambda: len(env.mqtt.published(topics.control_state(NODE, "power"))) >= 2)
    await env.stop()


async def test_climate_is_discovered_published_and_commanded() -> None:
    env = Env(with_controls=True)
    env.start()
    await env.online()
    env.bridge.offer(snap(**STATE))
    mode = topics.control_state(NODE, "climate/mode")
    await env.until(lambda: env.mqtt.published(mode))
    assert env.mqtt.published(mode) == [("heat", 0, False)]
    assert env.mqtt.published(topics.control_state(NODE, "climate/preset")) == [("Smart", 0, False)]
    assert env.mqtt.published(f"homeassistant/climate/{NODE}_climate/config")
    env.mqtt.inject(topics.control_command(NODE, "climate/mode"), "cool")
    env.mqtt.inject(topics.control_command(NODE, "climate/temperature"), "30")
    await env.until(lambda: len(env.commands.calls) >= 2)
    assert env.commands.calls == [("operating_mode", 2), ("target_temp_heating", 30.0)]
    await env.stop()


# ---- responsive-controls: read-back published straight away (K8) ---------------------------------


def _diag_payloads(env: Env) -> dict[str, list[str]]:
    names = ("failed_passes", "read_failures", "decode_errors", "poll_duration", "last_poll", "gateway_link")
    return {n: [p for p, _, _ in env.mqtt.published(topics.diagnostic_state(NODE, n))] for n in names}


async def test_a_read_back_publishes_the_control_state_without_a_poll() -> None:
    """K8.1, K8.3"""
    env = Env(with_controls=True)
    env.start()
    await env.online()
    env.bridge.offer(snap(**STATE))
    pm = topics.control_state(NODE, "power_mode")
    await env.until(lambda: env.mqtt.published(pm))
    diag_before = _diag_payloads(env)
    avail_before = len(env.mqtt.published(PUMP_AVAIL))
    env.bridge.offer_values({"power_mode": 1})
    await env.until(lambda: len(env.mqtt.published(pm)) == 2)
    assert env.mqtt.published(pm)[-1] == ("Silence", 0, False)
    assert env.mqtt.published(topics.control_state(NODE, "climate/preset"))[-1] == ("Silence", 0, False)
    diag_after = _diag_payloads(env)
    assert {n: v[-1] for n, v in diag_after.items() if v} == {n: v[-1] for n, v in diag_before.items() if v}
    assert len(env.mqtt.published(PUMP_AVAIL)) == avail_before
    await env.stop()


async def test_a_read_back_before_any_pass_is_ignored() -> None:
    """K8.4"""
    env = Env(with_controls=True)
    env.start()
    await env.online()
    env.bridge.offer_values({"power_mode": 1})
    await asyncio.sleep(0.01)
    assert env.mqtt.published(topics.control_state(NODE, "power_mode")) == []
    await env.stop()


async def test_the_next_setpoint_is_routed_by_the_read_back_mode() -> None:
    """K8.1: a temperature right after a mode change goes to the new mode's setpoint."""
    env = Env(with_controls=True)
    env.start()
    await env.online()
    env.bridge.offer(snap(**STATE))  # heating
    await env.until(lambda: env.mqtt.published(topics.control_state(NODE, "climate/mode")))
    env.bridge.offer_values({"operating_mode": 2})  # cooling confirmed
    await env.until(lambda: env.mqtt.published(topics.control_state(NODE, "climate/mode"))[-1][0] == "cool")
    env.mqtt.inject(topics.control_command(NODE, "climate/temperature"), "25")
    await env.until(lambda: env.commands.calls)
    assert env.commands.calls == [("target_temp_cooling", 25.0)]
    await env.stop()


async def test_a_later_pass_replaces_the_merged_values() -> None:
    env = Env(with_controls=True)
    env.start()
    await env.online()
    env.bridge.offer(snap(**STATE))
    pm = topics.control_state(NODE, "power_mode")
    await env.until(lambda: env.mqtt.published(pm))
    env.bridge.offer_values({"power_mode": 1})
    await env.until(lambda: len(env.mqtt.published(pm)) == 2)
    env.bridge.offer(snap(**{**STATE, "power_mode": 0}))
    await env.until(lambda: len(env.mqtt.published(pm)) == 3)
    assert env.mqtt.published(pm)[-1] == ("Smart", 0, False)
    await env.stop()


async def test_a_read_back_does_not_change_whether_commands_are_accepted() -> None:
    """K8.3: offer_values keeps the handler's online flag as the last pass left it."""
    env = Env(with_controls=True)
    env.start()
    await env.online()
    for _ in range(3):
        env.bridge.offer(snap(ok=0, **STATE))  # three failed passes: pump offline
    await env.until(lambda: env.mqtt.published(PUMP_AVAIL) and env.mqtt.published(PUMP_AVAIL)[-1][0] == "offline")
    env.bridge.offer_values({"power_mode": 1})
    env.mqtt.inject(topics.control_command(NODE, "power_mode"), "Smart")
    await env.until(lambda: len(env.mqtt.published(topics.control_state(NODE, "power_mode"))) >= 1)
    await asyncio.sleep(0.01)
    assert env.commands.calls == []  # still offline: rejected (K3.4)
    await env.stop()


async def test_an_unverified_profile_clears_no_sensor() -> None:
    """P8.7: without controls the sensors stay."""
    unverified = replace(PROFILE, verification=Verification.UNVERIFIED)
    env = Env(profile=unverified, with_controls=True)
    env.start()
    await env.online()
    cleared = {t for t, p, _, _ in env.mqtt.publishes if p == ""}
    assert cleared == set(control_discovery_topics(unverified, NODE)) | set(retired_discovery_topics(NODE))
    assert env.mqtt.published(f"homeassistant/sensor/{NODE}_power_mode/config")[0][0] != ""
    await env.stop()


async def test_diagnostic_pump_readings_are_still_published(env: Env) -> None:
    """P8.6: moving a reading to diagnostics changes its category, not whether it is published."""
    env.start()
    await env.online()
    env.bridge.offer(snap(exhaust_temp=55.0, pfc_voltage=315))
    exhaust = topics.state_topic(NODE, "sensor", "exhaust_temp")
    await env.until(lambda: env.mqtt.published(exhaust))
    assert env.mqtt.published(exhaust) == [("55.0", 0, False)]
    assert env.mqtt.published(topics.state_topic(NODE, "sensor", "pfc_voltage")) == [("315", 0, False)]


async def test_a_paused_replay_does_not_overwrite_a_newer_snapshot(env: Env) -> None:
    """A cached replay held up mid-publish cannot send its old state after a newer snapshot."""
    sent: list[tuple[str, str]] = []
    gate = asyncio.Event()
    started = asyncio.Event()
    armed = False

    class GatedSession:
        async def publish(self, topic, payload, qos=0, retain=False) -> None:
            if topic == INLET and armed and not started.is_set():
                started.set()
                await gate.wait()
            if topic == INLET:
                sent.append((topic, payload))

    session = GatedSession()
    await env.bridge._process(session, snap(20.0))
    sent.clear()
    armed = True
    replay = asyncio.create_task(env.bridge._publish_cached(session))
    await started.wait()
    newer = asyncio.create_task(env.bridge._process(session, snap(25.0)))
    await asyncio.sleep(0)
    gate.set()
    await asyncio.gather(replay, newer)
    assert sent[-1][1] == "25.0"


async def test_timeout_and_retries_commands_are_subscribed_and_routed_to_the_handler(env: Env) -> None:
    """S5.2, S9.1"""
    env.start()
    await env.online()
    assert COMMANDS[3] in {e[1] for e in env.mqtt.events if e[0] == "subscribe"}
    assert COMMANDS[4] in {e[1] for e in env.mqtt.events if e[0] == "subscribe"}
    env.mqtt.inject(COMMANDS[3], b"1.5")
    env.mqtt.inject(COMMANDS[4], b"4")
    await env.until(
        lambda: len(env.mqtt.published(SETTING_STATES[3])) == 2 and len(env.mqtt.published(SETTING_STATES[4])) == 2
    )
    assert env.mqtt.published(SETTING_STATES[3])[-1] == ("1.5", 1, True)
    assert env.mqtt.published(SETTING_STATES[4])[-1] == ("4", 1, True)
    assert env.settings.updates == [{"modbus_timeout": 1.5}, {"modbus_retries": 4}]
