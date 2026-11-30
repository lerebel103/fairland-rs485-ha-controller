"""Entry point for the Fairland RS485 HA controller."""

import argparse
import asyncio
import contextlib
import logging
import signal
from datetime import UTC, datetime
from pathlib import Path

from app.config import load_config
from app.control.poll_loop import PollLoop
from app.modbus.boards import get_profile
from app.modbus.client import ModbusClient
from app.modbus.readonly_link import Framing
from app.state import AppState, ConnectionState, ControlSettings
from app.version import __version__

logger = logging.getLogger(__name__)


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
    except (ValueError, KeyError, FileNotFoundError) as e:
        logger.error(f"Error: Invalid config - {e}")
        return 1

    logger.info(f"Fairland RS485 HA controller {__version__} (config: {config_path})")

    # Load board profile
    board_profile = get_profile(config.board_profile_key)
    logger.info(f"Board profile: {board_profile.key} ({board_profile.name})")

    # Create Modbus client
    try:
        config_modbus = config.modbus

        if config_modbus.mode == "tcp":
            # TCP gateway mode
            # Map config framing to readonly_link Framing enum
            # Config accepts "RTU_OVER_TCP", "TCP", "auto"
            # readonly_link Framing enum has "tcp" and "rtu"
            config_framing = config_modbus.framing.upper()
            if config_framing == "RTU_OVER_TCP" or config_framing == "RTU":
                framing = Framing.RTU
            elif config_framing == "TCP":
                framing = Framing.TCP
            elif config_framing == "AUTO":
                # For auto, default to TCP (Modbus TCP mode), which works with standard gateways
                framing = Framing.TCP
            else:
                raise ValueError(f"Unknown framing: {config_modbus.framing}")

            logger.info(f"Connecting to Modbus TCP gateway at {config_modbus.host}:{config_modbus.port}")
            client = ModbusClient(
                board_profile,
                host=config_modbus.host,
                port=config_modbus.port,
                unit_id=config_modbus.unit_id,
                framing=framing,
                restore_unit_id=config_modbus.restore_unit_id,
                timeout=config_modbus.timeout,
            )
        elif config_modbus.mode == "serial":
            # Serial RTU mode (direct USB device)
            logger.info(f"Connecting to Modbus RTU device at {config_modbus.serial_port}")
            client = ModbusClient(
                board_profile,
                serial_port=config_modbus.serial_port,
                baudrate=config_modbus.baudrate,
                parity=config_modbus.parity,
                bytesize=config_modbus.bytesize,
                stopbits=config_modbus.stopbits,
                unit_id=config_modbus.unit_id,
                framing=Framing.RTU,  # Always RTU for serial
                restore_unit_id=config_modbus.restore_unit_id,
                timeout=config_modbus.timeout,
            )
        else:
            raise ValueError(f"Unknown modbus mode: {config_modbus.mode}")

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

        cycle_count = 0
        while True:
            await asyncio.sleep(1)  # Check state frequently

            # Get current state (do NOT use stale closure variable)
            current_state = poll_loop.get_state()

            # Detect connection state changes
            if current_state.connection_state != prev_connection_state:
                logger.info(f"Connection: {prev_connection_state.name} → {current_state.connection_state.name}")
                prev_connection_state = current_state.connection_state

            # Every poll interval, log status (even if poll failed)
            cycle_count += 1
            if cycle_count % int(config.control.poll_interval_s) == 0:
                if current_state.poll_snapshot is not None:
                    snapshot = current_state.poll_snapshot

                    # Log poll cycle header
                    block_count = sum(1 for block in snapshot.blocks if block.outcome.name == "OK")
                    logger.info(f"[POLL] Board state: {block_count} block(s) (complete: {snapshot.complete})")

                    # Log each register value
                    for key, value in sorted(snapshot.values.items()):
                        register_name = key
                        decoded_value = str(value)

                        # Decode boolean values
                        if isinstance(value, bool) or key == "power":
                            decoded_value = "ON" if value else "OFF"
                        elif key == "operating_mode" and isinstance(value, int):
                            modes = {
                                0: "Standby",
                                1: "Heating",
                                2: "Cooling",
                                3: "Auto",
                            }
                            decoded_value = modes.get(value, f"Unknown({value})")
                        elif key == "power_mode" and isinstance(value, int):
                            modes = {
                                0: "Standby",
                                1: "Medium power",
                                2: "Full power",
                            }
                            decoded_value = modes.get(value, f"Unknown({value})")
                        elif "setpoint" in key and isinstance(value, int):
                            # Temperature setpoints are in 0.1°C units
                            decoded_value = f"{value / 100:.1f}°C"

                        logger.info(f"[POLL] {register_name}: {value} ({decoded_value})")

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

            logger.info(
                f"Poll loop stopped. Final errors: {app_state.poll_error_count} polls, "
                f"{app_state.write_error_count} writes"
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
