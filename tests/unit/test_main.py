"""Entry point: startup, client selection, value naming and shutdown. No hardware, no network."""

import asyncio
import logging
import signal
from datetime import UTC, datetime

import pytest
import yaml

from app import main as app_main
from app.config import ModbusConfig
from app.main import build_client, describe_value, main, main_async
from app.modbus.boards import mwh298, mwh366
from app.modbus.client import PollSnapshot
from app.modbus.readonly_link import Framing
from app.version import __version__

M366, M298 = mwh366.PROFILE, mwh298.PROFILE


def test_version_flag_prints_version(capsys):
    with pytest.raises(SystemExit) as exc:
        main(["--version"])
    assert exc.value.code == 0
    assert __version__ in capsys.readouterr().out


def test_missing_config_exits_non_zero():
    assert main(["--config", "missing.yaml"]) == 1


def write_config(tmp_path, modbus=None, poll_interval_s=0.01):
    path = tmp_path / "config.yaml"
    path.write_text(
        yaml.dump(
            {
                "broker": {"host": "broker.local"},
                "modbus": modbus or {"mode": "tcp", "host": "gw.local", "framing": "auto"},
                "control": {"poll_interval_s": poll_interval_s},
            }
        )
    )
    return str(path)


async def test_invalid_config_is_a_diagnostic_not_a_traceback(tmp_path, caplog):
    path = write_config(tmp_path, modbus={"mode": "tcp"})  # no host
    with caplog.at_level(logging.ERROR):
        assert await main_async(path) == 1
    assert "Invalid config" in caplog.text and "modbus.host" in caplog.text


async def test_client_creation_failure_returns_one(tmp_path, monkeypatch, caplog):
    def boom(*a, **kw):
        raise ValueError("no client")

    monkeypatch.setattr(app_main, "build_client", boom)
    with caplog.at_level(logging.ERROR):
        assert await main_async(write_config(tmp_path)) == 1
    assert "Failed to create Modbus client" in caplog.text


# ---- build_client -----------------------------------------------------------------------------


def tcp(**kw):
    return ModbusConfig(mode="tcp", unit_id=1, framing=kw.pop("framing", "auto"), host="gw", port=502, **kw)


@pytest.mark.parametrize(
    ("framing", "expected"),
    [("auto", Framing.TCP), ("TCP", Framing.TCP), ("RTU_OVER_TCP", Framing.RTU)],
)
def test_tcp_framing_is_mapped(framing, expected):
    client = build_client(tcp(framing=framing), M366)
    assert client._framing is expected


def test_unknown_tcp_framing_is_rejected():
    with pytest.raises(ValueError, match="Unknown framing"):
        build_client(tcp(framing="bogus"), M366)


def test_serial_config_builds_an_rtu_client():
    serial = ModbusConfig(mode="serial", unit_id=1, framing="auto", serial_port="/dev/ttyUSB0", baudrate=19200)
    assert build_client(serial, M366)._framing is Framing.RTU


def test_unknown_mode_is_rejected():
    with pytest.raises(ValueError, match="Unknown modbus mode"):
        build_client(ModbusConfig(mode="carrier-pigeon", unit_id=1, framing="auto"), M366)


def test_the_example_config_starts(tmp_path):
    """The supplied example must load and build a client unchanged."""
    from app.config import load_config

    config = load_config("config.yaml.example")
    assert build_client(config.modbus, M366) is not None


# ---- describe_value ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("profile", "key", "raw", "expected"),
    [
        (M366, "operating_mode", 0, "auto"),
        (M366, "operating_mode", 2, "cooling"),
        (M366, "power_mode", 3, "turbo"),
        (M298, "power_mode", 1, "silence"),
        (M366, "power_mode", 9, "unknown(9)"),
        (M366, "target_temp_heating", 116, "28.0 °C"),
        (M366, "power", True, "ON"),
        (M366, "power", False, "OFF"),
        (M366, "not_a_register", 5, "5"),
    ],
)
def test_describe_value_uses_the_selected_profile(profile, key, raw, expected):
    assert describe_value(profile, key, raw) == expected


# ---- run and shutdown --------------------------------------------------------------------------


class FakeClient:
    def __init__(self, fail=False):
        self.fail = fail
        self.connected = True
        self.closed = 0

    def close(self):
        self.closed += 1
        self.connected = False

    async def poll(self):
        if self.fail:
            raise RuntimeError("bus down")
        return PollSnapshot(
            values={"operating_mode": 0, "power_mode": 3, "target_temp_heating": 116, "power": True},
            blocks=(),
            taken_at=datetime.now(UTC),
            complete=True,
        )


async def run_until_logged(tmp_path, monkeypatch, caplog, client, wanted, poll_interval_s=0.01):
    """Run main_async with a fake client and a fast clock, send SIGINT once `wanted` is logged."""
    real_sleep = asyncio.sleep
    handlers = {}

    async def fast_sleep(delay, *a):
        await real_sleep(0.001)

    monkeypatch.setattr(app_main, "build_client", lambda *a: client)
    monkeypatch.setattr(app_main.asyncio, "sleep", fast_sleep)
    monkeypatch.setattr(app_main.signal, "signal", lambda signum, handler: handlers.__setitem__(signum, handler))

    async def interrupt():
        for _ in range(2000):
            await real_sleep(0.001)
            if handlers and wanted in caplog.text:
                break
        handlers[signal.SIGINT](signal.SIGINT, None)

    with caplog.at_level(logging.INFO):
        result, _ = await asyncio.gather(
            main_async(write_config(tmp_path, poll_interval_s=poll_interval_s)), interrupt()
        )
    return result


async def test_poll_results_are_logged_with_profile_names(tmp_path, monkeypatch, caplog):
    client = FakeClient()
    result = await run_until_logged(tmp_path, monkeypatch, caplog, client, "target_temp_heating")
    assert result == 0
    assert client.closed == 1, "shutdown must release the Modbus connection"
    assert "[POLL] operating_mode: 0 (auto)" in caplog.text
    assert "[POLL] power_mode: 3 (turbo)" in caplog.text
    assert "[POLL] target_temp_heating: 116 (28.0 °C)" in caplog.text
    assert "Shutting down" in caplog.text


async def test_a_sub_second_poll_interval_does_not_stop_the_logger(tmp_path, monkeypatch, caplog):
    result = await run_until_logged(tmp_path, monkeypatch, caplog, FakeClient(), "[POLL] power:", poll_interval_s=0.5)
    assert result == 0
    assert "ZeroDivisionError" not in caplog.text


async def test_final_error_counts_come_from_the_live_state(tmp_path, monkeypatch, caplog):
    result = await run_until_logged(tmp_path, monkeypatch, caplog, FakeClient(fail=True), "Waiting for first poll")
    assert result == 0
    final = [r.getMessage() for r in caplog.records if "Poll loop stopped" in r.getMessage()]
    assert final and "Final errors: 0 polls" not in final[0]


# ---- demo wrapper ------------------------------------------------------------------------------


def test_demo_wrapper_runs_the_controller_with_the_config(monkeypatch):
    from app import main_demo

    seen = []
    monkeypatch.setattr(main_demo, "run_controller", lambda argv: seen.append(argv) or 0)
    assert main_demo.main("my.yaml") == 0
    assert seen == [["--config", "my.yaml"]]
