"""Entry point for the Fairland RS485 HA controller."""

import argparse
import asyncio
import contextlib
import logging
import os
import signal
import time
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from app.config import Config, ConfigError, ConfigUpdater, ModbusConfig, Persistence, load_config, merge_config_update
from app.control.poll_loop import PollLoop, QueueFullError
from app.ha import ports as ha_ports
from app.ha.bridge import BrokerConfigError, HaBridge, aiomqtt_connector, validate_broker
from app.ha.controls import ControlHandler
from app.ha.keys import Keys
from app.ha.settings import DEFAULT_PORT, SettingsHandler
from app.log_throttle import LogThrottle, safe_text
from app.modbus import codec
from app.modbus.boards import get_profile
from app.modbus.client import BetweenBlocks, ModbusClient
from app.modbus.client import PollSnapshot as ClientSnapshot
from app.modbus.faults import FAULT_BLOCK_SIZE, decode_faults
from app.modbus.model import BoardProfile, Table
from app.modbus.readonly_link import Framing, Outcome
from app.state import AppState, ConnectionState, ControlSettings
from app.version import __version__

logger = logging.getLogger(__name__)


_FRAMINGS = {"RTU_OVER_TCP": Framing.RTU, "RTU": Framing.RTU, "TCP": Framing.TCP, "AUTO": Framing.TCP}


def build_client(modbus: ModbusConfig, board_profile: BoardProfile) -> ModbusClient:
    """Create the Modbus client for the configured connection: TCP gateway or serial device."""
    if modbus.mode == "tcp":
        # "auto" resolves to Modbus TCP, which works with gateways that convert to RTU
        try:
            framing = _FRAMINGS[modbus.framing.upper()]
        except KeyError:
            raise ValueError(f"Unknown framing: {modbus.framing}") from None
        logger.info(f"Connecting to Modbus TCP gateway at {modbus.host}:{modbus.port}")
        return ModbusClient(
            board_profile,
            host=modbus.host or "",
            port=modbus.port or 502,
            unit_id=modbus.unit_id,
            framing=framing,
            timeout=modbus.timeout,
            retries=modbus.retries,
        )
    if modbus.mode == "serial":
        logger.info(f"Connecting to Modbus RTU device at {modbus.serial_port}")
        return ModbusClient(
            board_profile,
            serial_port=modbus.serial_port or "",
            baudrate=modbus.baudrate,
            parity=modbus.parity,
            bytesize=modbus.bytesize,
            stopbits=modbus.stopbits,
            unit_id=modbus.unit_id,
            framing=Framing.RTU,  # always RTU for serial
            timeout=modbus.timeout,
            retries=modbus.retries,
        )
    raise ValueError(f"Unknown modbus mode: {modbus.mode}")


# ---- adapters between the poll loop, the settings store and `app/ha/` ---------------------------------


class TimedClient:
    """Passes everything to the Modbus client and records how long the last poll took."""

    def __init__(self, client: ModbusClient, monotonic: Any = time.monotonic) -> None:
        self._client = client
        self._monotonic = monotonic
        self.last_poll_duration_s = 0.0

    async def poll(self, between_blocks: BetweenBlocks | None = None) -> ClientSnapshot:
        started = self._monotonic()
        try:
            return await self._client.poll(between_blocks)
        finally:
            self.last_poll_duration_s = self._monotonic() - started

    def __getattr__(self, name: str) -> Any:
        return getattr(self._client, name)


class ConfigSettings:
    """`SettingsPort` over the config updater: validate, apply to the running app, queue the save."""

    def __init__(self, updater: ConfigUpdater, persistence: Persistence) -> None:
        self._updater = updater
        self._persistence = persistence

    def _config(self) -> Config:
        config = self._updater.get_config()
        if config is None:
            raise RuntimeError("the config updater has no config yet")
        return config

    @property
    def gateway_host(self) -> str | None:
        return self._config().modbus.host

    @property
    def gateway_port(self) -> int:
        return self._config().modbus.port or DEFAULT_PORT

    @property
    def poll_interval_s(self) -> int:
        return self._config().control.poll_interval_s

    @property
    def modbus_timeout(self) -> float:
        return self._config().modbus.timeout

    @property
    def modbus_retries(self) -> int:
        return self._config().modbus.retries

    def update(self, **changes: str | int | float) -> None:
        try:
            new = merge_config_update(self._config(), dict(changes))
        except ConfigError as exc:
            raise ha_ports.SettingRejectedError(str(exc)) from exc
        self._updater.update_config(new)
        self._persistence.queue_save(new)


class PollLoopCommands:
    """`CommandPort` over the poll loop's queue. The only way a Home Assistant command reaches the pump."""

    def __init__(self, poll_loop: PollLoop) -> None:
        self._poll_loop = poll_loop

    def enqueue_all(self, commands: Sequence[tuple[str, bool | int | float]]) -> None:
        try:
            self._poll_loop.enqueue_commands(commands)
        except QueueFullError as exc:
            raise ha_ports.CommandRejectedError(str(exc)) from exc


def _decoded_values(profile: BoardProfile, raw: Mapping[str, int | bool]) -> dict[str, float | int | bool]:
    values: dict[str, float | int | bool] = {}
    for key, value in raw.items():
        try:
            register = profile.register(key)
        except KeyError:
            continue
        if register.zero_means_unsupported and value == 0:
            continue  # raw 0 means the board does not support this register; decoded 0 may be a real value
        values[key] = codec.decode(register, value)
    return values


def adapt_snapshot(profile: BoardProfile, snapshot: ClientSnapshot, duration_s: float) -> ha_ports.PollSnapshot:
    """Convert the poll loop's snapshot into the one `app/ha/` consumes."""
    # An unconfirmed block answered, but its values were dropped: it does not count as a read
    ok = sum(1 for block in snapshot.blocks if block.outcome is Outcome.OK and not block.unconfirmed)
    faults_read = False
    active: tuple = ()
    start = profile.fault_block_start
    if start is not None:
        for block in snapshot.blocks:
            spec = block.spec
            if (
                spec.table is Table.DISCRETE_INPUT
                and spec.start == start
                and block.outcome is Outcome.OK
                and not block.unconfirmed
                and block.values is not None
                and len(block.values) >= FAULT_BLOCK_SIZE
            ):
                faults_read = True
                active = tuple(decode_faults([bool(v) for v in block.values], profile.faults, start))
    return ha_ports.PollSnapshot(
        taken_at=snapshot.taken_at,
        duration_s=duration_s,
        blocks_ok=ok,
        blocks_failed=len(snapshot.blocks) - ok,
        values=_decoded_values(profile, snapshot.values),
        active_faults=active,
        faults_read=faults_read,
    )


def failed_pass(profile: BoardProfile, duration_s: float) -> ha_ports.PollSnapshot:
    """A pass that raised before any block was read: every block counts as failed."""
    return ha_ports.PollSnapshot(
        taken_at=datetime.now(UTC),
        duration_s=duration_s,
        blocks_ok=0,
        blocks_failed=len(profile.poll_blocks),
        values={},
        active_faults=(),
        faults_read=False,
    )


def feed_bridge(bridge: Any, profile: BoardProfile, timed: TimedClient, throttle: LogThrottle | None = None):
    """The poll loop subscriber that hands each new pass to the bridge and reports failed writes (spec K7)."""
    write_log = throttle or LogThrottle(logger)

    def on_state_changed(old: AppState, new: AppState) -> None:
        write = new.last_write
        if write is not None and write is not old.last_write and write.result in ("mismatch", "failed"):
            # Key and result only, never the value; the state stays at what the next poll reads.
            write_log.warning(Keys.CONTROL_WRITE_FAILED, "write to %s ended %s", write.key, write.result)
        if (
            write is not None
            and write is not old.last_write
            and write.result in ("confirmed", "mismatch")
            and write.read_back is not None
        ):
            # What the pump reports now, published without waiting for the next poll (spec K8).
            bridge.offer_values(_decoded_values(profile, {write.key: write.read_back}))
        if new.poll_snapshot is not None and new.poll_snapshot is not old.poll_snapshot:
            bridge.offer(adapt_snapshot(profile, new.poll_snapshot, timed.last_poll_duration_s))
        elif new.poll_error_count > old.poll_error_count:
            bridge.offer(failed_pass(profile, timed.last_poll_duration_s))

    return on_state_changed


def _report_if_crashed(name: str):
    """A background task that ends with an error would otherwise fail silently."""

    def report(task: asyncio.Task[None]) -> None:
        if not task.cancelled() and (exc := task.exception()) is not None:
            logger.error(f"The {name} stopped with an error: {type(exc).__name__}: {exc}", exc_info=exc)

    return report


# ---- run -----------------------------------------------------------------------------------------


async def main_async(config_path: str) -> int:
    """
    Load config, connect to the heat pump, poll it and publish what it reports to Home Assistant.

    Args:
        config_path: Path to config.yaml

    Returns:
        Exit code (0 for clean shutdown, 1 for error)
    """
    # Load config
    config_file = Path(config_path)
    if not config_file.exists():
        logger.error("Error: config.yaml not found")
        return 1

    try:
        config = load_config(config_path)
    except (ConfigError, ValueError, KeyError, FileNotFoundError) as e:
        logger.error(f"Error: Invalid config - {e}")
        return 1

    logger.info(f"Fairland RS485 HA controller version {__version__} (config: {config_path})")

    # Load board profile
    board_profile = get_profile(config.board_profile_key)
    logger.info(f"Board profile: {board_profile.key} ({board_profile.name})")
    logger.info(
        f"Home Assistant device '{config.device_id}' via MQTT broker {config.broker.host}:{config.broker.port}; "
        f"polling every {config.control.poll_interval_s} s"
    )

    try:
        broker = validate_broker(config.broker.host, config.broker.port, config.broker.username, config.broker.password)
    except BrokerConfigError as e:
        logger.error(f"Error: {e}")
        return 1

    # Create Modbus client
    try:
        client = build_client(config.modbus, board_profile)
    except Exception as e:
        logger.error(f"Error: Failed to create Modbus client - {e}")
        return 1
    timed = TimedClient(client)

    # Create app state
    app_state = AppState(
        poll_snapshot=None,
        settings=ControlSettings(
            poll_interval_s=config.control.poll_interval_s,
            heating_target_c=config.control.heating_target_c,
            cooling_target_c=config.control.cooling_target_c,
        ),
        connection_state=ConnectionState.DISCONNECTED,
        last_write=None,
        updated_at=datetime.now(UTC),
    )

    # Poll loop, settings store and the Home Assistant bridge. The updater is seeded by the poll
    # loop and tells it about runtime changes (poll interval).
    updater = ConfigUpdater()
    persistence = Persistence(config_path)
    poll_loop = PollLoop(
        client=timed,  # type: ignore[arg-type]
        config=config,
        state=app_state,
        config_updater=updater,
        sleep_fn=asyncio.sleep,
    )
    settings = ConfigSettings(updater, persistence)
    settings_handler = SettingsHandler(settings, client, config.device_id)
    bridge = HaBridge(
        board_profile,
        config.device_id,
        __version__,
        broker,
        aiomqtt_connector,
        settings_handler,
        settings,
        control_handler=ControlHandler(board_profile, config.device_id, PollLoopCommands(poll_loop)),
    )
    poll_loop.on_state_changed(feed_bridge(bridge, board_profile, timed))

    async def run_app() -> None:
        """Main app coroutine with signal handling and cleanup."""
        loop_task = asyncio.create_task(poll_loop.run())
        bridge_task = asyncio.create_task(bridge.run())
        for name, task in (("poll loop", loop_task), ("Home Assistant bridge", bridge_task)):
            task.add_done_callback(_report_if_crashed(name))

        shutdown_event = asyncio.Event()

        def handle_signal(signum, frame):
            logger.info("Shutting down...")
            shutdown_event.set()

        # Register signal handlers
        signal.signal(signal.SIGINT, handle_signal)
        signal.signal(signal.SIGTERM, handle_signal)

        try:
            # Wait for shutdown signal
            await shutdown_event.wait()
        finally:
            # Tell Home Assistant first, while the broker connection is still up
            with contextlib.suppress(Exception):
                await asyncio.wait_for(bridge.shutdown(), timeout=3)
            await settings_handler.aclose()
            persistence.flush()

            # Cleanup
            await poll_loop.stop()
            loop_task.cancel()
            bridge_task.cancel()

            # A task that crashed has already been reported by its done-callback
            with contextlib.suppress(Exception, asyncio.CancelledError):
                await asyncio.wait_for(loop_task, timeout=2)

            with contextlib.suppress(Exception, asyncio.CancelledError):
                await asyncio.wait_for(bridge_task, timeout=2)

            # Polling I/O has ended: release the TCP connection or serial device
            client.close()

            final_state = poll_loop.get_state()
            logger.info(
                f"Poll loop stopped. Final errors: {final_state.poll_error_count} polls, "
                f"{final_state.write_error_count} writes"
            )

    try:
        await run_app()
        return 0
    except KeyboardInterrupt:
        return 0
    except Exception as e:
        logger.error(f"Unexpected error: {type(e).__name__}: {e}", exc_info=True)
        return 1


_LOG_FORMAT = "%(asctime)s %(levelname)s %(name)s: %(message)s"
_LOG_LEVELS = {"DEBUG": logging.DEBUG, "INFO": logging.INFO, "WARNING": logging.WARNING, "ERROR": logging.ERROR}
_LIBRARY_LOGGERS = ("pymodbus", "pymodbus_internal")


def configure_logging(env: Mapping[str, str] | None = None) -> None:
    """Set the log level from `LOG_LEVEL` (default INFO) and keep pymodbus quiet unless it is DEBUG (spec R9).

    pymodbus logs every record, its "No response received" error with packet traces included,
    through `pymodbus.logging`, a child of `pymodbus`; a level above CRITICAL silences them all.
    """
    raw = (os.environ if env is None else env).get("LOG_LEVEL")
    name = raw.strip().upper() if raw is not None else "INFO"
    level = _LOG_LEVELS.get(name)
    logging.basicConfig(level=level or logging.INFO, format=_LOG_FORMAT)
    logging.getLogger().setLevel(level or logging.INFO)
    debug = level == logging.DEBUG
    for library in _LIBRARY_LOGGERS:
        logging.getLogger(library).setLevel(logging.NOTSET if debug else logging.CRITICAL + 1)
    if level is None:
        logger.warning("LOG_LEVEL=%s is not one of DEBUG, INFO, WARNING, ERROR; using INFO", safe_text(raw))


def main(argv: list[str] | None = None) -> int:
    """Parse the command line and run the controller."""
    parser = argparse.ArgumentParser(prog="app", description="Fairland RS485 HA controller")
    parser.add_argument("--config", default="config.yaml", help="path to the YAML config file")
    parser.add_argument("--version", action="version", version=__version__)
    args = parser.parse_args(argv)

    configure_logging()

    try:
        return asyncio.run(main_async(args.config))
    except KeyboardInterrupt:
        return 0
    except Exception as e:
        logger.error(f"Fatal error: {e}", exc_info=True)
        return 1
