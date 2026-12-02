"""Validators for the connection-settings commands (S3.1-S3.3, S3.5)."""

from __future__ import annotations

import pytest
from hypothesis import given
from hypothesis import strategies as st

from app.ha.settings import validate_host, validate_interval, validate_port

HOST_OK = ["192.168.1.50", "gw.local", "my_gw-1", "fe80::1", "a", "a" * 253]
HOST_BAD = [
    "",
    " ",
    " gw",
    "gw ",
    "gw\n",
    "a b",
    "http://gw",
    "gw/path",
    "gw/",
    "gw:502/x",
    "gw@x",
    "gé",
    "a" * 254,
    b"\xff\xfe",
]
PORT_OK = [("1", 1), ("502", 502), ("4196", 4196), ("65535", 65535)]
PORT_BAD = [
    "",
    "abc",
    "4196.5",
    "0",
    "65536",
    "-1",
    "+1",
    "nan",
    "inf",
    " 502",
    "502 ",
    "502\n",
    "٣",
    "１２",
    "999999",
    b"\xff",
]
INTERVAL_OK = [("1", 1), ("2", 2), ("30", 30)]
INTERVAL_BAD = ["", "0", "31", "0.5", "nan", "inf", "-1", "abc", " 5", "5 ", "٣", b"\xc3\x28"]


@pytest.mark.parametrize("raw", HOST_OK)
def test_host_accepts(raw: str) -> None:
    assert validate_host(raw) == raw
    assert validate_host(raw.encode()) == raw


@pytest.mark.parametrize("raw", HOST_BAD)
def test_host_rejects(raw: str | bytes) -> None:
    with pytest.raises(ValueError):
        validate_host(raw)


@pytest.mark.parametrize(("raw", "want"), PORT_OK)
def test_port_accepts(raw: str, want: int) -> None:
    assert validate_port(raw) == want
    assert validate_port(raw.encode()) == want


@pytest.mark.parametrize("raw", PORT_BAD)
def test_port_rejects(raw: str | bytes) -> None:
    with pytest.raises(ValueError):
        validate_port(raw)


@pytest.mark.parametrize(("raw", "want"), INTERVAL_OK)
def test_interval_accepts(raw: str, want: int) -> None:
    assert validate_interval(raw) == want
    assert validate_interval(raw.encode()) == want


@pytest.mark.parametrize("raw", INTERVAL_BAD)
def test_interval_rejects(raw: str | bytes) -> None:
    with pytest.raises(ValueError):
        validate_interval(raw)


payloads = st.one_of(st.text(max_size=300), st.binary(max_size=300))


def _check(fn, lo: int | None, hi: int | None, raw: str | bytes) -> None:
    try:
        value = fn(raw)
    except ValueError:
        return
    if lo is None:
        assert isinstance(value, str) and 1 <= len(value) <= 253
    else:
        assert isinstance(value, int) and lo <= value <= hi


@given(payloads)
def test_host_only_value_or_value_error(raw: str | bytes) -> None:
    _check(validate_host, None, None, raw)


@given(payloads)
def test_port_only_value_or_value_error(raw: str | bytes) -> None:
    _check(validate_port, 1, 65535, raw)


@given(payloads)
def test_interval_only_value_or_value_error(raw: str | bytes) -> None:
    _check(validate_interval, 1, 30, raw)


@given(st.integers(min_value=-10, max_value=70000))
def test_port_accepts_exactly_its_range(n: int) -> None:
    if 1 <= n <= 65535:
        assert validate_port(str(n)) == n
    else:
        with pytest.raises(ValueError):
            validate_port(str(n))


# --- SettingsHandler (S2.1-S2.4, S3.4, S4.1-S4.6, S5.1) ---

import asyncio  # noqa: E402
import logging  # noqa: E402

from app.ha import topics  # noqa: E402
from app.ha.settings import RECONNECT_DEBOUNCE_S, SettingsHandler  # noqa: E402
from app.log_throttle import LogThrottle  # noqa: E402
from tests.unit.fakes import FakeClock, FakeGateway, FakeSettings  # noqa: E402

NODE = "pool_heat_pump"


def _cmd(key: str) -> str:
    return topics.setting_command(NODE, key)


def _state(key: str) -> str:
    return topics.setting_state(NODE, key)


def _make(settings=None, clock=None):
    settings = settings or FakeSettings("gw.local", 4196, 5)
    clock = clock or FakeClock()
    gateway = FakeGateway()
    throttle = LogThrottle(logging.getLogger("test.settings"), clock=clock.monotonic)
    handler = SettingsHandler(settings, gateway, NODE, throttle=throttle, sleep=clock.sleep)
    return handler, settings, gateway, clock


async def _settle(handler):
    task = handler._reconnect_task
    if task is not None:
        await task


def test_defaults_and_startup_messages():
    handler, *_ = _make(FakeSettings("gw.local", 4196, 5))
    msgs = {m.topic: m for m in handler.startup_messages()}
    assert msgs[_state("gateway_host")].payload == "gw.local"
    assert msgs[_state("gateway_port")].payload == "4196"
    assert msgs[_state("poll_interval")].payload == "5"
    assert all(m.retain for m in msgs.values())


def test_missing_host_warns_once_and_publishes_no_host(caplog):
    caplog.set_level(logging.WARNING)
    handler, *_ = _make(FakeSettings(None, 4196, 5))
    assert handler.host is None
    assert _state("gateway_host") not in {m.topic for m in handler.startup_messages()}
    assert sum("host" in r.getMessage() for r in caplog.records) == 1


@pytest.mark.parametrize("bad", [0, 31, -1, None])
def test_interval_out_of_range_falls_back(bad, caplog):
    caplog.set_level(logging.WARNING)
    handler, *_ = _make(FakeSettings("h", 4196, bad))
    assert handler.interval == 5
    assert any("interval" in r.getMessage() for r in caplog.records)


@pytest.mark.parametrize("bad", [0, 70000, None])
def test_port_invalid_falls_back(bad):
    handler, *_ = _make(FakeSettings("h", bad, 5))
    assert handler.port == 4196


async def test_valid_change_applies_persists_echoes():
    handler, settings, gateway, _ = _make()
    out = await handler.handle(_cmd("poll_interval"), b"10", False)
    assert [(m.topic, m.payload, m.retain) for m in out] == [(_state("poll_interval"), "10", True)]
    assert handler.interval == 10
    assert settings.updates == [{"poll_interval_s": 10}]
    assert handler.last_change == "poll_interval"
    await _settle(handler)
    assert gateway.reconnects == []


async def test_same_value_echo_only():
    handler, settings, gateway, _ = _make()
    out = await handler.handle(_cmd("gateway_port"), b"4196", False)
    assert [m.payload for m in out] == ["4196"]
    assert settings.updates == []
    assert handler._reconnect_task is None
    assert handler.last_change is None
    assert gateway.reconnects == []


@pytest.mark.parametrize(
    ("key", "payload", "current"),
    [
        ("gateway_host", b"http://x", "gw.local"),
        ("gateway_port", b"abc", "4196"),
        ("poll_interval", b"\xff", "5"),
    ],
)
async def test_invalid_rejected_with_echo_and_warning(key, payload, current, caplog):
    caplog.set_level(logging.WARNING)
    handler, settings, gateway, _ = _make()
    out = await handler.handle(_cmd(key), payload, False)
    assert [(m.topic, m.payload, m.retain) for m in out] == [(_state(key), current, True)]
    assert settings.updates == []
    assert handler._reconnect_task is None
    assert gateway.reconnects == []
    assert len(caplog.records) == 1


async def test_rejected_payload_is_escaped_and_truncated(caplog):
    caplog.set_level(logging.WARNING)
    handler, *_ = _make()
    await handler.handle(_cmd("gateway_host"), b"a\nb" + b"x" * 100, False)
    text = caplog.records[0].getMessage()
    assert "a\\nb" in text and "\n" not in text and "x" * 70 not in text


async def test_rejection_warning_is_throttled(caplog):
    caplog.set_level(logging.WARNING)
    handler, *_ = _make()
    for _ in range(3):
        await handler.handle(_cmd("gateway_port"), b"abc", False)
    assert len(caplog.records) == 1


async def test_retained_command_ignored(caplog):
    caplog.set_level(logging.WARNING)
    handler, settings, gateway, _ = _make()
    out = await handler.handle(_cmd("gateway_port"), b"502", True)
    assert [m.payload for m in out] == ["4196"]
    assert handler.port == 4196
    assert settings.updates == []
    assert handler._reconnect_task is None
    assert len(caplog.records) == 1


async def test_unknown_topic_returns_nothing(caplog):
    caplog.set_level(logging.WARNING)
    handler, *_ = _make()
    assert await handler.handle("fairland/x/settings/nope/set", b"1", False) == []
    assert len(caplog.records) == 1


async def test_host_and_port_within_window_one_reconnect():
    handler, settings, gateway, clock = _make()
    await handler.handle(_cmd("gateway_host"), b"new.local", False)
    await handler.handle(_cmd("gateway_port"), b"502", False)
    await _settle(handler)
    assert gateway.reconnects == [("new.local", 502)]
    assert RECONNECT_DEBOUNCE_S == 2.0
    assert clock.sleeps[-1] == RECONNECT_DEBOUNCE_S


async def test_reconnect_waits_for_debounce():
    gate = asyncio.Event()
    settings = FakeSettings("gw.local", 4196, 5)
    gateway = FakeGateway()

    async def sleep(_s: float) -> None:
        await gate.wait()

    handler = SettingsHandler(settings, gateway, NODE, sleep=sleep)
    await handler.handle(_cmd("gateway_port"), b"502", False)
    await asyncio.sleep(0)
    assert gateway.reconnects == []
    gate.set()
    await _settle(handler)
    assert gateway.reconnects == [("gw.local", 502)]


async def test_no_reconnect_without_host():
    handler, _, gateway, _ = _make(FakeSettings(None, 4196, 5))
    await handler.handle(_cmd("gateway_port"), b"502", False)
    await _settle(handler)
    assert gateway.reconnects == []
    await handler.handle(_cmd("gateway_host"), b"gw", False)
    await _settle(handler)
    assert gateway.reconnects == [("gw", 502)]


async def test_reconnect_failure_keeps_setting(caplog):
    caplog.set_level(logging.WARNING)
    handler, settings, gateway, _ = _make()

    async def boom(host, port):
        raise OSError("unreachable")

    gateway.reconnect = boom
    await handler.handle(_cmd("gateway_port"), b"502", False)
    await _settle(handler)
    assert handler.port == 502
    assert any(r.levelno >= logging.WARNING for r in caplog.records)


async def test_persist_failure_keeps_value(caplog):
    caplog.set_level(logging.WARNING)
    handler, settings, gateway, _ = _make()

    def fail(**_c):
        raise OSError("disk")

    settings.update = fail
    out = await handler.handle(_cmd("gateway_port"), b"502", False)
    assert handler.port == 502
    assert [m.payload for m in out] == ["502"]
    assert caplog.records
    await _settle(handler)
    assert gateway.reconnects == [("gw.local", 502)]


async def test_aclose_cancels_pending_reconnect():
    gate = asyncio.Event()
    settings = FakeSettings("gw.local", 4196, 5)
    gateway = FakeGateway()

    async def sleep(_s: float) -> None:
        await gate.wait()

    handler = SettingsHandler(settings, gateway, NODE, sleep=sleep)
    await handler.handle(_cmd("gateway_port"), b"502", False)
    await asyncio.sleep(0)
    await handler.aclose()
    gate.set()
    await asyncio.sleep(0)
    assert gateway.reconnects == []


def test_keys_class_is_reexported_from_settings_module() -> None:
    from app.ha import settings
    from app.ha.keys import Keys

    assert settings.Keys is Keys


async def test_a_value_the_store_refuses_is_not_applied_echoed_or_reconnected(caplog):
    """A refusal (e.g. gateway edits in serial mode) is not a persistence failure: nothing changes."""
    from app.ha.ports import SettingRejectedError

    caplog.set_level(logging.WARNING)
    handler, settings, gateway, _ = _make()

    def refuse(**_c):
        raise SettingRejectedError("gateway_port: cannot be updated in serial mode")

    settings.update = refuse
    before = handler.port
    out = await handler.handle(_cmd("gateway_port"), b"502", False)
    await _settle(handler)
    assert handler.port == before and handler.last_change is None
    assert [m.payload for m in out] == [str(before)]  # the old value is echoed back
    assert gateway.reconnects == []
    assert any("refused" in r.getMessage() for r in caplog.records)
