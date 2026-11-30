"""Temporary demo app to validate poll loop with live heat pump data.

This module demonstrates the poll loop implementation by:
1. Reading config from config.yaml
2. Connecting to the heat pump via Modbus TCP gateway
3. Running the poll loop continuously
4. Logging all register values read from the heat pump

**TO BE REMOVED** once Home Assistant integration is implemented.
See docs/roadmap.md for the next iteration.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import signal
import sys
from datetime import UTC, datetime
from pathlib import Path

from app.config import load_config
from app.control import PollLoop
from app.modbus.boards import get_profile
from app.modbus.client import ModbusClient
from app.modbus.readonly_link import Framing
from app.state import AppState, ConnectionState, ControlSettings

# Configure logging
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
)
logger = logging.getLogger(__name__)


async def main(config_path: str = "config.yaml") -> None:
    """
    Load config, connect to heat pump, run poll loop, log all poll results.

    # TO BE REMOVED once Home Assistant integration is implemented

    Args:
        config_path: Path to config.yaml (default: "config.yaml")

    Raises:
        FileNotFoundError: If config_path does not exist
        ValueError: If config is invalid
    """
    # Load config
    config_file = Path(config_path)
    if not config_file.exists():
        logger.error("Error: config.yaml not found")
        sys.exit(1)

    try:
        config = load_config(config_path)
    except (ValueError, KeyError, FileNotFoundError) as e:
        logger.error(f"Error: Invalid config - {e}")
        sys.exit(1)

    logger.info(f"Fairland RS485 HA controller demo (config: {config_path})")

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
        sys.exit(1)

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
    prev_connection_state = app_state.connection_state

    async def log_poll_results() -> None:
        """Subscribe to poll updates and log results."""
        # TO BE REMOVED once Home Assistant integration is implemented
        nonlocal prev_connection_state

        cycle_count = 0
        while True:
            await asyncio.sleep(1)  # Check state frequently

            # Detect connection state changes
            if app_state.connection_state != prev_connection_state:
                logger.info(f"Connection: {prev_connection_state.name} → {app_state.connection_state.name}")
                prev_connection_state = app_state.connection_state

            # Every poll interval, log status (even if poll failed)
            cycle_count += 1
            if cycle_count % int(config.control.poll_interval_s) == 0:
                if app_state.poll_snapshot is not None:
                    snapshot = app_state.poll_snapshot

                    # Log poll cycle header
                    block_count = sum(1 for block in snapshot.blocks if block.outcome.name == "OK")
                    logger.info(f"[POLL] Board state: {block_count} block(s) (complete: {snapshot.complete})")

                    # Log each register value
                    # TO BE REMOVED once Home Assistant integration is implemented
                    for key, value in sorted(snapshot.values.items()):
                        # Try to find the register definition to get a human-readable name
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
                    if app_state.poll_error_count > 0 or app_state.write_error_count > 0:
                        logger.info(
                            f"Poll errors: {app_state.poll_error_count}, Write errors: {app_state.write_error_count}"
                        )
                else:
                    # No poll snapshot yet - log status
                    logger.info(
                        f"[POLL] Waiting for first poll result... "
                        f"(errors: {app_state.poll_error_count} polls, {app_state.write_error_count} writes)"
                    )

    async def run_demo() -> None:
        """Main demo coroutine with signal handling and cleanup."""
        # TO BE REMOVED once Home Assistant integration is implemented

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

            with contextlib.suppress(TimeoutError, asyncio.CancelledError):
                await asyncio.wait_for(loop_task, timeout=2)

            with contextlib.suppress(TimeoutError, asyncio.CancelledError):
                await asyncio.wait_for(logger_task, timeout=1)

            logger.info(
                f"Poll loop stopped. Final errors: {app_state.poll_error_count} polls, "
                f"{app_state.write_error_count} writes"
            )

    await run_demo()


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        pass
    except Exception as e:
        logger.error(f"Unexpected error: {type(e).__name__}: {e}", exc_info=True)
        sys.exit(1)
