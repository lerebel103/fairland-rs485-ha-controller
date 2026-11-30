"""Configuration loading and validation for the application."""

from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from threading import Lock
from typing import Any

import yaml

from app.modbus.boards import get_profile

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


@dataclass(frozen=True, slots=True)
class BrokerConfig:
    """MQTT broker configuration."""

    host: str
    port: int
    username: str | None
    password: str | None


@dataclass(frozen=True, slots=True)
class GatewayConfig:
    """Modbus TCP gateway configuration."""

    host: str
    port: int
    unit_id: int
    framing: str


@dataclass(frozen=True, slots=True)
class ControlConfig:
    """Control setpoints and polling configuration."""

    poll_interval_s: float
    heating_target_c: float
    cooling_target_c: float


@dataclass(frozen=True, slots=True)
class Config:
    """Application configuration, frozen and validated at startup."""

    broker: BrokerConfig
    gateway: GatewayConfig
    board_profile_key: str
    control: ControlConfig


def _validate_port(value: int, field_name: str) -> None:
    """Validate port number is in range 1-65535."""
    if not isinstance(value, int) or value < 1 or value > 65535:
        raise ConfigError(f"{field_name}: port must be an integer in range 1-65535, got {value}")


def _validate_framing(value: str, field_name: str) -> None:
    """Validate framing is a known value."""
    if value not in Framing.VALID:
        raise ConfigError(f"{field_name}: framing must be one of {Framing.VALID}, got {value}")


def _validate_poll_interval(value: float, field_name: str) -> None:
    """Validate poll interval is positive."""
    if not isinstance(value, (int, float)) or value <= 0:
        raise ConfigError(f"{field_name}: poll interval must be a positive number, got {value}")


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

    # Extract gateway section
    gateway_dict = raw.get("gateway") or {}
    gateway_host = gateway_dict.get("host")
    if not gateway_host or not isinstance(gateway_host, str):
        raise ConfigError("gateway.host: required field, must be a non-empty string")

    gateway_port = gateway_dict.get("port", 4196)
    if isinstance(gateway_port, str):
        try:
            gateway_port = int(gateway_port)
        except ValueError as e:
            raise ConfigError(f"gateway.port: must be an integer, got {gateway_port}") from e
    _validate_port(gateway_port, "gateway.port")

    gateway_unit_id = gateway_dict.get("unit_id", 1)
    if isinstance(gateway_unit_id, str):
        try:
            gateway_unit_id = int(gateway_unit_id)
        except ValueError as e:
            raise ConfigError(f"gateway.unit_id: must be an integer, got {gateway_unit_id}") from e
    if not isinstance(gateway_unit_id, int) or gateway_unit_id < 1 or gateway_unit_id > 247:
        raise ConfigError(f"gateway.unit_id: must be an integer in range 1-247, got {gateway_unit_id}")

    gateway_framing = gateway_dict.get("framing", Framing.AUTO)
    _validate_framing(gateway_framing, "gateway.framing")

    gateway = GatewayConfig(host=gateway_host, port=gateway_port, unit_id=gateway_unit_id, framing=gateway_framing)

    # Extract board section
    board_dict = raw.get("board") or {}
    board_profile_key = board_dict.get("profile", "mwh366")
    try:
        profile = get_profile(board_profile_key)
    except KeyError as e:
        raise ConfigError(f"board.profile: unknown board '{board_profile_key}': {e}") from e

    # Extract control section
    control_dict = raw.get("control") or {}
    poll_interval_s = control_dict.get("poll_interval_s", 10)
    if isinstance(poll_interval_s, str):
        try:
            poll_interval_s = float(poll_interval_s)
        except ValueError as e:
            raise ConfigError(f"control.poll_interval_s: must be a number, got {poll_interval_s}") from e
    _validate_poll_interval(poll_interval_s, "control.poll_interval_s")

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

    return Config(broker=broker, gateway=gateway, board_profile_key=board_profile_key, control=control)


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
        }
    )

    for key in update_dict:
        if key not in updatable_fields:
            if key in ("broker", "gateway", "board", "profile", "host", "port", "unit_id", "framing"):
                raise ConfigError(f"Config field '{key}' is static and cannot be updated at runtime")
            raise ConfigError(f"Unknown config field: {key}")

    # Build a full YAML structure for validation
    full_dict: dict[str, Any] = {
        "broker": {
            "host": old.broker.host,
            "port": old.broker.port,
        },
        "gateway": {
            "host": old.gateway.host,
            "port": old.gateway.port,
            "unit_id": old.gateway.unit_id,
            "framing": old.gateway.framing,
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

    if old.broker.username is not None:
        full_dict["broker"]["username"] = old.broker.username
    if old.broker.password is not None:
        full_dict["broker"]["password"] = old.broker.password

    # Apply updates to the dict (only updatable fields at this point, guaranteed by validation above)
    for key, value in update_dict.items():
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

    def __init__(self, config_path: str, debounce_delay_s: float = 5.0) -> None:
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

    def _do_save(self) -> None:
        """Write the pending config to disk."""
        with self._lock:
            if self._pending_config is None:
                return

            config = self._pending_config
            self._pending_config = None
            self._timer = None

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

            with open(self.config_path, "w") as f:
                yaml.dump(data, f)
        except Exception as e:
            logger.warning(f"Failed to persist config to {self.config_path}: {e}")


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
