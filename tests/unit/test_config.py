"""Tests for config loading, validation, and updates."""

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
    assert result.control.poll_interval_s == 10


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


# ---- review fixes: legacy section, restore default, timeout, merge ---------------------------------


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
    assert config.modbus.restore_unit_id is False


def test_legacy_gateway_errors_name_the_gateway_section(temp_config_file):
    write(temp_config_file, {"broker": {"host": "b"}, "gateway": {"port": 4196}})
    with pytest.raises(ConfigError, match=r"gateway\.host"):
        load_config(temp_config_file)


def test_modbus_section_wins_over_a_leftover_gateway_section(temp_config_file, valid_config_dict):
    valid_config_dict["gateway"] = {"host": "old"}
    write(temp_config_file, valid_config_dict)
    assert load_config(temp_config_file).modbus.host == "192.168.1.40"


def test_default_tcp_config_does_not_restore_the_unit_id(temp_config_file, valid_config_dict):
    write(temp_config_file, valid_config_dict)
    assert load_config(temp_config_file).modbus.restore_unit_id is False


def test_rtu_over_tcp_restores_the_unit_id_by_default(temp_config_file, valid_config_dict):
    valid_config_dict["modbus"]["framing"] = "RTU_OVER_TCP"
    write(temp_config_file, valid_config_dict)
    assert load_config(temp_config_file).modbus.restore_unit_id is True


@pytest.mark.parametrize("framing", ["auto", "TCP"])
def test_restoring_the_unit_id_without_rtu_over_tcp_is_rejected(temp_config_file, valid_config_dict, framing):
    valid_config_dict["modbus"].update(framing=framing, restore_unit_id=True)
    write(temp_config_file, valid_config_dict)
    with pytest.raises(ConfigError, match="restore_unit_id.*RTU_OVER_TCP"):
        load_config(temp_config_file)


def test_example_config_loads_unchanged():
    config = load_config("config.yaml.example")
    assert config.modbus.mode == "tcp" and config.modbus.restore_unit_id is False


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
    write(temp_config_file, serial_config(tmp_path, timeout=7, stopbits=2, restore_unit_id=False))
    old = load_config(temp_config_file)
    new = merge_config_update(old, {"poll_interval_s": 20})
    assert new.control.poll_interval_s == 20
    assert new.modbus == old.modbus


def test_merge_keeps_an_explicit_tcp_restore_false(temp_config_file, valid_config_dict):
    valid_config_dict["modbus"].update(framing="RTU_OVER_TCP", restore_unit_id=False, timeout=9)
    write(temp_config_file, valid_config_dict)
    old = load_config(temp_config_file)
    new = merge_config_update(old, {"heating_target_c": 30})
    assert new.modbus == old.modbus and new.modbus.restore_unit_id is False
