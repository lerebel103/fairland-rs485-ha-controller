"""Configuration loading and validation for the application."""

from __future__ import annotations

import logging
import math
import re
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from threading import Lock
from typing import Any

import yaml

from app.log_throttle import LogThrottle, safe_text
from app.modbus.boards import get_profile
from app.modbus.client import DEFAULT_RETRIES, DEFAULT_TIMEOUT_S, RETRIES_RANGE, TIMEOUT_RANGE_S

logger = logging.getLogger(__name__)


class ConfigError(Exception):
    """Raised when configuration loading or validation fails."""

    pass


class Framing:
    """Modbus framing types."""

    RTU_OVER_TCP = "RTU_OVER_TCP"
    TCP = "TCP"
    AUTO = "auto"
    VALID = frozenset({RTU_OVER_TCP, TCP, AUTO})


DEVICE_ID_DEFAULT = "pool_heat_pump"
_DEVICE_ID_RE = re.compile(r"[a-z0-9_]{1,32}")


@dataclass(frozen=True, slots=True)
class BrokerConfig:
    """MQTT broker configuration."""

    host: str
    port: int
    username: str | None
    password: str | None


@dataclass(frozen=True, slots=True)
class ModbusConfig:
    """Modbus connection configuration (TCP gateway or serial device)."""

    mode: str  # "tcp" or "serial"
    unit_id: int
    framing: str
    # TCP gateway fields
    host: str | None = None
    port: int | None = None
    # Serial device fields
    serial_port: str | None = None
    baudrate: int = 9600
    parity: str = "N"
    bytesize: int = 8
    stopbits: int = 1
    timeout: float = DEFAULT_TIMEOUT_S
    retries: int = DEFAULT_RETRIES


@dataclass(frozen=True, slots=True)
class ControlConfig:
    """Control setpoints and polling configuration."""

    poll_interval_s: int
    heating_target_c: float
    cooling_target_c: float


@dataclass(frozen=True, slots=True)
class Config:
    """Application configuration, frozen and validated at startup."""

    broker: BrokerConfig
    modbus: ModbusConfig
    board_profile_key: str
    control: ControlConfig
    device_id: str = DEVICE_ID_DEFAULT


def _validate_port(value: int, field_name: str) -> None:
    """Validate port number is in range 1-65535."""
    if not isinstance(value, int) or value < 1 or value > 65535:
        raise ConfigError(f"{field_name}: port must be an integer in range 1-65535, got {value}")


def _validate_framing(value: str, field_name: str) -> None:
    """Validate framing is a known value."""
    if value not in Framing.VALID:
        raise ConfigError(f"{field_name}: framing must be one of {Framing.VALID}, got {value}")


def _parse_timeout(value: Any, field_name: str) -> float:
    """Parse a timeout: a finite number of seconds from 0.2 to 30 (numeric strings are accepted)."""
    if isinstance(value, str):
        try:
            value = float(value)
        except ValueError as e:
            raise ConfigError(f"{field_name}: must be a number, got {value!r}") from e
    low, high = TIMEOUT_RANGE_S
    if (
        isinstance(value, bool)
        or not isinstance(value, (int, float))
        or not math.isfinite(value)
        or not low <= value <= high
    ):
        raise ConfigError(f"{field_name}: must be a number from 0.2 to 30 seconds, got {value!r}")
    return float(value)


def _parse_retries(value: Any, field_name: str) -> int:
    """Parse the read retries: an integer from 0 to 5 (integer strings are accepted)."""
    if isinstance(value, str):
        try:
            value = int(value)
        except ValueError as e:
            raise ConfigError(f"{field_name}: retries must be an integer, got {value!r}") from e
    low, high = RETRIES_RANGE
    if isinstance(value, bool) or not isinstance(value, int) or not low <= value <= high:
        raise ConfigError(f"{field_name}: retries must be an integer from {low} to {high}, got {value!r}")
    return value


POLL_INTERVAL_DEFAULT_S = 5
POLL_INTERVAL_RANGE_S = (1, 30)


def _parse_poll_interval(value: Any, field_name: str) -> int:
    """Parse the poll interval: an integer number of seconds from 1 to 30 (integer strings are accepted)."""
    if isinstance(value, str):
        try:
            value = int(value)
        except ValueError as e:
            raise ConfigError(f"{field_name}: poll interval must be an integer, got {value!r}") from e
    low, high = POLL_INTERVAL_RANGE_S
    if isinstance(value, bool) or not isinstance(value, int) or not low <= value <= high:
        raise ConfigError(f"{field_name}: poll interval must be an integer from {low} to {high} seconds, got {value!r}")
    return value


def _validate_temperature(value: float, field_name: str, board_key: str) -> None:
    """Validate temperature is within board's range."""
    if not isinstance(value, (int, float)):
        raise ConfigError(f"{field_name}: temperature must be a number, got {value}")

    # Map config field names to register keys
    field_to_register = {
        "heating_target_c": "target_temp_heating",
        "cooling_target_c": "target_temp_cooling",
    }

    register_key = field_to_register.get(field_name)
    if register_key is None:
        raise ConfigError(f"{field_name}: unknown temperature field")

    profile = get_profile(board_key)
    for register in profile.registers:
        if register.key == register_key and register.codec.value.startswith("temp"):
            raw_value = int(value * 2 + 60)
            if register.raw_min is None or register.raw_max is None:
                raise ConfigError(f"{field_name}: register has no raw range defined")
            if not (register.raw_min <= raw_value <= register.raw_max):
                raise ConfigError(
                    f"{field_name}: temperature {value}°C is outside range "
                    f"{(register.raw_min - 60) / 2}–{(register.raw_max - 60) / 2}°C"
                )
            return
    raise ConfigError(f"{field_name}: register not found for this board")


def load_config(path: str | None = None) -> Config:
    """Load and validate configuration from YAML file.

    Args:
        path: Path to config.yaml. If None, uses CONFIG_PATH env var or default /app/config.yaml.

    Returns:
        Validated Config object with all defaults applied.

    Raises:
        FileNotFoundError: If config file does not exist.
        ConfigError: If config is invalid.
    """
    if path is None:
        import os

        path = os.getenv("CONFIG_PATH", "/app/config.yaml")

    try:
        with open(path) as f:
            raw = yaml.safe_load(f)
    except FileNotFoundError as e:
        raise FileNotFoundError(f"Configuration file not found: {path}") from e
    except yaml.YAMLError as e:
        raise ConfigError(f"Invalid YAML in {path}: {e}") from e

    if not isinstance(raw, dict):
        raise ConfigError(f"Config file must be a YAML dictionary, got {type(raw).__name__}")

    # Extract broker section
    broker_dict = raw.get("broker") or {}
    broker_host = broker_dict.get("host")
    if not broker_host or not isinstance(broker_host, str):
        raise ConfigError("broker.host: required field, must be a non-empty string")

    broker_port = broker_dict.get("port", 1883)
    if isinstance(broker_port, str):
        try:
            broker_port = int(broker_port)
        except ValueError as e:
            raise ConfigError(f"broker.port: must be an integer, got {broker_port}") from e
    _validate_port(broker_port, "broker.port")

    broker_username = broker_dict.get("username")
    broker_password = broker_dict.get("password")

    broker = BrokerConfig(host=broker_host, port=broker_port, username=broker_username, password=broker_password)

    # Extract modbus section (TCP gateway or serial device). A configuration written before the
    # `modbus` section existed has a `gateway` section: read it as TCP with its old defaults
    # (port 4196).
    legacy = "modbus" not in raw and "gateway" in raw
    section = "gateway" if legacy else "modbus"
    modbus_dict = raw.get(section) or {}
    if not isinstance(modbus_dict, dict):
        raise ConfigError(f"{section}: must be a mapping, got {type(modbus_dict).__name__}")

    modbus_mode = modbus_dict.get("mode", "tcp")
    if not isinstance(modbus_mode, str) or modbus_mode not in ("tcp", "serial"):
        raise ConfigError(f"{section}.mode: must be 'tcp' or 'serial', got {modbus_mode!r}")

    modbus_unit_id = modbus_dict.get("unit_id", 1)
    if isinstance(modbus_unit_id, str):
        try:
            modbus_unit_id = int(modbus_unit_id)
        except ValueError as e:
            raise ConfigError(f"{section}.unit_id: must be an integer, got {modbus_unit_id}") from e
    if not isinstance(modbus_unit_id, int) or modbus_unit_id < 1 or modbus_unit_id > 247:
        raise ConfigError(f"{section}.unit_id: must be an integer in range 1-247, got {modbus_unit_id}")

    modbus_framing = modbus_dict.get("framing", Framing.AUTO)
    _validate_framing(modbus_framing, f"{section}.framing")

    modbus_timeout = _parse_timeout(modbus_dict.get("timeout", DEFAULT_TIMEOUT_S), f"{section}.timeout")
    modbus_retries = _parse_retries(modbus_dict.get("retries", DEFAULT_RETRIES), f"{section}.retries")

    # TCP-specific fields
    modbus_host = None
    modbus_port = None
    if modbus_mode == "tcp":
        modbus_host = modbus_dict.get("host")
        if not modbus_host or not isinstance(modbus_host, str):
            raise ConfigError(f"{section}.host: required when mode is 'tcp', must be a non-empty string")

        modbus_port = modbus_dict.get("port", 4196 if legacy else 502)
        if isinstance(modbus_port, str):
            try:
                modbus_port = int(modbus_port)
            except ValueError as e:
                raise ConfigError(f"{section}.port: must be an integer, got {modbus_port}") from e
        _validate_port(modbus_port, f"{section}.port")

    # Serial-specific fields
    modbus_serial_port = None
    modbus_baudrate = 9600
    modbus_parity = "N"
    modbus_bytesize = 8
    modbus_stopbits = 1

    if modbus_mode == "serial":
        modbus_serial_port = modbus_dict.get("serial_port")
        if not modbus_serial_port or not isinstance(modbus_serial_port, str):
            raise ConfigError(f"{section}.serial_port: required when mode is 'serial', must be a non-empty string")

        # Check that serial device is accessible
        serial_path = Path(modbus_serial_port)
        if not serial_path.exists():
            raise ConfigError(f"{section}.serial_port: device does not exist: {modbus_serial_port}")

        modbus_baudrate = modbus_dict.get("baudrate", 9600)
        if isinstance(modbus_baudrate, str):
            try:
                modbus_baudrate = int(modbus_baudrate)
            except ValueError as e:
                raise ConfigError(f"{section}.baudrate: must be an integer, got {modbus_baudrate}") from e
        if modbus_baudrate not in (300, 600, 1200, 2400, 4800, 9600, 19200, 38400, 57600, 115200):
            raise ConfigError(f"{section}.baudrate: unsupported baud rate {modbus_baudrate}")

        modbus_parity = modbus_dict.get("parity", "N")
        if modbus_parity not in ("N", "E", "O"):
            raise ConfigError(f"{section}.parity: must be 'N', 'E', or 'O', got {modbus_parity!r}")

        modbus_bytesize = modbus_dict.get("bytesize", 8)
        if isinstance(modbus_bytesize, str):
            try:
                modbus_bytesize = int(modbus_bytesize)
            except ValueError as e:
                raise ConfigError(f"{section}.bytesize: must be an integer, got {modbus_bytesize}") from e
        if modbus_bytesize not in (7, 8):
            raise ConfigError(f"{section}.bytesize: must be 7 or 8, got {modbus_bytesize}")

        modbus_stopbits = modbus_dict.get("stopbits", 1)
        if isinstance(modbus_stopbits, str):
            try:
                modbus_stopbits = int(modbus_stopbits)
            except ValueError as e:
                raise ConfigError(f"{section}.stopbits: must be an integer, got {modbus_stopbits}") from e
        if modbus_stopbits not in (1, 2):
            raise ConfigError(f"{section}.stopbits: must be 1 or 2, got {modbus_stopbits}")

    modbus = ModbusConfig(
        mode=modbus_mode,
        unit_id=modbus_unit_id,
        framing=modbus_framing,
        host=modbus_host,
        port=modbus_port,
        serial_port=modbus_serial_port,
        baudrate=modbus_baudrate,
        parity=modbus_parity,
        bytesize=modbus_bytesize,
        stopbits=modbus_stopbits,
        timeout=modbus_timeout,
        retries=modbus_retries,
    )

    # Extract board section
    board_dict = raw.get("board") or {}
    board_profile_key = board_dict.get("profile", "mwh366")
    try:
        profile = get_profile(board_profile_key)
    except KeyError as e:
        raise ConfigError(f"board.profile: unknown board '{board_profile_key}': {e}") from e

    # Extract control section
    control_dict = raw.get("control") or {}
    poll_interval_s = _parse_poll_interval(
        control_dict.get("poll_interval_s", POLL_INTERVAL_DEFAULT_S), "control.poll_interval_s"
    )

    # Get board defaults for setpoints
    heating_reg = None
    cooling_reg = None
    for reg in profile.registers:
        if reg.key == "target_temp_heating":
            heating_reg = reg
        elif reg.key == "target_temp_cooling":
            cooling_reg = reg

    if heating_reg is None or cooling_reg is None:
        raise ConfigError("board.profile: board does not define heating or cooling setpoints")

    heating_min = (heating_reg.raw_min - 60) / 2 if heating_reg.raw_min is not None else 20
    cooling_max = (cooling_reg.raw_max - 60) / 2 if cooling_reg.raw_max is not None else 60

    heating_target_c = control_dict.get("heating_target_c", heating_min)
    if isinstance(heating_target_c, str):
        try:
            heating_target_c = float(heating_target_c)
        except ValueError as e:
            raise ConfigError(f"control.heating_target_c: must be a number, got {heating_target_c}") from e

    cooling_target_c = control_dict.get("cooling_target_c", cooling_max)
    if isinstance(cooling_target_c, str):
        try:
            cooling_target_c = float(cooling_target_c)
        except ValueError as e:
            raise ConfigError(f"control.cooling_target_c: must be a number, got {cooling_target_c}") from e

    _validate_temperature(heating_target_c, "heating_target_c", board_profile_key)
    _validate_temperature(cooling_target_c, "cooling_target_c", board_profile_key)

    control = ControlConfig(
        poll_interval_s=poll_interval_s, heating_target_c=heating_target_c, cooling_target_c=cooling_target_c
    )

    device_id = raw.get("device_id", DEVICE_ID_DEFAULT)
    if not isinstance(device_id, str) or _DEVICE_ID_RE.fullmatch(device_id) is None:
        raise ConfigError(f"device_id: must be 1 to 32 characters of a-z, 0-9 and _, got {device_id!r}")

    return Config(
        broker=broker, modbus=modbus, board_profile_key=board_profile_key, control=control, device_id=device_id
    )


def merge_config_update(old: Config, update_dict: dict[str, Any]) -> Config:
    """Merge partial config update into existing config and validate.

    Args:
        old: Current Config object.
        update_dict: Dictionary with only the fields to update (must be in UPDATABLE_FIELDS).

    Returns:
        New Config with merged values, fully validated.

    Raises:
        ConfigError: If merged config is invalid or contains non-updatable fields.
    """
    # Validate that all fields are updatable per R16
    updatable_fields = frozenset(
        {
            "poll_interval_s",
            "heating_target_c",
            "cooling_target_c",
            "gateway_host",
            "gateway_port",
            "modbus_timeout",
            "modbus_retries",
        }
    )

    for key in update_dict:
        if key not in updatable_fields:
            if key in ("broker", "gateway", "board", "profile", "host", "port", "unit_id", "framing"):
                raise ConfigError(f"Config field '{key}' is static and cannot be updated at runtime")
            raise ConfigError(f"Unknown config field: {key}")

    if old.modbus.mode != "tcp":
        for key in ("gateway_host", "gateway_port"):
            if key in update_dict:
                raise ConfigError(f"{key}: cannot be updated in {old.modbus.mode} mode, there is no gateway")

    # Build a full YAML structure for validation
    full_dict: dict[str, Any] = {
        "device_id": old.device_id,
        "broker": {
            "host": old.broker.host,
            "port": old.broker.port,
        },
        "modbus": {
            "mode": old.modbus.mode,
            "unit_id": old.modbus.unit_id,
            "framing": old.modbus.framing,
            "timeout": old.modbus.timeout,
            "retries": old.modbus.retries,
        },
        "board": {
            "profile": old.board_profile_key,
        },
        "control": {
            "poll_interval_s": old.control.poll_interval_s,
            "heating_target_c": old.control.heating_target_c,
            "cooling_target_c": old.control.cooling_target_c,
        },
    }

    if old.modbus.mode == "serial":
        full_dict["modbus"].update(
            serial_port=old.modbus.serial_port,
            baudrate=old.modbus.baudrate,
            parity=old.modbus.parity,
            bytesize=old.modbus.bytesize,
            stopbits=old.modbus.stopbits,
        )
    else:
        full_dict["modbus"].update(host=old.modbus.host, port=old.modbus.port)

    if old.broker.username is not None:
        full_dict["broker"]["username"] = old.broker.username
    if old.broker.password is not None:
        full_dict["broker"]["password"] = old.broker.password

    # Apply updates to the dict (only updatable fields at this point, guaranteed by validation above)
    for key, value in update_dict.items():
        if key == "gateway_host":
            full_dict["modbus"]["host"] = value
        elif key == "gateway_port":
            full_dict["modbus"]["port"] = value
        elif key == "modbus_timeout":
            full_dict["modbus"]["timeout"] = value
        elif key == "modbus_retries":
            full_dict["modbus"]["retries"] = value
        else:
            full_dict["control"][key] = value

    # Validate using load_config logic
    import tempfile

    with tempfile.NamedTemporaryFile(mode="w", suffix=".yaml", delete=False) as f:
        yaml.dump(full_dict, f)
        temp_path = f.name

    try:
        return load_config(temp_path)
    finally:
        Path(temp_path).unlink()


class Persistence:
    """Debounced persistence of config changes to config.yaml."""

    PERSIST_FAILED_KEY = "config_persist_failed"

    def __init__(self, config_path: str, debounce_delay_s: float = 5.0, throttle: LogThrottle | None = None) -> None:
        """Initialize persistence helper.

        Args:
            config_path: Path to config.yaml file.
            debounce_delay_s: Debounce delay in seconds before writing (default 5).
        """
        self.config_path = config_path
        self.debounce_delay_s = debounce_delay_s
        self._pending_config: Config | None = None
        self._timer: Any = None
        self._lock = Lock()
        self._write_lock = Lock()  # one write at a time; flush waits for a write already running
        self._throttle = throttle or LogThrottle(logger)

    def queue_save(self, config: Config) -> None:
        """Queue a config save with debounce.

        If another save is already pending, restarts the timer.

        Args:
            config: Config object to save.
        """
        import threading

        with self._lock:
            self._pending_config = config
            if self._timer is not None:
                self._timer.cancel()

            self._timer = threading.Timer(self.debounce_delay_s, self._do_save)
            self._timer.daemon = True
            self._timer.start()

    def flush(self) -> None:
        """Write a pending config now instead of waiting for the debounce timer (used at shutdown)."""
        with self._lock:
            timer, self._timer = self._timer, None
        if timer is not None:
            timer.cancel()
        self._do_save()

    def _do_save(self) -> None:
        """Write the pending config to disk."""
        with self._write_lock:
            with self._lock:
                if self._pending_config is None:
                    return
                config = self._pending_config
                self._pending_config = None
                self._timer = None
            self._write(config)

    def _write(self, config: Config) -> None:
        try:
            with open(self.config_path) as f:
                data = yaml.safe_load(f) or {}

            if not isinstance(data, dict):
                data = {}

            # Update only the persistent fields
            if "control" not in data:
                data["control"] = {}
            data["control"]["poll_interval_s"] = config.control.poll_interval_s
            data["control"]["heating_target_c"] = config.control.heating_target_c
            data["control"]["cooling_target_c"] = config.control.cooling_target_c

            # The connection settings are persisted in the section the file already uses, so an old
            # `gateway`-only file keeps loading with its own defaults.
            section = "gateway" if "modbus" not in data and "gateway" in data else "modbus"
            if not isinstance(data.get(section), dict):
                data[section] = {}
            data[section]["timeout"] = config.modbus.timeout
            data[section]["retries"] = config.modbus.retries
            if config.modbus.mode == "tcp":
                data[section]["host"] = config.modbus.host
                data[section]["port"] = config.modbus.port

            # Written in place, not replaced by rename: under Docker the file is a bind mount
            with open(self.config_path, "w") as f:
                yaml.dump(data, f)
        except Exception as e:
            self._throttle.warning(
                self.PERSIST_FAILED_KEY, "Failed to persist config to %s: %s", self.config_path, safe_text(e)
            )
        else:
            self._throttle.clear(self.PERSIST_FAILED_KEY)


class ConfigUpdater:
    """Manages config updates with callbacks."""

    def __init__(self) -> None:
        """Initialize config updater."""
        self._callbacks: list[Callable[[Config, Config], None]] = []
        self._lock = Lock()
        self._current_config: Config | None = None

    def register_callback(self, callback: Callable[[Config, Config], None]) -> None:
        """Register a callback to be invoked on config updates.

        Args:
            callback: Function called with (old_config, new_config) on successful update.
        """
        with self._lock:
            self._callbacks.append(callback)

    def update_config(self, new_config: Config) -> bool:
        """Update config atomically and invoke all callbacks.

        Args:
            new_config: The new Config object.

        Returns:
            True if update succeeded, False if validation failed.

        Raises:
            ConfigError: On validation error.
        """
        with self._lock:
            if self._current_config is None:
                self._current_config = new_config
                return True

            old_config = self._current_config
            self._current_config = new_config

            # Invoke callbacks, catching and logging any exceptions to ensure all callbacks run
            for callback in self._callbacks:
                try:
                    callback(old_config, new_config)
                except Exception as e:
                    logger.warning(f"Config update callback raised exception: {e}", exc_info=True)

            return True

    def get_config(self) -> Config | None:
        """Get the current config."""
        with self._lock:
            return self._current_config
