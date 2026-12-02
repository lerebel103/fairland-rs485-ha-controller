"""Enforcement of the log-throttling spec in `app/ha/` (L3.2, L4.2, L4.3, L5.1, L6.2). No network."""

from __future__ import annotations

import ast
import asyncio
import logging
from pathlib import Path

import pytest

from app.ha import bridge, topics
from app.ha.bridge import BrokerConfig, BrokerConfigError, HaBridge, validate_broker
from app.ha.keys import Keys
from app.ha.settings import SettingsHandler
from app.log_throttle import LogThrottle
from app.modbus.boards.mwh366 import PROFILE
from tests.unit.fakes import FakeClock, FakeGateway, FakeMqtt, FakeSettings

NODE = "pool_heat_pump"
PASSWORD = "s3cr3t-pw"
BROKER = BrokerConfig("broker.local", 1883, "user", PASSWORD)
APP_DIR = Path(__file__).resolve().parents[2] / "app" / "ha"
BANNED = {"warning", "error", "exception", "critical", "warn", "fatal"}


def test_keys_are_plain_string_constants() -> None:
    attrs = {k: v for k, v in vars(Keys).items() if not k.startswith("_")}
    assert attrs
    assert all(type(v) is str for v in attrs.values())
    assert len(set(attrs.values())) == len(attrs)


def test_bridge_and_settings_share_the_one_keys_class() -> None:
    assert bridge.Keys is Keys


def test_no_direct_logger_warning_or_error_in_app_ha() -> None:
    offenders = []
    for path in sorted(APP_DIR.glob("*.py")):
        tree = ast.parse(path.read_text())
        for node in ast.walk(tree):
            if (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Attribute)
                and node.func.attr in BANNED
                and isinstance(node.func.value, ast.Name)
                and node.func.value.id in {"log", "logger", "logging"}
            ):
                offenders.append(f"{path.name}:{node.lineno}")
    assert offenders == []


def test_throttle_keys_are_never_built_dynamically() -> None:
    offenders = []
    for path in sorted(APP_DIR.glob("*.py")):
        for node in ast.walk(ast.parse(path.read_text())):
            if (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Attribute)
                and node.func.attr in {"warning", "error", "info", "clear", "reset"}
                and isinstance(node.func.value, ast.Attribute)
                and node.func.value.attr == "_throttle"
            ):
                key = node.args[0]
                if not (isinstance(key, ast.Attribute) and isinstance(key.value, ast.Name) and key.value.id == "Keys"):
                    offenders.append(f"{path.name}:{node.lineno}")
    assert offenders == []


class Outage:
    def __init__(self, handler_cls: type[SettingsHandler] = SettingsHandler) -> None:
        self.clock = FakeClock()
        self.mqtt = FakeMqtt()
        self.settings = FakeSettings(gateway_host="gw.local")
        self.throttle = LogThrottle(logging.getLogger("app.ha.test"), clock=self.clock.monotonic)
        self.handler = handler_cls(self.settings, FakeGateway(), NODE, throttle=self.throttle)
        self.bridge = HaBridge(
            PROFILE,
            NODE,
            "1.0",
            BROKER,
            self.mqtt,
            self.handler,
            self.settings,
            throttle=self.throttle,
            sleep=self.sleep,
            rng=lambda: 0.0,
        )

    async def sleep(self, seconds: float) -> None:
        await self.clock.sleep(seconds)
        await asyncio.sleep(0)


async def test_one_hour_broker_outage_is_bounded(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG)
    o = Outage()
    o.mqtt.connect_failures = 1_000_000
    start = o.clock.now
    task = asyncio.get_running_loop().create_task(o.bridge.run())
    while o.clock.now - start < 3600:
        await asyncio.sleep(0)
    # the broker returns
    o.mqtt.connect_failures = 0
    for _ in range(500):
        if o.mqtt.connected:
            break
        await asyncio.sleep(0)
    for _ in range(50):
        await asyncio.sleep(0)
    task.cancel()
    await asyncio.gather(task, return_exceptions=True)
    connect = [r for r in caplog.records if "cannot connect" in r.getMessage()]
    retry = [r for r in caplog.records if "retrying the MQTT connection" in r.getMessage()]
    cleared = [r for r in caplog.records if "cleared" in r.getMessage()]
    assert 1 <= len(connect) <= 61
    assert 1 <= len(retry) <= 61
    assert {r.getMessage().split(" cleared")[0] for r in cleared} == {Keys.CONNECT, Keys.RETRY}
    assert PASSWORD not in caplog.text


async def test_thousand_invalid_commands_log_at_most_two_lines(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG)
    o = Outage()
    topic = topics.setting_command(NODE, "poll_interval")
    caplog.clear()
    for i in range(1000):
        await o.handler.handle(topic, f"bad{i}".encode(), False)
        o.clock.advance(0.05)  # 50 s in total
    lines = [r for r in caplog.records if r.levelno >= logging.WARNING]
    assert 1 <= len(lines) <= 2


async def test_password_never_logged(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG)
    # connect failure
    o = Outage()
    o.mqtt.connect_failures = 3
    task = asyncio.get_running_loop().create_task(o.bridge.run())
    for _ in range(300):
        if o.mqtt.connected:
            break
        await asyncio.sleep(0)

    # handler exceptions: persistence and reconnect failures, publish failure
    def boom(**_: object) -> None:
        raise RuntimeError(f"db down {PASSWORD}")

    o.settings.update = boom  # type: ignore[method-assign]
    o.mqtt.inject(topics.setting_command(NODE, "poll_interval"), b"7")
    for _ in range(50):
        await asyncio.sleep(0)
    task.cancel()
    await asyncio.gather(task, return_exceptions=True)
    # config error
    with pytest.raises(BrokerConfigError) as info:
        validate_broker("bad host!", 1883, "user", PASSWORD)
    logging.getLogger("app.ha.test").warning("config: %s", info.value)
    assert caplog.records
    assert PASSWORD not in caplog.text
    assert all(PASSWORD not in str(r.args) for r in caplog.records)


def test_broker_config_repr_hides_password() -> None:
    assert PASSWORD not in repr(BROKER)
    assert PASSWORD not in str(BROKER)
