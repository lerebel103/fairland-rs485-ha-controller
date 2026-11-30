"""Poll loop: orchestrates periodic pump polling and command application."""

from __future__ import annotations

import asyncio
import logging
from collections import deque
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, replace
from datetime import UTC, datetime

from app.config import Config, ConfigUpdater
from app.modbus.client import ModbusClient
from app.modbus.readonly_link import Outcome
from app.state import AppState, ConnectionState, LastWrite, PollSnapshot

logger = logging.getLogger(__name__)


class QueueFullError(Exception):
    """Raised when the command queue is full."""

    pass


@dataclass(frozen=True, slots=True)
class Command:
    """A command to be applied to the pump."""

    key: str
    value: int | bool


class PollLoop:
    """
    Orchestrates periodic polling of the pump and application of queued commands.

    Polling happens on a fixed interval read from Config.poll_interval_s.
    Commands are queued via enqueue_command() and applied after each poll.
    State changes are published to registered subscribers.
    """

    def __init__(
        self,
        client: ModbusClient,
        config: Config,
        state: AppState,
        config_updater: ConfigUpdater | None = None,
        sleep_fn: Callable[[float], Awaitable[None]] | None = None,
    ):
        """
        Initialize the poll loop.

        Args:
            client: ModbusClient for poll() and write() operations
            config: Initial configuration (poll_interval_s, etc.)
            state: AppState to maintain (mutable internally, frozen externally)
            config_updater: Optional ConfigUpdater to register for config changes
            sleep_fn: Optional async sleep function (for testing; defaults to asyncio.sleep)
        """
        self._client = client
        self._config = config
        self._state = state
        self._config_updater = config_updater
        self._sleep_fn = sleep_fn or asyncio.sleep
        self._command_queue: deque[Command] = deque(maxlen=100)
        self._poll_interval_s = config.control.poll_interval_s
        self._shutdown = False
        self._subscribers: list[Callable[[AppState, AppState], None]] = []

        # Register for config updates
        if self._config_updater:
            self._config_updater.register_callback(self._on_config_update)

    async def run(self) -> None:
        """
        Start the polling cycle.

        Runs until stop() is called. Each cycle:
        1. Sleep for poll_interval_s
        2. Call client.poll()
        3. Update state.poll_snapshot
        4. Apply any queued commands
        5. Notify subscribers
        """
        try:
            while not self._shutdown:
                await self._sleep_fn(self._poll_interval_s)

                # Poll the pump
                try:
                    snapshot = await self._client.poll()
                except Exception as e:
                    logger.exception(f"Poll failed with exception: {e}")
                    continue

                # Update poll snapshot and connection state
                old_state = self._state
                self._state = self._update_state_from_poll(self._state, snapshot)

                # Apply any queued commands
                if self._command_queue:
                    self._state = await self._apply_commands(self._state)

                # Notify subscribers of state change
                self._notify_subscribers(old_state, self._state)

        except asyncio.CancelledError:
            logger.debug("Poll loop cancelled")
            raise

    async def stop(self) -> None:
        """
        Gracefully stop the poll loop.

        Sets shutdown flag and waits for the current poll cycle to complete.
        All queued commands are discarded.
        """
        logger.debug("Stopping poll loop")
        self._shutdown = True
        self._command_queue.clear()

    def get_state(self) -> AppState:
        """Return a frozen copy of the current application state."""
        return self._state

    def enqueue_command(self, key: str, value: int | bool) -> None:
        """
        Enqueue a command to be applied to the pump.

        Args:
            key: Register key to write
            value: Value to write

        Raises:
            QueueFullError: If the queue is at capacity (100 commands)
        """
        if len(self._command_queue) >= 100:
            raise QueueFullError("Command queue is full (100 entries)")
        self._command_queue.append(Command(key=key, value=value))

    def on_state_changed(self, callback: Callable[[AppState, AppState], None]) -> None:
        """
        Register a callback to be invoked when state changes.

        Callback signature: callback(old_state: AppState, new_state: AppState) -> None

        Args:
            callback: Function to invoke on state changes
        """
        self._subscribers.append(callback)

    def _update_state_from_poll(self, state: AppState, snapshot: PollSnapshot) -> AppState:
        """
        Update the state with the new poll snapshot and connection state.

        Args:
            state: Current state
            snapshot: New poll snapshot

        Returns:
            New frozen AppState with updated snapshot and connection state
        """
        # Determine connection state based on poll success
        if snapshot.complete:
            new_connection_state = ConnectionState.CONNECTED
        else:
            # Log the failure reason
            for block in snapshot.blocks:
                if block.outcome == Outcome.FAILED and block.reason:
                    block_range = f"{block.spec.table}[{block.spec.start}:{block.spec.start + block.spec.count}]"
                    logger.warning(f"Poll block failed: {block_range} - {block.reason}")
            new_connection_state = ConnectionState.FAILED

        return replace(
            state,
            poll_snapshot=snapshot,
            connection_state=new_connection_state,
            updated_at=datetime.now(UTC),
        )

    async def _apply_commands(self, state: AppState) -> AppState:
        """
        Apply all queued commands via client.write().

        Args:
            state: Current state

        Returns:
            New frozen AppState with updated last_write status
        """
        new_state = state
        while self._command_queue:
            command = self._command_queue.popleft()
            try:
                result = await self._client.write(command.key, command.value)
                # Update last_write status
                new_state = replace(
                    new_state,
                    last_write=LastWrite(
                        key=result.key,
                        attempted_value=result.written,
                        result=result.status,
                        timestamp=datetime.now(UTC),
                    ),
                )
                logger.debug(f"Write {command.key}={command.value} -> {result.status}")
            except Exception as e:
                logger.exception(f"Write {command.key}={command.value} failed: {e}")
                new_state = replace(
                    new_state,
                    last_write=LastWrite(
                        key=command.key,
                        attempted_value=command.value,
                        result="failed",
                        timestamp=datetime.now(UTC),
                    ),
                )
        return new_state

    def _notify_subscribers(self, old_state: AppState, new_state: AppState) -> None:
        """
        Invoke all registered subscribers with state change.

        Args:
            old_state: Previous state
            new_state: New state
        """
        for callback in self._subscribers:
            try:
                callback(old_state, new_state)
            except Exception as e:
                logger.exception(f"Subscriber callback raised exception: {e}")

    def _on_config_update(self, old_config: Config, new_config: Config) -> None:
        """
        Handle config updates (called by ConfigUpdater).

        Args:
            old_config: Previous config
            new_config: New config
        """
        self._config = new_config
        self._poll_interval_s = new_config.control.poll_interval_s
        logger.debug(f"Poll interval updated to {self._poll_interval_s}s")
