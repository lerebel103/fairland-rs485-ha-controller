"""Poll loop: orchestrates periodic pump polling and command application."""

from __future__ import annotations

import asyncio
import contextlib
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
        self._run_task: asyncio.Task[None] | None = None
        self._subscribers: list[Callable[[AppState, AppState], None]] = []

        # Seed ConfigUpdater with initial config before registering callback
        if self._config_updater:
            self._config_updater.update_config(config)
            self._config_updater.register_callback(self._on_config_update)

    async def run(self) -> None:
        """
        Start the polling cycle.

        Runs until stop() is called. Each cycle:
        1. Sleep for poll_interval_s
        2. Check shutdown flag
        3. Call client.poll()
        4. Update state.poll_snapshot
        5. Apply any queued commands
        6. Notify subscribers
        """
        self._shutdown = False  # Reset shutdown flag to allow restart
        self._run_task = asyncio.current_task()
        try:
            while not self._shutdown:
                try:
                    await self._sleep_fn(self._poll_interval_s)
                except asyncio.CancelledError:
                    # Cancelled sleep is treated as shutdown signal
                    break

                # Recheck shutdown after sleep (P10.1)
                if self._shutdown:
                    break

                # Poll the pump
                try:
                    snapshot = await self._client.poll()
                except Exception as e:
                    logger.exception(f"Poll failed with exception: {e}")
                    self._state = replace(
                        self._state,
                        poll_error_count=self._state.poll_error_count + 1,
                    )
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
        finally:
            self._run_task = None

    async def stop(self) -> None:
        """
        Gracefully stop the poll loop.

        Sets shutdown flag, waits for the current poll cycle to complete,
        and waits for any active I/O to finish before returning.
        All queued commands are discarded.
        """
        logger.debug("Stopping poll loop")
        self._shutdown = True
        self._command_queue.clear()

        # Wake any idle sleep and wait for it to finish
        if self._run_task and not self._run_task.done():
            self._run_task.cancel()

            # Wait for the loop to finish with bounded timeout (P10.2)
            with contextlib.suppress(TimeoutError, asyncio.CancelledError):
                await asyncio.wait_for(self._run_task, timeout=5.0)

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
        # Determine connection state: CONNECTED only if complete, else check for transport loss
        # Incomplete snapshots with partial register coverage preserve previous state (P1.3)
        # Only mark FAILED if transport is actually down
        new_connection_state = ConnectionState.CONNECTED if snapshot.complete else state.connection_state

        new_state = replace(
            state,
            poll_snapshot=snapshot,
            connection_state=new_connection_state,
            updated_at=snapshot.taken_at,  # Use snapshot timestamp, not loop time (P1.2)
        )

        # Log failures: both REFUSED (Modbus exceptions) and other failures (P12.2, P12.3)
        poll_error_count = state.poll_error_count
        for block in snapshot.blocks:
            if block.outcome == Outcome.REFUSED and block.exception_code is not None:
                logger.warning(
                    f"Poll block refused: {block.spec.table}[{block.spec.start}:"
                    f"{block.spec.start + block.spec.count}] - "
                    f"exception code {block.exception_code}"
                )
                poll_error_count += 1
            elif block.outcome == Outcome.FAILED:
                reason_msg = f" ({block.reason})" if block.reason else ""
                exc_msg = f" exception code {block.exception_code}" if block.exception_code is not None else ""
                logger.warning(
                    f"Poll block failed: {block.spec.table}[{block.spec.start}:"
                    f"{block.spec.start + block.spec.count}]{reason_msg}{exc_msg}"
                )
                poll_error_count += 1

        return replace(new_state, poll_error_count=poll_error_count)

    async def _apply_commands(self, state: AppState) -> AppState:
        """
        Apply all queued commands via client.write().

        Updates state incrementally after each write (P4.5) rather than
        only at cycle end, so get_state() reflects recent write results.

        Args:
            state: Current state

        Returns:
            New frozen AppState with updated last_write status
        """
        current_state = state
        while self._command_queue:
            command = self._command_queue.popleft()
            try:
                result = await self._client.write(command.key, command.value)
                # Record the original command value, not the encoded written value (P4.1)
                new_state = replace(
                    current_state,
                    last_write=LastWrite(
                        key=result.key,
                        attempted_value=command.value,  # Use command value, not result.written
                        result=result.status,
                        timestamp=datetime.now(UTC),
                    ),
                )
                logger.debug(f"Write {command.key}={command.value} -> {result.status}")
            except Exception as e:
                # Exception path: log at error level with diagnostics (P4.4)
                logger.error(f"Write {command.key}={command.value} raised exception: {type(e).__name__}: {e}")
                new_state = replace(
                    current_state,
                    last_write=LastWrite(
                        key=command.key,
                        attempted_value=command.value,
                        result="failed",
                        timestamp=datetime.now(UTC),
                    ),
                    write_error_count=current_state.write_error_count + 1,
                )
            else:
                # Normal result path: check for failure and log at error level (P4.4)
                if result.status == "failed":
                    logger.error(
                        f"Write {command.key}={command.value} failed: {result.status} "
                        f"(exception_code={result.exception_code})"
                    )
                    new_state = replace(new_state, write_error_count=current_state.write_error_count + 1)

            # Publish each write result before awaiting next command (P4.5)
            self._notify_subscribers(current_state, new_state)
            current_state = new_state

        return current_state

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

        # Atomically refresh the frozen state's ControlSettings (P8.2)
        self._state = replace(
            self._state,
            settings=replace(
                self._state.settings,
                poll_interval_s=new_config.control.poll_interval_s,
                heating_target_c=new_config.control.heating_target_c,
                cooling_target_c=new_config.control.cooling_target_c,
            ),
        )

        logger.debug(f"Poll interval updated to {self._poll_interval_s}s")
