"""Entry point: startup, client selection, value naming and shutdown. No hardware, no network."""

import asyncio
import logging
import signal
from datetime import UTC, datetime

import pytest
import yaml

from app import main as app_main
from app.config import ModbusConfig
from app.main import (
    ConfigSettings,
    TimedClient,
    adapt_snapshot,
    build_client,
    failed_pass,
    main,
    main_async,
)
from app.modbus.boards import mwh298, mwh366
from app.modbus.client import PollSnapshot, WriteResult, WriteStatus
from app.modbus.model import Table
from app.modbus.readonly_link import BlockResult, BlockSpec, Framing, Outcome
from app.version import __version__

M366, M298 = mwh366.PROFILE, mwh298.PROFILE


def test_version_flag_prints_version(capsys):
    with pytest.raises(SystemExit) as exc:
        main(["--version"])
    assert exc.value.code == 0
    assert __version__ in capsys.readouterr().out


def test_missing_config_exits_non_zero():
    assert main(["--config", "missing.yaml"]) == 1


def write_config(tmp_path, modbus=None, poll_interval_s=None, board=None, broker=None, device_id=None):
    path = tmp_path / "config.yaml"
    data = {
        "broker": broker or {"host": "broker.local"},
        "modbus": modbus or {"mode": "tcp", "host": "gw.local", "framing": "auto"},
    }
    if poll_interval_s is not None:
        data["control"] = {"poll_interval_s": poll_interval_s}
    if board is not None:
        data["board"] = {"profile": board}
    if device_id is not None:
        data["device_id"] = device_id
    path.write_text(yaml.dump(data))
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


# ---- adapters ---------------------------------------------------------------------------------


D, H = Table.DISCRETE_INPUT, Table.HOLDING


def ok_block(table, start, values):
    return BlockResult(BlockSpec(table, start, len(values)), Outcome.OK, values=tuple(values))


def failed_block(table, start, count):
    return BlockResult(BlockSpec(table, start, count), Outcome.FAILED)


def client_snapshot(blocks, values):
    return PollSnapshot(values=values, blocks=tuple(blocks), taken_at=NOW, complete=True)


NOW = datetime(2026, 12, 2, 12, 0, tzinfo=UTC)


def test_adapted_snapshot_decodes_values_and_counts_blocks():
    snap = client_snapshot(
        [ok_block(H, 0, [1, 2, 3]), failed_block(H, 3, 3)],
        {"target_temp_heating": 116, "operating_mode": 2, "power": True, "not_a_register": 9},
    )
    adapted = adapt_snapshot(M366, snap, 1.25)
    assert adapted.values == {"target_temp_heating": 28.0, "operating_mode": 2, "power": True}
    assert (adapted.blocks_ok, adapted.blocks_failed, adapted.duration_s, adapted.taken_at) == (1, 1, 1.25, NOW)
    assert adapted.faults_read is False and adapted.active_faults == ()


def test_adapted_snapshot_decodes_the_fault_block():
    address = next(iter(M366.faults))
    bits = [0] * 48
    bits[address - M366.fault_block_start] = 1
    adapted = adapt_snapshot(M366, client_snapshot([ok_block(D, M366.fault_block_start, bits)], {}), 0.1)
    assert adapted.faults_read is True
    assert [f.address for f in adapted.active_faults] == [address]


def test_a_failed_or_unconfirmed_fault_block_is_not_read():
    start = M366.fault_block_start
    failed = adapt_snapshot(M366, client_snapshot([failed_block(D, start, 48)], {}), 0.1)
    unconfirmed = BlockResult(BlockSpec(D, start, 48), Outcome.OK, values=(0,) * 48, unconfirmed=True)
    other = adapt_snapshot(M366, client_snapshot([unconfirmed], {}), 0.1)
    assert failed.faults_read is False and other.faults_read is False


def test_a_pass_that_raised_counts_every_block_as_failed():
    adapted = failed_pass(M366, 0.5)
    assert (adapted.blocks_ok, adapted.blocks_failed) == (0, len(M366.poll_blocks))
    assert adapted.values == {} and adapted.faults_read is False and adapted.taken_at.tzinfo is not None


async def test_timed_client_records_the_poll_duration_and_delegates():
    ticks = iter([10.0, 12.5])

    class Inner:
        connected = True

        async def poll(self, between_blocks=None):
            return "snapshot"

    timed = TimedClient(Inner(), monotonic=lambda: next(ticks))
    assert await timed.poll() == "snapshot"
    assert timed.last_poll_duration_s == 2.5
    assert timed.connected is True


class FakePersistence:
    def __init__(self):
        self.saved = []

    def queue_save(self, config):
        self.saved.append(config)


def seeded_updater(tmp_path, **kw):
    from app.config import ConfigUpdater, load_config

    updater = ConfigUpdater()
    updater.update_config(load_config(write_config(tmp_path, **kw)))
    return updater


def test_settings_port_reads_the_current_config(tmp_path):
    settings = ConfigSettings(seeded_updater(tmp_path), FakePersistence())
    assert (settings.gateway_host, settings.gateway_port, settings.poll_interval_s) == ("gw.local", 502, 5)


def test_settings_update_applies_and_queues_a_save(tmp_path):
    persistence = FakePersistence()
    updater = seeded_updater(tmp_path)
    settings = ConfigSettings(updater, persistence)
    settings.update(gateway_host="new-gw", gateway_port=4196, poll_interval_s=9)
    assert (settings.gateway_host, settings.gateway_port, settings.poll_interval_s) == ("new-gw", 4196, 9)
    assert persistence.saved == [updater.get_config()]


def test_an_invalid_settings_update_changes_nothing(tmp_path):
    from app.ha.ports import SettingRejectedError

    persistence = FakePersistence()
    settings = ConfigSettings(seeded_updater(tmp_path), persistence)
    with pytest.raises(SettingRejectedError):
        settings.update(poll_interval_s=99)
    assert settings.poll_interval_s == 5 and persistence.saved == []


def test_gateway_edits_in_serial_mode_are_refused_not_applied(tmp_path):
    from app.config import ConfigUpdater, load_config
    from app.ha.ports import SettingRejectedError

    device = tmp_path / "ttyUSB0"
    device.touch()
    updater = ConfigUpdater()
    updater.update_config(load_config(write_config(tmp_path, modbus={"mode": "serial", "serial_port": str(device)})))
    persistence = FakePersistence()
    with pytest.raises(SettingRejectedError):
        ConfigSettings(updater, persistence).update(gateway_host="gw.local")
    assert persistence.saved == []


def test_a_raw_zero_on_a_zero_means_unsupported_register_is_dropped_before_decoding():
    """Raw 0 is the board's 'not supported'; raw 60 decodes to a real 0 degrees and is kept."""
    key = next(r.key for r in M298.registers if r.zero_means_unsupported)
    register = M298.register(key)
    assert register.codec.value == "temp_type1"  # raw 0 would decode to -30, raw 60 to 0
    unsupported = adapt_snapshot(M298, client_snapshot([], {key: 0}), 0.1)
    assert key not in unsupported.values
    real_zero = adapt_snapshot(M298, client_snapshot([], {key: 60}), 0.1)
    assert real_zero.values[key] == 0.0


def test_an_unconfirmed_block_does_not_count_as_a_successful_read():
    unconfirmed = BlockResult(BlockSpec(H, 0, 3), Outcome.OK, values=(1, 2, 3), unconfirmed=True)
    adapted = adapt_snapshot(M366, client_snapshot([unconfirmed, ok_block(H, 3, [1, 2, 3])], {}), 0.1)
    assert (adapted.blocks_ok, adapted.blocks_failed) == (1, 1)


# ---- run and shutdown --------------------------------------------------------------------------


class FakeClient:
    def __init__(self, fail=False, events=None):
        self.fail = fail
        self.connected = True
        self.closed = 0
        self.events = events if events is not None else []
        self.reconnects = []
        self.writes = []

    def close(self):
        self.closed += 1
        self.connected = False
        self.events.append("client closed")

    async def reconnect(self, host, port):
        self.reconnects.append((host, port))

    async def write(self, key, value):
        self.writes.append((key, value))
        raw = int(value)
        return WriteResult(key, WriteStatus.CONFIRMED, raw, read_back=raw)

    async def poll(self, between_blocks=None):
        if self.fail:
            raise RuntimeError("bus down")
        return PollSnapshot(
            values={"operating_mode": 0, "power_mode": 3, "target_temp_heating": 116, "power": True},
            blocks=(ok_block(H, 0, [1, 2, 3]),),
            taken_at=datetime.now(UTC),
            complete=True,
        )


class FakeBridge:
    """Stands in for `HaBridge`: records what main hands it and never touches a broker."""

    instances: list = []
    events: list = []

    def __init__(self, profile, node, version, broker, connector, handler, settings, control_handler=None):
        self.profile, self.node, self.version, self.broker = profile, node, version, broker
        self.handler, self.settings, self.control_handler = handler, settings, control_handler
        self.offered = []
        self.offered_values = []
        self.shutdowns = 0
        FakeBridge.instances.append(self)

    def offer(self, snapshot):
        self.offered.append(snapshot)
        if self.control_handler is not None:  # as the real bridge does
            self.control_handler.observe(snapshot.values, snapshot.blocks_ok >= 1)

    def offer_values(self, values):
        self.offered_values.append(dict(values))

    async def run(self):
        await asyncio.Event().wait()

    async def shutdown(self):
        self.shutdowns += 1
        FakeBridge.events.append("bridge shutdown")


async def run_controller(tmp_path, monkeypatch, client, until, **config_kw):
    """Run main_async with a fake client, a fake bridge and a fast clock; send SIGINT once `until(bridge)`."""
    real_sleep = asyncio.sleep
    handlers = {}
    FakeBridge.instances, FakeBridge.events = [], client.events

    async def fast_sleep(delay, *a):
        await real_sleep(0.001)

    monkeypatch.setattr(app_main, "build_client", lambda *a: client)
    monkeypatch.setattr(app_main, "HaBridge", FakeBridge)
    monkeypatch.setattr(app_main.asyncio, "sleep", fast_sleep)
    monkeypatch.setattr(app_main.signal, "signal", lambda signum, handler: handlers.__setitem__(signum, handler))

    async def interrupt():
        for _ in range(2000):
            await real_sleep(0.001)
            if handlers and FakeBridge.instances and until(FakeBridge.instances[0]):
                break
        handlers[signal.SIGINT](signal.SIGINT, None)

    result, _ = await asyncio.gather(main_async(write_config(tmp_path, **config_kw)), interrupt())
    return result


async def test_startup_builds_the_bridge_with_the_configured_profile_and_the_default_interval(tmp_path, monkeypatch):
    result = await run_controller(
        tmp_path, monkeypatch, FakeClient(), lambda b: True, board="mwh298", device_id="pool_2"
    )
    bridge = FakeBridge.instances[0]
    assert result == 0
    assert bridge.profile is M298
    assert bridge.node == "pool_2" and bridge.version == __version__
    assert bridge.broker.host == "broker.local"
    assert bridge.handler.interval == 5 and bridge.settings.poll_interval_s == 5


async def test_each_poll_reaches_the_bridge_decoded(tmp_path, monkeypatch):
    client = FakeClient()
    assert await run_controller(tmp_path, monkeypatch, client, lambda b: b.offered, poll_interval_s=1) == 0
    first = FakeBridge.instances[0].offered[0]
    assert first.values["target_temp_heating"] == 28.0
    assert first.values["power_mode"] == 3
    assert first.blocks_ok == 1


async def test_a_pass_that_raises_still_reaches_the_bridge_as_failed(tmp_path, monkeypatch):
    client = FakeClient(fail=True)
    assert await run_controller(tmp_path, monkeypatch, client, lambda b: b.offered) == 0
    assert FakeBridge.instances[0].offered[0].blocks_ok == 0


async def test_shutdown_tells_home_assistant_before_the_pump_link_is_closed(tmp_path, monkeypatch):
    client = FakeClient()
    assert await run_controller(tmp_path, monkeypatch, client, lambda b: b.offered) == 0
    assert FakeBridge.instances[0].shutdowns == 1
    assert client.events == ["bridge shutdown", "client closed"]
    assert client.closed == 1, "shutdown must release the Modbus connection"


async def test_a_gateway_change_from_home_assistant_switches_the_client_and_is_saved(tmp_path, monkeypatch):
    client = FakeClient()

    async def change(bridge):
        topic = f"fairland/{bridge.node}/settings/gateway_host/set"
        await bridge.handler.handle(topic, b"new-gw.local", False)

    real_run = FakeBridge.run

    async def run_and_change(self):
        await change(self)
        await real_run(self)

    monkeypatch.setattr(FakeBridge, "run", run_and_change)
    assert await run_controller(tmp_path, monkeypatch, client, lambda b: client.reconnects) == 0
    assert client.reconnects == [("new-gw.local", 502)]
    saved = yaml.safe_load((tmp_path / "config.yaml").read_text())
    assert saved["modbus"]["host"] == "new-gw.local"


async def test_a_broker_setting_that_is_not_text_stops_startup_naming_it(tmp_path, caplog):
    path = write_config(tmp_path, broker={"host": "broker.local", "username": 5})
    with caplog.at_level(logging.ERROR):
        assert await main_async(path) == 1
    assert "mqtt_username" in caplog.text


async def test_final_error_counts_come_from_the_live_state(tmp_path, monkeypatch, caplog):
    with caplog.at_level(logging.INFO):
        result = await run_controller(tmp_path, monkeypatch, FakeClient(fail=True), lambda b: b.offered)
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


async def test_a_bridge_that_crashes_is_reported_not_silent(tmp_path, monkeypatch, caplog):
    async def crash(self):
        raise RuntimeError("discovery blew up")

    monkeypatch.setattr(FakeBridge, "run", crash)
    with caplog.at_level(logging.ERROR):
        result = await run_controller(tmp_path, monkeypatch, FakeClient(), lambda b: b.offered)
    assert result == 0
    assert "Home Assistant bridge stopped with an error: RuntimeError: discovery blew up" in caplog.text


# ---- controls (spec K1.1, K3.1, K7) ---------------------------------------------------------


async def test_an_unverified_profile_subscribes_no_control_topic(tmp_path, monkeypatch):
    await run_controller(tmp_path, monkeypatch, FakeClient(), lambda b: True, board="mwh298")
    assert FakeBridge.instances[0].control_handler.command_topics == ()


async def test_a_valid_command_reaches_the_poll_loop_and_the_client(tmp_path, monkeypatch, caplog):
    client = FakeClient()
    sent = []

    async def drive(bridge):
        handler = bridge.control_handler
        while not bridge.offered:
            await asyncio.sleep(0)
        assert handler.command_topics
        sent.append(handler.handle(f"fairland/{bridge.node}/control/power/set", b"OFF", False))

    real_run = FakeBridge.run

    async def run_and_drive(self):
        asyncio.get_running_loop().create_task(drive(self))
        await real_run(self)

    monkeypatch.setattr(FakeBridge, "run", run_and_drive)
    with caplog.at_level(logging.ERROR):
        assert await run_controller(tmp_path, monkeypatch, client, lambda b: client.writes and b.offered_values) == 0
    assert client.writes == [("power", False)]
    assert sent == [[]]
    assert FakeBridge.instances[0].offered_values == [{"power": False}]  # the read-back was published
    assert "stopped with an error" not in caplog.text


def test_a_full_queue_is_a_rejected_command():
    from app.control.poll_loop import QueueFullError
    from app.ha.ports import CommandRejectedError
    from app.main import PollLoopCommands

    class Full:
        def enqueue_commands(self, commands):
            raise QueueFullError("full")

    with pytest.raises(CommandRejectedError):
        PollLoopCommands(Full()).enqueue_all([("power", True)])


def _states(result):
    from dataclasses import replace

    from app.state import AppState, ConnectionState, ControlSettings, LastWrite

    base = AppState(
        poll_snapshot=None,
        settings=ControlSettings(poll_interval_s=5, heating_target_c=28.0, cooling_target_c=24.0),
        connection_state=ConnectionState.DISCONNECTED,
        last_write=None,
        updated_at=NOW,
    )
    return base, replace(base, last_write=LastWrite("power_mode", 3, result, NOW))


class _Bridge:
    def offer(self, snapshot):
        raise AssertionError("no snapshot expected")


@pytest.mark.parametrize("result", ["mismatch", "failed"])
def test_a_failed_write_logs_one_warning_and_repeats_stay_bounded(result, caplog):
    from dataclasses import replace

    from app.main import feed_bridge

    callback = feed_bridge(_Bridge(), M366, TimedClient(object()))
    old, new = _states(result)
    with caplog.at_level(logging.INFO):
        callback(old, new)
        for _ in range(50):
            callback(new, replace(new, last_write=replace(new.last_write)))
    lines = [r for r in caplog.records if r.levelno >= logging.WARNING]
    assert len(lines) == 1
    assert lines[0].getMessage() == f"write to power_mode ended {result}"
    assert "3" not in lines[0].getMessage()


def test_a_confirmed_write_logs_nothing_above_info(caplog):
    from app.main import feed_bridge

    callback = feed_bridge(_Bridge(), M366, TimedClient(object()))
    old, new = _states("confirmed")
    with caplog.at_level(logging.INFO):
        callback(old, new)
    assert [r for r in caplog.records if r.levelno > logging.INFO] == []


# ---- responsive-controls: feed_bridge hands the read-back to the bridge (K8) ----------------------


class _ValuesBridge:
    def __init__(self) -> None:
        self.values: list[dict] = []

    def offer(self, snapshot):
        raise AssertionError("no snapshot expected")

    def offer_values(self, values):
        self.values.append(dict(values))


def _write_states(result, read_back, key="power_mode", attempted=3):
    from dataclasses import replace

    from app.state import AppState, ConnectionState, ControlSettings, LastWrite

    base = AppState(
        poll_snapshot=None,
        settings=ControlSettings(poll_interval_s=5, heating_target_c=28.0, cooling_target_c=24.0),
        connection_state=ConnectionState.DISCONNECTED,
        last_write=None,
        updated_at=NOW,
    )
    return base, replace(base, last_write=LastWrite(key, attempted, result, NOW, read_back=read_back))


def test_a_mismatch_publishes_what_the_pump_reports():
    """K8.1, K8.5: turbo read back as smart shows smart."""
    from app.main import feed_bridge

    bridge = _ValuesBridge()
    feed_bridge(bridge, M366, TimedClient(object()))(*_write_states("mismatch", 0))
    assert bridge.values == [{"power_mode": 0}]


def test_a_confirmed_setpoint_is_decoded():
    from app.main import feed_bridge

    bridge = _ValuesBridge()
    feed_bridge(bridge, M366, TimedClient(object()))(*_write_states("confirmed", 116, "target_temp_heating", 28.0))
    assert bridge.values == [{"target_temp_heating": 28.0}]


def test_a_failed_write_publishes_nothing():
    """K8.2"""
    from app.main import feed_bridge

    bridge = _ValuesBridge()
    feed_bridge(bridge, M366, TimedClient(object()))(*_write_states("failed", None))
    assert bridge.values == []


def test_the_same_write_is_not_published_twice():
    from app.main import feed_bridge

    bridge = _ValuesBridge()
    callback = feed_bridge(bridge, M366, TimedClient(object()))
    old, new = _write_states("confirmed", 1)
    callback(old, new)
    callback(new, new)
    assert bridge.values == [{"power_mode": 1}]


def test_a_write_that_raised_publishes_nothing():
    """Safety review of responsive-controls: a raised write is recorded as failed with no read-back."""
    from app.main import feed_bridge

    bridge = _ValuesBridge()
    feed_bridge(bridge, M366, TimedClient(object()))(*_write_states("failed", None, "power", True))
    assert bridge.values == []


# ---- timeout and retries wiring (connection-settings S9, modbus-connection R5.4) -----------------------


def test_build_client_gives_the_client_the_configured_timeout_and_retries_in_tcp_mode():
    client = build_client(tcp(timeout=1.5, retries=4), M366)
    assert (client.timeout, client.retries) == (1.5, 4)


def test_build_client_gives_the_client_the_configured_timeout_and_retries_in_serial_mode():
    serial = ModbusConfig(mode="serial", unit_id=1, framing="auto", serial_port="/dev/ttyUSB0", timeout=2.0, retries=1)
    client = build_client(serial, M366)
    assert (client.timeout, client.retries) == (2.0, 1)


def test_build_client_defaults_are_half_a_second_and_two_retries():
    client = build_client(tcp(), M366)
    assert (client.timeout, client.retries) == (0.5, 2)


def test_settings_port_reads_and_updates_timeout_and_retries(tmp_path):
    persistence = FakePersistence()
    updater = seeded_updater(tmp_path)
    settings = ConfigSettings(updater, persistence)
    assert (settings.modbus_timeout, settings.modbus_retries) == (0.5, 2)
    settings.update(modbus_timeout=1.5, modbus_retries=4)
    assert (settings.modbus_timeout, settings.modbus_retries) == (1.5, 4)
    assert persistence.saved == [updater.get_config()]


def test_a_refused_timeout_or_retries_value_changes_nothing(tmp_path):
    from app.ha.ports import SettingRejectedError

    persistence = FakePersistence()
    settings = ConfigSettings(seeded_updater(tmp_path), persistence)
    for update in ({"modbus_timeout": 0.1}, {"modbus_retries": 6}):
        with pytest.raises(SettingRejectedError):
            settings.update(**update)
    assert (settings.modbus_timeout, settings.modbus_retries) == (0.5, 2) and persistence.saved == []


async def test_a_settings_command_changes_the_real_client_and_the_saved_file(tmp_path):
    """The handler, ConfigSettings, ConfigUpdater, Persistence and a real client with a fake connector."""
    from app.config import ConfigUpdater, Persistence, load_config
    from app.ha import topics
    from app.ha.settings import SettingsHandler
    from app.modbus.client import ModbusClient
    from tests.unit.fakes import FakeClock, FakeWritableClient

    path = write_config(tmp_path)
    updater = ConfigUpdater()
    updater.update_config(load_config(path))
    persistence = Persistence(path, debounce_delay_s=60.0)
    settings = ConfigSettings(updater, persistence)
    clock = FakeClock()
    link = FakeWritableClient(clock)

    async def connect():
        return link

    client = ModbusClient(M366, host="gw.local", connector=connect, sleep=clock.sleep, monotonic=clock.monotonic)
    handler = SettingsHandler(settings, client, "pool_heat_pump")
    client._client = link  # an open link, so the timeout change has something to close

    out = await handler.handle(topics.setting_command("pool_heat_pump", "modbus_retries"), b"4", False)
    assert [m.payload for m in out] == ["4"] and client.retries == 4 and link.closed == 0
    out = await handler.handle(topics.setting_command("pool_heat_pump", "modbus_timeout"), b"1.5", False)
    assert [m.payload for m in out] == ["1.5"] and client.timeout == 1.5 and link.closed == 1
    assert (updater.get_config().modbus.timeout, updater.get_config().modbus.retries) == (1.5, 4)
    persistence.flush()
    saved = yaml.safe_load(open(path))
    assert (saved["modbus"]["timeout"], saved["modbus"]["retries"]) == (1.5, 4)

    for key, payload in (("modbus_timeout", b"0.1"), ("modbus_retries", b"9")):
        await handler.handle(topics.setting_command("pool_heat_pump", key), payload, False)
    assert (client.timeout, client.retries) == (1.5, 4) and link.closed == 1
    assert (updater.get_config().modbus.timeout, updater.get_config().modbus.retries) == (1.5, 4)


# ---- library logging (modbus-connection R9) ------------------------------------------------------------


class _Records(logging.Handler):
    def __init__(self):
        super().__init__(logging.DEBUG)
        self.records = []

    def emit(self, record):
        self.records.append(record)


@pytest.fixture
def logging_state():
    """The real logging module, restored afterwards: the root level, the pymodbus levels, our handler."""
    names = ("pymodbus", "pymodbus.logging", "pymodbus_internal")
    root = logging.getLogger()
    saved = (root.level, [(n, logging.getLogger(n).level) for n in names])
    handler = _Records()
    lib = logging.getLogger("pymodbus.logging")
    lib.addHandler(handler)
    yield handler
    lib.removeHandler(handler)
    root.setLevel(saved[0])
    for name, level in saved[1]:
        logging.getLogger(name).setLevel(level)


def _library_logs():
    """What pymodbus does for a lost read: an error with the last frames, and a packet trace."""
    from pymodbus.logging import Log

    Log.last_log_text, Log.repeat_log = "", False  # the library drops a message equal to the last one
    Log.error("No response received after {} retries, continue with next request", 0)
    Log.debug("send: {}", b"\x01\x03", ":hex")


def test_by_default_the_library_emits_nothing_at_any_level(logging_state):
    """R9.1"""
    app_main.configure_logging({})
    _library_logs()
    assert logging_state.records == []
    assert logging.getLogger().level == logging.INFO


@pytest.mark.parametrize("value", ["DEBUG", "debug", " Debug "])
def test_at_debug_the_library_records_arrive(logging_state, value):
    """R9.2"""
    app_main.configure_logging({"LOG_LEVEL": value})
    _library_logs()
    levels = {r.levelno for r in logging_state.records}
    assert levels == {logging.ERROR, logging.DEBUG}
    assert logging.getLogger().level == logging.DEBUG


def test_a_second_call_at_debug_after_the_default_unsilences_the_library(logging_state):
    """R9.2"""
    app_main.configure_logging({})
    app_main.configure_logging({"LOG_LEVEL": "DEBUG"})
    _library_logs()
    assert len(logging_state.records) == 2


def test_the_apps_own_throttled_warning_is_still_emitted_by_default(logging_state):
    """R9.3"""
    from app.log_throttle import LogThrottle

    app_main.configure_logging({})
    own = _Records()
    logger = logging.getLogger("app.control.poll_loop")
    logger.addHandler(own)
    try:
        LogThrottle(logger).warning("poll_blocks_failed", "Poll: %d of %d block(s) failed, first: %s", 1, 17, "x")
    finally:
        logger.removeHandler(own)
    assert [r.levelno for r in own.records] == [logging.WARNING]


def test_an_unknown_level_uses_info_with_one_warning_and_a_silent_library(logging_state, caplog):
    """R9.4"""
    app_main.configure_logging({"LOG_LEVEL": "loud"})
    warnings = [r for r in caplog.records if "LOG_LEVEL" in r.getMessage()]
    assert len(warnings) == 1 and warnings[0].levelno == logging.WARNING
    assert logging.getLogger().level == logging.INFO
    _library_logs()
    assert logging_state.records == []


@pytest.mark.parametrize(("value", "level"), [("WARNING", logging.WARNING), ("error", logging.ERROR)])
def test_warning_and_error_set_the_root_level_and_keep_the_library_silent(logging_state, value, level):
    app_main.configure_logging({"LOG_LEVEL": value})
    assert logging.getLogger().level == level
    _library_logs()
    assert logging_state.records == []


def test_main_configures_logging_from_the_environment(monkeypatch, tmp_path):
    seen = []
    monkeypatch.setattr(app_main, "configure_logging", lambda env=None: seen.append(env))
    assert main(["--config", str(tmp_path / "missing.yaml")]) == 1
    assert seen == [None]


# ---- commands-between-blocks: a write made during a pass reaches the bridge once (L8.5, L8.6) ------------


def _loop_config():
    from app.config import BrokerConfig, Config, ControlConfig, ModbusConfig

    return Config(
        broker=BrokerConfig(host="localhost", port=1883, username=None, password=None),
        modbus=ModbusConfig(mode="tcp", host="localhost", port=4196, unit_id=1, framing="TCP", timeout=3),
        board_profile_key="mwh366",
        control=ControlConfig(poll_interval_s=10.0, heating_target_c=28.0, cooling_target_c=20.0),
    )


def _loop_state():
    from app.state import AppState, ConnectionState, ControlSettings

    return AppState(
        poll_snapshot=None,
        settings=ControlSettings(poll_interval_s=10.0, heating_target_c=28.0, cooling_target_c=20.0),
        connection_state=ConnectionState.DISCONNECTED,
        last_write=None,
        updated_at=NOW,
    )


class _OrderedBridge:
    """Records, in order, what the bridge is offered."""

    def __init__(self) -> None:
        self.events: list[tuple[str, dict]] = []

    def offer(self, snapshot):
        self.events.append(("snapshot", dict(snapshot.values)))

    def offer_values(self, values):
        self.events.append(("values", dict(values)))


def _three_sleeps_then_block():
    """A sleep_fn that returns at once twice (start, after poll 1) and then waits for good."""
    calls = []

    async def sleep(seconds):
        calls.append(seconds)
        if len(calls) >= 3:
            await asyncio.Event().wait()

    return sleep


async def test_a_mismatch_written_during_a_pass_is_logged_and_offered_once(caplog):
    """L8.6: the notification after the pass does not report the write again."""
    from app.control import PollLoop
    from app.main import feed_bridge

    class Client(FakeClient):
        polls = 0

        async def poll(self, between_blocks=None):
            Client.polls += 1
            if Client.polls == 2:
                loop.enqueue_command("power_mode", 3)
            if between_blocks is not None:
                await between_blocks()
            return await super().poll()

        async def write(self, key, value):
            return WriteResult(key, WriteStatus.MISMATCH, 3, read_back=0)

    Client.polls = 0
    bridge = _OrderedBridge()
    loop = PollLoop(Client(), _loop_config(), _loop_state(), sleep_fn=_three_sleeps_then_block())
    loop.on_state_changed(feed_bridge(bridge, M366, TimedClient(object())))
    with caplog.at_level(logging.INFO):
        task = asyncio.create_task(loop.run())
        for _ in range(500):
            if len([e for e in bridge.events if e[0] == "snapshot"]) == 2:
                break
            await asyncio.sleep(0.001)
        await loop.stop()
        await task
    assert [e[0] for e in bridge.events] == ["snapshot", "values", "snapshot"]
    assert [r.getMessage() for r in caplog.records if r.levelno >= logging.WARNING] == [
        "write to power_mode ended mismatch"
    ]


async def test_a_power_command_mid_pass_is_written_between_blocks_and_the_pass_shows_the_new_state():
    """L8.1, L8.5, L8.6, end to end on a real client with a fake link."""
    from app.control import PollLoop
    from app.main import feed_bridge
    from app.modbus.client import ModbusClient
    from tests.unit.fakes import FakeClock, FakeWritableClient, ack, bits, registers

    def reply(block):
        if block.table in (Table.COIL, Table.DISCRETE_INPUT):
            return bits([i == 0 for i in range(block.count)])  # power on
        return registers([block.start + i for i in range(block.count)])

    plan = M366.poll_blocks
    power_off = bits([False] * 48)
    script = [reply(b) for b in plan]  # poll 1
    for i, block in enumerate(plan):  # poll 2: the command arrives while block 1 is read
        script.append(reply(block))
        if i == 1:
            script += [ack(), power_off, power_off]  # the write, its read-back, the re-read of block 0
    clock = FakeClock()
    fake_link = FakeWritableClient(clock, script)
    bridge = _OrderedBridge()
    holder = {}

    def on_request(index):
        if index == len(plan) + 1:  # the second request of poll 2
            holder["loop"].enqueue_command("power", False)

    fake_link._on_request = on_request

    async def connector():
        return fake_link

    client = ModbusClient(M366, connector=connector, sleep=clock.sleep, monotonic=clock.monotonic, now=lambda: NOW)
    timed = TimedClient(client, monotonic=clock.monotonic)
    loop = PollLoop(timed, _loop_config(), _loop_state(), sleep_fn=_three_sleeps_then_block())
    holder["loop"] = loop
    loop.on_state_changed(feed_bridge(bridge, M366, timed))
    task = asyncio.create_task(loop.run())
    for _ in range(1000):
        if len([e for e in bridge.events if e[0] == "snapshot"]) == 2:
            break
        await asyncio.sleep(0.001)
    await loop.stop()
    await task
    kinds = [e[0] for e in bridge.events]
    assert kinds == ["snapshot", "values", "snapshot"]
    assert bridge.events[0][1]["power"] is True
    assert bridge.events[1][1] == {"power": False}  # offered before the pass ended
    assert bridge.events[2][1]["power"] is False  # never the old reading
    sent = [(c.method, c.address) for c in fake_link.calls[len(plan) : len(plan) + 6]]
    assert sent == [
        ("read_coils", 0),
        ("read_discrete_inputs", 0),
        ("write_coil", 0),
        ("read_coils", 0),
        ("read_coils", 0),
        ("read_discrete_inputs", 48),
    ]
