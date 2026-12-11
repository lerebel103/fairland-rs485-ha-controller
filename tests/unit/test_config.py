"""Tests for config loading, validation, and updates."""

import logging
import tempfile
from pathlib import Path
from threading import Thread

import pytest
import yaml

from app.config import Config, ConfigError, ConfigUpdater, Framing, Persistence, load_config, merge_config_update


@pytest.fixture
def temp_config_file():
    """Create a temporary config file for testing."""
    with tempfile.NamedTemporaryFile(mode="w", suffix=".yaml", delete=False) as f:
        config_path = f.name
    yield config_path
    Path(config_path).unlink(missing_ok=True)


@pytest.fixture
def valid_config_dict():
    """Standard valid config dictionary."""
    return {
        "broker": {"host": "192.168.1.10", "port": 1883, "username": "user", "password": "pass"},
        "modbus": {"mode": "tcp", "host": "192.168.1.40", "port": 502, "unit_id": 1, "framing": "auto"},
        "board": {"profile": "mwh366"},
        "control": {"poll_interval_s": 10, "heating_target_c": 28, "cooling_target_c": 20},
    }


def test_load_config_file_not_found():
    """Test that FileNotFoundError is raised for missing config."""
    with pytest.raises(FileNotFoundError):
        load_config("/nonexistent/path/config.yaml")


def test_load_config_missing_broker_host(temp_config_file):
    """Test that ConfigError is raised for missing broker host."""
    config = {"modbus": {"mode": "tcp", "host": "1.2.3.4"}}
    with open(temp_config_file, "w") as f:
        yaml.dump(config, f)

    with pytest.raises(ConfigError, match="broker.host"):
        load_config(temp_config_file)


def test_load_config_missing_gateway_host(temp_config_file):
    """Test that ConfigError is raised for missing modbus host in tcp mode."""
    config = {"broker": {"host": "1.2.3.4"}}
    with open(temp_config_file, "w") as f:
        yaml.dump(config, f)

    with pytest.raises(ConfigError, match="modbus.host"):
        load_config(temp_config_file)


def test_load_config_malformed_yaml(temp_config_file):
    """Test that ConfigError is raised for malformed YAML."""
    with open(temp_config_file, "w") as f:
        f.write("invalid: yaml: [content:\n  - broken")

    with pytest.raises(ConfigError, match="Invalid YAML"):
        load_config(temp_config_file)


def test_load_config_invalid_broker_port(temp_config_file):
    """Test that ConfigError is raised for invalid broker port."""
    config = {
        "broker": {"host": "1.2.3.4", "port": 999999},
        "modbus": {"mode": "tcp", "host": "2.3.4.5"},
    }
    with open(temp_config_file, "w") as f:
        yaml.dump(config, f)

    with pytest.raises(ConfigError, match="broker.port"):
        load_config(temp_config_file)


def test_load_config_invalid_gateway_port(temp_config_file):
    """Test that ConfigError is raised for invalid modbus port."""
    config = {
        "broker": {"host": "1.2.3.4"},
        "modbus": {"mode": "tcp", "host": "2.3.4.5", "port": 0},
    }
    with open(temp_config_file, "w") as f:
        yaml.dump(config, f)

    with pytest.raises(ConfigError, match="modbus.port"):
        load_config(temp_config_file)


def test_load_config_invalid_profile(temp_config_file):
    """Test that ConfigError is raised for unknown board profile."""
    config = {
        "broker": {"host": "1.2.3.4"},
        "modbus": {"mode": "tcp", "host": "2.3.4.5"},
        "board": {"profile": "unknown_board"},
    }
    with open(temp_config_file, "w") as f:
        yaml.dump(config, f)

    with pytest.raises(ConfigError, match="unknown board"):
        load_config(temp_config_file)


def test_load_config_invalid_framing(temp_config_file):
    """Test that ConfigError is raised for invalid framing."""
    config = {
        "broker": {"host": "1.2.3.4"},
        "modbus": {"mode": "tcp", "host": "2.3.4.5", "framing": "invalid_framing"},
    }
    with open(temp_config_file, "w") as f:
        yaml.dump(config, f)

    with pytest.raises(ConfigError, match="framing"):
        load_config(temp_config_file)


def test_load_config_invalid_poll_interval(temp_config_file):
    """Test that ConfigError is raised for invalid poll interval."""
    config = {
        "broker": {"host": "1.2.3.4"},
        "modbus": {"mode": "tcp", "host": "2.3.4.5"},
        "control": {"poll_interval_s": 0},
    }
    with open(temp_config_file, "w") as f:
        yaml.dump(config, f)

    with pytest.raises(ConfigError, match="poll_interval_s"):
        load_config(temp_config_file)


def test_load_config_defaults(temp_config_file):
    """Test that all defaults are present when omitted from file."""
    config = {
        "broker": {"host": "1.2.3.4"},
        "modbus": {"host": "2.3.4.5"},
    }
    with open(temp_config_file, "w") as f:
        yaml.dump(config, f)

    result = load_config(temp_config_file)

    assert result.broker.port == 1883
    assert result.modbus.port == 502
    assert result.modbus.unit_id == 1
    assert result.modbus.framing == Framing.AUTO
    assert result.board_profile_key == "mwh366"
    assert result.control.poll_interval_s == 5


def test_load_config_valid(temp_config_file, valid_config_dict):
    """Test that a valid config loads correctly."""
    with open(temp_config_file, "w") as f:
        yaml.dump(valid_config_dict, f)

    result = load_config(temp_config_file)

    assert result.broker.host == "192.168.1.10"
    assert result.broker.port == 1883
    assert result.broker.username == "user"
    assert result.broker.password == "pass"
    assert result.modbus.host == "192.168.1.40"
    assert result.modbus.port == 502
    assert result.modbus.unit_id == 1
    assert result.board_profile_key == "mwh366"
    assert result.control.poll_interval_s == 10


def test_config_is_frozen(temp_config_file, valid_config_dict):
    """Test that Config object is frozen and immutable."""
    with open(temp_config_file, "w") as f:
        yaml.dump(valid_config_dict, f)

    config = load_config(temp_config_file)

    with pytest.raises(Exception):  # dataclass FrozenInstanceError
        config.broker.port = 1884  # type: ignore


def test_config_equality(temp_config_file, valid_config_dict):
    """Test that two Config objects with same values are equal."""
    with open(temp_config_file, "w") as f:
        yaml.dump(valid_config_dict, f)

    config1 = load_config(temp_config_file)
    config2 = load_config(temp_config_file)

    assert config1 == config2


def test_config_deep_copy_independence():
    """Test that config copies are independent."""
    import copy

    from app.config import BrokerConfig, ControlConfig, ModbusConfig

    broker = BrokerConfig(host="1.2.3.4", port=1883, username=None, password=None)
    gateway = ModbusConfig(mode="tcp", host="2.3.4.5", port=502, unit_id=1, framing="auto")
    control = ControlConfig(poll_interval_s=10, heating_target_c=28, cooling_target_c=20)
    config1 = Config(broker=broker, modbus=gateway, board_profile_key="mwh366", control=control)

    config2 = copy.deepcopy(config1)

    assert config1 == config2
    assert config1 is not config2


def test_merge_config_update_single_field(temp_config_file, valid_config_dict):
    """Test updating a single field."""
    with open(temp_config_file, "w") as f:
        yaml.dump(valid_config_dict, f)

    old_config = load_config(temp_config_file)
    update_dict = {"poll_interval_s": 15}

    new_config = merge_config_update(old_config, update_dict)

    assert new_config.control.poll_interval_s == 15
    assert new_config.control.heating_target_c == old_config.control.heating_target_c
    assert new_config.broker.host == old_config.broker.host


def test_merge_config_update_multiple_fields(temp_config_file, valid_config_dict):
    """Test updating multiple fields."""
    with open(temp_config_file, "w") as f:
        yaml.dump(valid_config_dict, f)

    old_config = load_config(temp_config_file)
    update_dict = {"poll_interval_s": 20, "heating_target_c": 30}

    new_config = merge_config_update(old_config, update_dict)

    assert new_config.control.poll_interval_s == 20
    assert new_config.control.heating_target_c == 30
    assert new_config.broker.host == old_config.broker.host


def test_merge_config_update_invalid_field(temp_config_file, valid_config_dict):
    """Test that invalid field value is rejected."""
    with open(temp_config_file, "w") as f:
        yaml.dump(valid_config_dict, f)

    old_config = load_config(temp_config_file)
    update_dict = {"poll_interval_s": -5}

    with pytest.raises(ConfigError):
        merge_config_update(old_config, update_dict)


def test_merge_config_update_retains_unspecified_fields(temp_config_file, valid_config_dict):
    """Test that unspecified fields retain old values."""
    with open(temp_config_file, "w") as f:
        yaml.dump(valid_config_dict, f)

    old_config = load_config(temp_config_file)
    update_dict = {"cooling_target_c": 18}

    new_config = merge_config_update(old_config, update_dict)

    assert new_config.control.cooling_target_c == 18
    assert new_config.control.poll_interval_s == old_config.control.poll_interval_s
    assert new_config.control.heating_target_c == old_config.control.heating_target_c


def test_persistence_queue_save_single_write(temp_config_file, valid_config_dict):
    """Test that a single queue_save results in one write."""
    with open(temp_config_file, "w") as f:
        yaml.dump(valid_config_dict, f)

    config = load_config(temp_config_file)
    new_config = merge_config_update(config, {"poll_interval_s": 20})

    persistence = Persistence(temp_config_file, debounce_delay_s=0.1)
    persistence.queue_save(new_config)

    import time

    time.sleep(0.2)

    with open(temp_config_file) as f:
        saved = yaml.safe_load(f)

    assert saved["control"]["poll_interval_s"] == 20


def test_persistence_multiple_calls_restart_timer(temp_config_file, valid_config_dict):
    """Test that multiple queue_save calls within window restart the timer."""
    with open(temp_config_file, "w") as f:
        yaml.dump(valid_config_dict, f)

    config = load_config(temp_config_file)

    persistence = Persistence(temp_config_file, debounce_delay_s=0.2)

    import time

    new_config1 = merge_config_update(config, {"poll_interval_s": 20})
    persistence.queue_save(new_config1)
    time.sleep(0.1)

    new_config2 = merge_config_update(config, {"poll_interval_s": 25})
    persistence.queue_save(new_config2)
    time.sleep(0.1)

    # Should not have written yet (timer was restarted)
    with open(temp_config_file) as f:
        saved = yaml.safe_load(f)
    assert saved["control"]["poll_interval_s"] == 10

    # Wait for final write
    time.sleep(0.3)

    with open(temp_config_file) as f:
        saved = yaml.safe_load(f)
    assert saved["control"]["poll_interval_s"] == 25


def test_persistence_write_failure_logs_warning(temp_config_file, valid_config_dict, caplog):
    """Test that write failures are logged but don't raise."""
    with open(temp_config_file, "w") as f:
        yaml.dump(valid_config_dict, f)

    config = load_config(temp_config_file)
    new_config = merge_config_update(config, {"poll_interval_s": 20})

    persistence = Persistence(temp_config_file, debounce_delay_s=0.05)

    # Make config file read-only to cause write failure
    Path(temp_config_file).chmod(0o444)

    persistence.queue_save(new_config)

    import time

    time.sleep(0.2)

    # Restore permissions for cleanup
    Path(temp_config_file).chmod(0o644)

    assert any("Failed to persist config" in record.message for record in caplog.records)


def test_persistence_yaml_output_valid(temp_config_file, valid_config_dict):
    """Test that written YAML is valid."""
    with open(temp_config_file, "w") as f:
        yaml.dump(valid_config_dict, f)

    config = load_config(temp_config_file)
    new_config = merge_config_update(config, {"heating_target_c": 32})

    persistence = Persistence(temp_config_file, debounce_delay_s=0.05)
    persistence.queue_save(new_config)

    import time

    time.sleep(0.2)

    # Should parse without error
    with open(temp_config_file) as f:
        saved = yaml.safe_load(f)
    assert isinstance(saved, dict)
    assert saved["control"]["heating_target_c"] == 32


def test_config_updater_register_callback():
    """Test registering callbacks."""
    updater = ConfigUpdater()

    callback_called = []

    def callback(old_cfg, new_cfg):
        callback_called.append((old_cfg, new_cfg))

    updater.register_callback(callback)

    assert len(callback_called) == 0


def test_config_updater_invoke_callbacks():
    """Test that callbacks are invoked on update."""
    from app.config import BrokerConfig, ControlConfig, ModbusConfig

    updater = ConfigUpdater()

    callback_called = []

    def callback(old_cfg, new_cfg):
        callback_called.append((old_cfg, new_cfg))

    updater.register_callback(callback)

    broker = BrokerConfig(host="1.2.3.4", port=1883, username=None, password=None)
    gateway = ModbusConfig(mode="tcp", host="2.3.4.5", port=502, unit_id=1, framing="auto")
    control = ControlConfig(poll_interval_s=10, heating_target_c=28, cooling_target_c=20)
    config1 = Config(broker=broker, modbus=gateway, board_profile_key="mwh366", control=control)

    control2 = ControlConfig(poll_interval_s=15, heating_target_c=28, cooling_target_c=20)
    config2 = Config(broker=broker, modbus=gateway, board_profile_key="mwh366", control=control2)

    updater.update_config(config1)
    updater.update_config(config2)

    assert len(callback_called) == 1
    old, new = callback_called[0]
    assert old.control.poll_interval_s == 10
    assert new.control.poll_interval_s == 15


def test_config_updater_callbacks_receive_correct_values():
    """Test that callbacks receive correct old and new values."""
    from app.config import BrokerConfig, ControlConfig, ModbusConfig

    updater = ConfigUpdater()

    received = []

    def callback(old_cfg, new_cfg):
        received.append(
            {
                "old_interval": old_cfg.control.poll_interval_s,
                "new_interval": new_cfg.control.poll_interval_s,
            }
        )

    updater.register_callback(callback)

    broker = BrokerConfig(host="1.2.3.4", port=1883, username=None, password=None)
    gateway = ModbusConfig(mode="tcp", host="2.3.4.5", port=502, unit_id=1, framing="auto")

    control1 = ControlConfig(poll_interval_s=10, heating_target_c=28, cooling_target_c=20)
    config1 = Config(broker=broker, modbus=gateway, board_profile_key="mwh366", control=control1)
    updater.update_config(config1)

    control2 = ControlConfig(poll_interval_s=20, heating_target_c=28, cooling_target_c=20)
    config2 = Config(broker=broker, modbus=gateway, board_profile_key="mwh366", control=control2)
    updater.update_config(config2)

    assert len(received) == 1
    assert received[0]["old_interval"] == 10
    assert received[0]["new_interval"] == 20


def test_config_updater_all_callbacks_invoked():
    """Test that all registered callbacks are invoked."""
    from app.config import BrokerConfig, ControlConfig, ModbusConfig

    updater = ConfigUpdater()

    calls = {"cb1": 0, "cb2": 0, "cb3": 0}

    def callback1(old_cfg, new_cfg):
        calls["cb1"] += 1

    def callback2(old_cfg, new_cfg):
        calls["cb2"] += 1

    def callback3(old_cfg, new_cfg):
        calls["cb3"] += 1

    updater.register_callback(callback1)
    updater.register_callback(callback2)
    updater.register_callback(callback3)

    broker = BrokerConfig(host="1.2.3.4", port=1883, username=None, password=None)
    gateway = ModbusConfig(mode="tcp", host="2.3.4.5", port=502, unit_id=1, framing="auto")
    control1 = ControlConfig(poll_interval_s=10, heating_target_c=28, cooling_target_c=20)
    config1 = Config(broker=broker, modbus=gateway, board_profile_key="mwh366", control=control1)
    updater.update_config(config1)

    control2 = ControlConfig(poll_interval_s=20, heating_target_c=28, cooling_target_c=20)
    config2 = Config(broker=broker, modbus=gateway, board_profile_key="mwh366", control=control2)
    updater.update_config(config2)

    assert calls["cb1"] == 1
    assert calls["cb2"] == 1
    assert calls["cb3"] == 1


def test_config_updater_concurrent_updates_serialized():
    """Test that concurrent updates are serialized."""
    from app.config import BrokerConfig, ControlConfig, ModbusConfig

    updater = ConfigUpdater()

    update_order = []

    def callback(old_cfg, new_cfg):
        update_order.append(new_cfg.control.poll_interval_s)

    updater.register_callback(callback)

    broker = BrokerConfig(host="1.2.3.4", port=1883, username=None, password=None)
    gateway = ModbusConfig(mode="tcp", host="2.3.4.5", port=502, unit_id=1, framing="auto")

    def update_thread(interval):
        control = ControlConfig(poll_interval_s=interval, heating_target_c=28, cooling_target_c=20)
        config = Config(broker=broker, modbus=gateway, board_profile_key="mwh366", control=control)
        updater.update_config(config)

    base_control = ControlConfig(poll_interval_s=10, heating_target_c=28, cooling_target_c=20)
    base_config = Config(broker=broker, modbus=gateway, board_profile_key="mwh366", control=base_control)
    updater.update_config(base_config)

    threads = [Thread(target=update_thread, args=(i,)) for i in [15, 20, 25]]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    assert len(update_order) == 3


def test_load_config_temperature_out_of_range(temp_config_file):
    """Test that temperature out of range is rejected (A5)."""
    # MWH366 board has valid range, testing with out-of-range value
    config = {
        "broker": {"host": "1.2.3.4"},
        "modbus": {"host": "5.6.7.8"},
        "board": {"profile": "mwh366"},
        "control": {"heating_target_c": 100},  # Out of range for MWH366
    }
    with open(temp_config_file, "w") as f:
        yaml.dump(config, f)

    with pytest.raises(ConfigError, match="heating_target_c"):
        load_config(temp_config_file)


def test_merge_config_update_rejects_static_field():
    """Test that static fields like 'board' are rejected in updates (A17, R16)."""
    from app.config import BrokerConfig, ControlConfig, ModbusConfig

    broker = BrokerConfig(host="1.2.3.4", port=1883, username=None, password=None)
    gateway = ModbusConfig(mode="tcp", host="2.3.4.5", port=502, unit_id=1, framing="auto")
    control = ControlConfig(poll_interval_s=10, heating_target_c=28, cooling_target_c=20)
    config = Config(broker=broker, modbus=gateway, board_profile_key="mwh366", control=control)

    # Attempt to update static 'profile' field
    with pytest.raises(ConfigError, match="static"):
        merge_config_update(config, {"profile": "mwh298"})

    # Attempt to update static 'host' field (ambiguous - should still be rejected)
    with pytest.raises(ConfigError, match="static"):
        merge_config_update(config, {"host": "5.6.7.8"})

    # Attempt to update static gateway settings
    with pytest.raises(ConfigError, match="static"):
        merge_config_update(config, {"unit_id": 2})


def test_config_updater_callback_exception_isolation():
    """Test that callback exceptions are caught and don't prevent other callbacks (R14)."""
    from app.config import BrokerConfig, ControlConfig, ModbusConfig

    updater = ConfigUpdater()

    callback_results = {"cb1": False, "cb2": False, "cb3": False}

    def callback1(old_cfg, new_cfg):
        callback_results["cb1"] = True

    def callback2(old_cfg, new_cfg):
        # Raise exception
        raise ValueError("Callback 2 error")

    def callback3(old_cfg, new_cfg):
        callback_results["cb3"] = True

    updater.register_callback(callback1)
    updater.register_callback(callback2)
    updater.register_callback(callback3)

    broker = BrokerConfig(host="1.2.3.4", port=1883, username=None, password=None)
    gateway = ModbusConfig(mode="tcp", host="2.3.4.5", port=502, unit_id=1, framing="auto")
    control1 = ControlConfig(poll_interval_s=10, heating_target_c=28, cooling_target_c=20)
    config1 = Config(broker=broker, modbus=gateway, board_profile_key="mwh366", control=control1)
    updater.update_config(config1)

    control2 = ControlConfig(poll_interval_s=20, heating_target_c=28, cooling_target_c=20)
    config2 = Config(broker=broker, modbus=gateway, board_profile_key="mwh366", control=control2)

    # Update should not raise despite callback2 raising
    result = updater.update_config(config2)
    assert result is True

    # All callbacks should have been invoked (cb2 error was caught and logged)
    assert callback_results["cb1"] is True
    assert callback_results["cb3"] is True


def test_merge_config_update_temperature_validation():
    """Test that temperature values are validated in updates."""
    from app.config import BrokerConfig, ControlConfig, ModbusConfig

    broker = BrokerConfig(host="1.2.3.4", port=1883, username=None, password=None)
    gateway = ModbusConfig(mode="tcp", host="2.3.4.5", port=502, unit_id=1, framing="auto")
    control = ControlConfig(poll_interval_s=10, heating_target_c=28, cooling_target_c=20)
    config = Config(broker=broker, modbus=gateway, board_profile_key="mwh366", control=control)

    # Attempt to set temperature out of range
    with pytest.raises(ConfigError, match="heating_target_c"):
        merge_config_update(config, {"heating_target_c": 100})


def test_config_updater_set_initial_config():
    """Test ConfigUpdater can be initialized and set initial config."""
    from app.config import BrokerConfig, ControlConfig, ModbusConfig

    updater = ConfigUpdater()
    assert updater.get_config() is None

    broker = BrokerConfig(host="1.2.3.4", port=1883, username=None, password=None)
    gateway = ModbusConfig(mode="tcp", host="2.3.4.5", port=502, unit_id=1, framing="auto")
    control = ControlConfig(poll_interval_s=10, heating_target_c=28, cooling_target_c=20)
    config = Config(broker=broker, modbus=gateway, board_profile_key="mwh366", control=control)

    result = updater.update_config(config)
    assert result is True
    assert updater.get_config() is config


# ---- legacy section, timeout, merge ---------------------------------


def write(path, data):
    with open(path, "w") as f:
        yaml.dump(data, f)


def test_legacy_gateway_section_is_read_unchanged(temp_config_file):
    """An existing config with `gateway:` loads as TCP, with its old port default and no restoration."""
    write(
        temp_config_file,
        {"broker": {"host": "b"}, "gateway": {"host": "gw.local", "framing": "RTU_OVER_TCP", "unit_id": 3}},
    )
    config = load_config(temp_config_file)
    assert (config.modbus.mode, config.modbus.host, config.modbus.port) == ("tcp", "gw.local", 4196)
    assert config.modbus.unit_id == 3 and config.modbus.framing == "RTU_OVER_TCP"


def test_legacy_gateway_errors_name_the_gateway_section(temp_config_file):
    write(temp_config_file, {"broker": {"host": "b"}, "gateway": {"port": 4196}})
    with pytest.raises(ConfigError, match=r"gateway\.host"):
        load_config(temp_config_file)


def test_modbus_section_wins_over_a_leftover_gateway_section(temp_config_file, valid_config_dict):
    valid_config_dict["gateway"] = {"host": "old"}
    write(temp_config_file, valid_config_dict)
    assert load_config(temp_config_file).modbus.host == "192.168.1.40"


def test_example_config_loads_unchanged():
    config = load_config("config.yaml.example")
    assert config.modbus.mode == "tcp" and config.modbus.framing == "auto"


def test_tcp_timeout_is_honoured(temp_config_file, valid_config_dict):
    valid_config_dict["modbus"]["timeout"] = 30
    write(temp_config_file, valid_config_dict)
    assert load_config(temp_config_file).modbus.timeout == 30.0


@pytest.mark.parametrize("bad", [0, -1, float("nan"), float("inf"), None, [3], True, "soon", "nan"])
def test_timeout_must_be_a_finite_number_above_zero(temp_config_file, valid_config_dict, bad):
    valid_config_dict["modbus"]["timeout"] = bad
    write(temp_config_file, valid_config_dict)
    with pytest.raises(ConfigError, match="timeout"):
        load_config(temp_config_file)


def test_numeric_string_timeout_is_accepted(temp_config_file, valid_config_dict):
    valid_config_dict["modbus"]["timeout"] = "2.5"
    write(temp_config_file, valid_config_dict)
    assert load_config(temp_config_file).modbus.timeout == 2.5


def serial_config(tmp_path, **extra):
    device = tmp_path / "ttyUSB0"
    device.touch()
    return {
        "broker": {"host": "b"},
        "modbus": {"mode": "serial", "serial_port": str(device), "baudrate": 19200, "parity": "E", **extra},
    }


def test_merge_keeps_every_serial_field(tmp_path, temp_config_file):
    write(temp_config_file, serial_config(tmp_path, timeout=7, stopbits=2))
    old = load_config(temp_config_file)
    new = merge_config_update(old, {"poll_interval_s": 20})
    assert new.control.poll_interval_s == 20
    assert new.modbus == old.modbus


# --- Poll interval: integer 1 to 30 seconds, default 5 (config-and-state P1) ---


@pytest.mark.parametrize("bad", [0, 31, -1, 0.5, 10.0, True, "abc", "0.5", "31", None])
def test_poll_interval_must_be_an_integer_from_1_to_30(temp_config_file, valid_config_dict, bad):
    valid_config_dict["control"]["poll_interval_s"] = bad
    with open(temp_config_file, "w") as f:
        yaml.dump(valid_config_dict, f)
    with pytest.raises(ConfigError, match="poll_interval_s"):
        load_config(temp_config_file)


@pytest.mark.parametrize(("raw", "expected"), [(1, 1), (30, 30), ("7", 7)])
def test_poll_interval_accepts_the_range_limits_and_integer_strings(temp_config_file, valid_config_dict, raw, expected):
    valid_config_dict["control"]["poll_interval_s"] = raw
    with open(temp_config_file, "w") as f:
        yaml.dump(valid_config_dict, f)
    assert load_config(temp_config_file).control.poll_interval_s == expected


def test_runtime_poll_interval_update_outside_the_range_is_rejected(temp_config_file, valid_config_dict):
    with open(temp_config_file, "w") as f:
        yaml.dump(valid_config_dict, f)
    old = load_config(temp_config_file)
    for bad in (0, 31, 2.5, True):
        with pytest.raises(ConfigError, match="poll_interval_s"):
            merge_config_update(old, {"poll_interval_s": bad})


# --- Gateway host and port are runtime-updatable and persisted (modbus-connection R5) ---


def test_merge_updates_gateway_host_and_port_in_tcp_mode(temp_config_file, valid_config_dict):
    valid_config_dict["modbus"].update(timeout=7.0, framing="RTU_OVER_TCP", unit_id=3)
    with open(temp_config_file, "w") as f:
        yaml.dump(valid_config_dict, f)
    old = load_config(temp_config_file)
    new = merge_config_update(old, {"gateway_host": "gw.local", "gateway_port": 4196})
    assert (new.modbus.host, new.modbus.port) == ("gw.local", 4196)
    assert (new.modbus.timeout, new.modbus.framing, new.modbus.unit_id) == (7.0, "RTU_OVER_TCP", 3)
    assert new.control == old.control


@pytest.mark.parametrize(
    "update", [{"gateway_host": ""}, {"gateway_host": 5}, {"gateway_port": 0}, {"gateway_port": 70000}]
)
def test_merge_rejects_an_invalid_gateway_address(temp_config_file, valid_config_dict, update):
    with open(temp_config_file, "w") as f:
        yaml.dump(valid_config_dict, f)
    old = load_config(temp_config_file)
    with pytest.raises(ConfigError):
        merge_config_update(old, update)


def test_merge_rejects_gateway_updates_in_serial_mode(tmp_path, valid_config_dict):
    device = tmp_path / "ttyUSB0"
    device.touch()
    valid_config_dict["modbus"] = {"mode": "serial", "serial_port": str(device)}
    path = tmp_path / "config.yaml"
    path.write_text(yaml.dump(valid_config_dict))
    old = load_config(str(path))
    for key, value in (("gateway_host", "gw.local"), ("gateway_port", 4196)):
        with pytest.raises(ConfigError, match=key):
            merge_config_update(old, {key: value})


def test_persistence_writes_the_gateway_address_to_the_modbus_section(temp_config_file, valid_config_dict):
    with open(temp_config_file, "w") as f:
        yaml.dump(valid_config_dict, f)
    new = merge_config_update(load_config(temp_config_file), {"gateway_host": "gw.local", "gateway_port": 4196})
    persistence = Persistence(temp_config_file, debounce_delay_s=0.0)
    persistence._pending_config = new
    persistence._do_save()
    saved = yaml.safe_load(Path(temp_config_file).read_text())
    assert saved["modbus"]["host"] == "gw.local"
    assert saved["modbus"]["port"] == 4196
    assert saved["modbus"]["unit_id"] == 1
    assert load_config(temp_config_file).modbus.host == "gw.local"


def test_persistence_keeps_a_legacy_gateway_section(temp_config_file):
    legacy = {"broker": {"host": "1.2.3.4"}, "gateway": {"host": "2.3.4.5"}}
    with open(temp_config_file, "w") as f:
        yaml.dump(legacy, f)
    new = merge_config_update(load_config(temp_config_file), {"gateway_host": "gw.local"})
    persistence = Persistence(temp_config_file, debounce_delay_s=0.0)
    persistence._pending_config = new
    persistence._do_save()
    saved = yaml.safe_load(Path(temp_config_file).read_text())
    assert "modbus" not in saved
    assert saved["gateway"]["host"] == "gw.local"
    reloaded = load_config(temp_config_file)
    assert (reloaded.modbus.host, reloaded.modbus.port) == ("gw.local", 4196)


# --- device_id and flushing a pending save -----------------------------------------------------------


def test_device_id_defaults_and_is_kept_across_updates(temp_config_file, valid_config_dict):
    with open(temp_config_file, "w") as f:
        yaml.dump(valid_config_dict, f)
    config = load_config(temp_config_file)
    assert config.device_id == "pool_heat_pump"
    valid_config_dict["device_id"] = "pool_2"
    with open(temp_config_file, "w") as f:
        yaml.dump(valid_config_dict, f)
    config = load_config(temp_config_file)
    assert config.device_id == "pool_2"
    assert merge_config_update(config, {"poll_interval_s": 7}).device_id == "pool_2"


@pytest.mark.parametrize("bad", ["", "Pool", "pool heat", "a" * 33, 5, None])
def test_device_id_must_be_a_short_lowercase_slug(temp_config_file, valid_config_dict, bad):
    valid_config_dict["device_id"] = bad
    with open(temp_config_file, "w") as f:
        yaml.dump(valid_config_dict, f)
    with pytest.raises(ConfigError, match="device_id"):
        load_config(temp_config_file)


def test_flush_writes_a_pending_save_at_once(temp_config_file, valid_config_dict):
    with open(temp_config_file, "w") as f:
        yaml.dump(valid_config_dict, f)
    new = merge_config_update(load_config(temp_config_file), {"poll_interval_s": 3})
    persistence = Persistence(temp_config_file, debounce_delay_s=60.0)
    persistence.queue_save(new)
    persistence.flush()
    assert load_config(temp_config_file).control.poll_interval_s == 3
    persistence.flush()  # nothing pending: harmless


# --- saves are serialised, and failures are throttled ------------------------------------------------


def test_flush_waits_for_a_save_that_is_already_writing(temp_config_file, valid_config_dict, monkeypatch):
    import threading

    with open(temp_config_file, "w") as f:
        yaml.dump(valid_config_dict, f)
    new = merge_config_update(load_config(temp_config_file), {"poll_interval_s": 4})
    persistence = Persistence(temp_config_file, debounce_delay_s=60.0)
    writing, release = threading.Event(), threading.Event()
    real_dump = yaml.dump

    def slow_dump(*args, **kwargs):
        writing.set()
        release.wait(5)
        return real_dump(*args, **kwargs)

    monkeypatch.setattr("app.config.yaml.dump", slow_dump)
    persistence.queue_save(new)
    timer_save = threading.Thread(target=persistence._do_save)  # what the debounce timer runs
    timer_save.start()
    assert writing.wait(5)
    flushed = threading.Event()
    flusher = threading.Thread(target=lambda: (persistence.flush(), flushed.set()))
    flusher.start()
    assert not flushed.wait(0.3), "flush returned while a save was still writing"
    release.set()
    assert flushed.wait(5)
    timer_save.join()
    assert load_config(temp_config_file).control.poll_interval_s == 4


def test_repeated_save_failures_log_one_line_and_one_recovery(tmp_path, valid_config_dict, caplog):
    path = tmp_path / "missing-dir" / "config.yaml"  # unwritable: the directory does not exist
    config = merge_config_update(load_config(_write(tmp_path, valid_config_dict)), {"poll_interval_s": 6})
    persistence = Persistence(str(path), debounce_delay_s=0.0)
    with caplog.at_level(logging.WARNING, logger="app.config"):
        for _ in range(200):
            persistence._pending_config = config
            persistence._do_save()
    assert len([r for r in caplog.records if "Failed to persist" in r.getMessage()]) == 1


def _write(tmp_path, data):
    path = tmp_path / "c.yaml"
    path.write_text(yaml.dump(data))
    return str(path)


# ---- timeout and retries options (modbus-connection R4, R8) ---------------------------------------


def test_timeout_and_retries_default_to_half_a_second_and_two(temp_config_file, valid_config_dict):
    """R4.3, R8.1"""
    valid_config_dict["modbus"].pop("timeout", None)
    valid_config_dict["modbus"].pop("retries", None)
    write(temp_config_file, valid_config_dict)
    modbus = load_config(temp_config_file).modbus
    assert (modbus.timeout, modbus.retries) == (0.5, 2)


def test_a_legacy_gateway_only_file_gets_the_same_defaults(temp_config_file):
    """R8.4"""
    write(temp_config_file, {"broker": {"host": "b"}, "gateway": {"host": "gw.local"}})
    modbus = load_config(temp_config_file).modbus
    assert (modbus.timeout, modbus.retries) == (0.5, 2)


def test_a_legacy_gateway_section_can_set_both(temp_config_file):
    """R8.4"""
    write(temp_config_file, {"broker": {"host": "b"}, "gateway": {"host": "gw.local", "timeout": 1.5, "retries": 4}})
    modbus = load_config(temp_config_file).modbus
    assert (modbus.timeout, modbus.retries) == (1.5, 4)


@pytest.mark.parametrize("value", [0.2, 30])
def test_the_timeout_limits_are_accepted(temp_config_file, valid_config_dict, value):
    """R4.1, R4.4"""
    valid_config_dict["modbus"]["timeout"] = value
    write(temp_config_file, valid_config_dict)
    assert load_config(temp_config_file).modbus.timeout == float(value)


@pytest.mark.parametrize("bad", [0, 0.1, 31, -1, float("nan"), float("inf"), "abc", True])
def test_a_timeout_outside_0_2_to_30_is_refused(temp_config_file, valid_config_dict, bad):
    """R4.2"""
    valid_config_dict["modbus"]["timeout"] = bad
    write(temp_config_file, valid_config_dict)
    with pytest.raises(ConfigError, match="timeout"):
        load_config(temp_config_file)


@pytest.mark.parametrize(("raw", "expected"), [(0, 0), (5, 5), ("3", 3), (2, 2)])
def test_retries_accepts_0_to_5_and_integer_strings(temp_config_file, valid_config_dict, raw, expected):
    """R8.2"""
    valid_config_dict["modbus"]["retries"] = raw
    write(temp_config_file, valid_config_dict)
    assert load_config(temp_config_file).modbus.retries == expected


@pytest.mark.parametrize("bad", [-1, 6, 1.5, True, "x", "1.5", None, [1]])
def test_retries_outside_0_to_5_or_not_an_integer_is_refused(temp_config_file, valid_config_dict, bad):
    """R8.3"""
    valid_config_dict["modbus"]["retries"] = bad
    write(temp_config_file, valid_config_dict)
    with pytest.raises(ConfigError, match="retries"):
        load_config(temp_config_file)


def test_the_example_config_documents_both_options_and_loads():
    """R8.5"""
    text = Path("config.yaml.example").read_text()
    assert "timeout: 0.5" in text and "retries: 2" in text and "0.2 to 30" in text and "0 to 5" in text
    modbus = load_config("config.yaml.example").modbus
    assert (modbus.timeout, modbus.retries) == (0.5, 2)


# ---- runtime update and persistence of timeout and retries (modbus-connection R5, config-and-state 5.6) --


def _serial_old(tmp_path, temp_config_file):
    write(temp_config_file, serial_config(tmp_path, timeout=7, stopbits=2))
    return load_config(temp_config_file)


def test_merge_applies_a_timeout_and_retries_update_in_tcp_mode(temp_config_file, valid_config_dict):
    """R5.2, R5.4"""
    valid_config_dict["modbus"].update(framing="RTU_OVER_TCP", unit_id=3)
    write(temp_config_file, valid_config_dict)
    old = load_config(temp_config_file)
    new = merge_config_update(old, {"modbus_timeout": 1.5, "modbus_retries": 4})
    assert (new.modbus.timeout, new.modbus.retries) == (1.5, 4)
    assert (new.modbus.host, new.modbus.port, new.modbus.framing, new.modbus.unit_id) == (
        old.modbus.host,
        old.modbus.port,
        "RTU_OVER_TCP",
        3,
    )
    assert new.control == old.control and new.broker == old.broker


def test_merge_applies_a_timeout_and_retries_update_in_serial_mode(tmp_path, temp_config_file):
    """R5.1, R5.4"""
    old = _serial_old(tmp_path, temp_config_file)
    new = merge_config_update(old, {"modbus_timeout": 2.0, "modbus_retries": 0})
    assert (new.modbus.timeout, new.modbus.retries) == (2.0, 0)
    assert new.modbus.serial_port == old.modbus.serial_port and new.modbus.stopbits == 2
    assert new.modbus.baudrate == old.modbus.baudrate and new.modbus.parity == old.modbus.parity


def test_a_control_update_keeps_timeout_and_retries(temp_config_file, valid_config_dict):
    """R5.1"""
    valid_config_dict["modbus"].update(timeout=1.5, retries=4)
    write(temp_config_file, valid_config_dict)
    new = merge_config_update(load_config(temp_config_file), {"poll_interval_s": 20})
    assert (new.modbus.timeout, new.modbus.retries) == (1.5, 4)


@pytest.mark.parametrize(
    ("update", "field"),
    [
        ({"modbus_timeout": 0.1}, "timeout"),
        ({"modbus_timeout": 31}, "timeout"),
        ({"modbus_timeout": True}, "timeout"),
        ({"modbus_timeout": "x"}, "timeout"),
        ({"modbus_retries": 6}, "retries"),
        ({"modbus_retries": -1}, "retries"),
        ({"modbus_retries": 1.5}, "retries"),
        ({"modbus_retries": True}, "retries"),
    ],
)
def test_merge_rejects_an_invalid_timeout_or_retries(temp_config_file, valid_config_dict, update, field):
    write(temp_config_file, valid_config_dict)
    old = load_config(temp_config_file)
    with pytest.raises(ConfigError, match=field):
        merge_config_update(old, update)
    assert (old.modbus.timeout, old.modbus.retries) == (0.5, 2)


def test_merge_still_refuses_host_and_port_in_serial_mode(tmp_path, temp_config_file):
    """R5.3"""
    old = _serial_old(tmp_path, temp_config_file)
    for key, value in (("gateway_host", "gw.local"), ("gateway_port", 4196)):
        with pytest.raises(ConfigError, match=key):
            merge_config_update(old, {key: value, "modbus_retries": 1})


def _save(path, config):
    persistence = Persistence(path, debounce_delay_s=0.0)
    persistence._pending_config = config
    persistence._do_save()
    return yaml.safe_load(Path(path).read_text())


def test_persistence_writes_timeout_and_retries_to_the_modbus_section(temp_config_file, valid_config_dict):
    """CS5.6"""
    valid_config_dict["extra"] = {"keep": "me"}
    write(temp_config_file, valid_config_dict)
    new = merge_config_update(load_config(temp_config_file), {"modbus_timeout": 1.5, "modbus_retries": 4})
    saved = _save(temp_config_file, new)
    assert (saved["modbus"]["timeout"], saved["modbus"]["retries"]) == (1.5, 4)
    assert saved["modbus"]["host"] == "192.168.1.40" and saved["extra"] == {"keep": "me"}
    assert load_config(temp_config_file).modbus.retries == 4


def test_persistence_writes_both_into_a_legacy_gateway_section(temp_config_file):
    """CS5.6"""
    write(temp_config_file, {"broker": {"host": "b"}, "gateway": {"host": "gw.local", "unit_id": 3}})
    new = merge_config_update(load_config(temp_config_file), {"modbus_timeout": 2.5, "modbus_retries": 1})
    saved = _save(temp_config_file, new)
    assert "modbus" not in saved
    assert (saved["gateway"]["timeout"], saved["gateway"]["retries"], saved["gateway"]["unit_id"]) == (2.5, 1, 3)
    assert load_config(temp_config_file).modbus.timeout == 2.5


def test_persistence_in_serial_mode_writes_both_and_leaves_serial_fields(tmp_path, temp_config_file):
    """CS5.6"""
    old = _serial_old(tmp_path, temp_config_file)
    before = yaml.safe_load(Path(temp_config_file).read_text())["modbus"]
    saved = _save(temp_config_file, merge_config_update(old, {"modbus_timeout": 2.0, "modbus_retries": 3}))["modbus"]
    assert (saved["timeout"], saved["retries"]) == (2.0, 3)
    assert {k: v for k, v in saved.items() if k not in ("timeout", "retries")} == {
        k: v for k, v in before.items() if k not in ("timeout", "retries")
    }
    assert "host" not in saved and "port" not in saved
