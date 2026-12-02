"""Entry point for the Fairland RS485 HA controller."""

import argparse
import asyncio
import contextlib
import logging
import signal
import time
from datetime import UTC, datetime
from pathlib import Path

from app.config import ConfigError, ModbusConfig, load_config
from app.control.poll_loop import PollLoop
from app.modbus import codec
from app.modbus.boards import get_profile
from app.modbus.client import ModbusClient
from app.modbus.model import BoardProfile
from app.modbus.readonly_link import Framing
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
        )
    raise ValueError(f"Unknown modbus mode: {modbus.mode}")


def describe_value(board_profile: BoardProfile, key: str, value: int | bool) -> str:
    """Render a raw register value using the selected profile's names, codec and unit."""
    try:
        register = board_profile.register(key)
    except KeyError:
        return str(value)
    names = board_profile.value_names.get(key)
    if names is not None and not isinstance(value, bool):
        return names.get(int(value), f"unknown({value})")
    decoded = codec.decode(register, value)
    if isinstance(decoded, bool):
        return "ON" if decoded else "OFF"
    return f"{decoded} {register.unit}".strip()


async def main_async(config_path: str) -> int:
    """
    Load config, connect to heat pump, run poll loop, log all poll results.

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

    logger.info(f"Fairland RS485 HA controller {__version__} (config: {config_path})")

    # Load board profile
    board_profile = get_profile(config.board_profile_key)
    logger.info(f"Board profile: {board_profile.key} ({board_profile.name})")

    # Create Modbus client
    try:
        client = build_client(config.modbus, board_profile)
    except Exception as e:
        logger.error(f"Error: Failed to create Modbus client - {e}")
        return 1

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

    # Create poll loop
    poll_loop = PollLoop(
        client=client,
        config=config,
        state=app_state,
        config_updater=None,
        sleep_fn=asyncio.sleep,
    )

    # Track previous connection state to detect changes
    prev_connection_state = poll_loop.get_state().connection_state

    async def log_poll_results() -> None:
        """Subscribe to poll updates and log results.

        TO BE REMOVED once Home Assistant integration is implemented.
        """
        nonlocal prev_connection_state

        last_logged = time.monotonic()
        while True:
            await asyncio.sleep(1)  # Check state frequently

            # Get current state (do NOT use stale closure variable)
            current_state = poll_loop.get_state()

            # Detect connection state changes
            if current_state.connection_state != prev_connection_state:
                logger.info(f"Connection: {prev_connection_state.name} → {current_state.connection_state.name}")
                prev_connection_state = current_state.connection_state

            # Every poll interval, log status (even if poll failed)
            if time.monotonic() - last_logged >= config.control.poll_interval_s:
                last_logged = time.monotonic()
                if current_state.poll_snapshot is not None:
                    snapshot = current_state.poll_snapshot

                    # Log poll cycle header
                    block_count = sum(1 for block in snapshot.blocks if block.outcome.name == "OK")
                    logger.info(f"[POLL] Board state: {block_count} block(s) (complete: {snapshot.complete})")

                    # Log each register value
                    for key, value in sorted(snapshot.values.items()):
                        logger.info(f"[POLL] {key}: {value} ({describe_value(board_profile, key, value)})")
                    # Log block failures
                    for block in snapshot.blocks:
                        if block.outcome.name != "OK":
                            logger.warning(
                                f"[POLL] Block failed: {block.spec.table.name} "
                                f"{block.spec.start}-{block.spec.start + block.spec.count - 1} "
                                f"({block.reason.name if block.reason else 'Unknown'})"
                            )

                    # Log error counts
                    if current_state.poll_error_count > 0 or current_state.write_error_count > 0:
                        logger.info(
                            f"Poll errors: {current_state.poll_error_count}, "
                            f"Write errors: {current_state.write_error_count}"
                        )
                else:
                    # No poll snapshot yet - log status
                    logger.info(
                        f"[POLL] Waiting for first poll result... "
                        f"(errors: {current_state.poll_error_count} polls, {current_state.write_error_count} writes)"
                    )

    async def run_app() -> None:
        """Main app coroutine with signal handling and cleanup.

        TO BE REMOVED once Home Assistant integration is implemented.
        """
        loop_task = asyncio.create_task(poll_loop.run())
        logger_task = asyncio.create_task(log_poll_results())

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
            # Cleanup
            await poll_loop.stop()
            loop_task.cancel()
            logger_task.cancel()

            with contextlib.suppress(asyncio.TimeoutError, asyncio.CancelledError):
                await asyncio.wait_for(loop_task, timeout=2)

            with contextlib.suppress(asyncio.TimeoutError, asyncio.CancelledError):
                await asyncio.wait_for(logger_task, timeout=1)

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


def main(argv: list[str] | None = None) -> int:
    """Parse the command line and run the controller.

    TO BE REMOVED: temporary demo implementation showing poll loop reading and logging
    heat pump state. Will be replaced by Home Assistant integration (spec-006).
    """
    parser = argparse.ArgumentParser(prog="app", description="Fairland RS485 HA controller")
    parser.add_argument("--config", default="config.yaml", help="path to the YAML config file")
    parser.add_argument("--version", action="version", version=__version__)
    args = parser.parse_args(argv)

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")

    try:
        return asyncio.run(main_async(args.config))
    except KeyboardInterrupt:
        return 0
    except Exception as e:
        logger.error(f"Fatal error: {e}", exc_info=True)
        return 1
