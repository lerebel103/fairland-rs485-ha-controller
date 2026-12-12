"""Poll loop: orchestrates periodic pump polling and command application."""

from __future__ import annotations

import asyncio
import contextlib
import logging
import time
from collections import deque
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass, replace
from datetime import UTC, datetime

from app.config import Config, ConfigUpdater
from app.log_throttle import LogThrottle, safe_text
from app.modbus.client import ModbusClient
from app.modbus.readonly_link import Outcome
from app.state import AppState, ConnectionState, LastWrite, PollSnapshot

logger = logging.getLogger(__name__)

# Constant keys for the recurring failure paths (spec L3, L4, L5)
POLL_BLOCKS_FAILED = "poll_blocks_failed"
POLL_RAISED = "poll_raised"
WRITE_RAISED = "write_raised"
WRITE_FAILED = "write_failed"


_TIMEOUT, _COMMANDS, _RESCHEDULE = "timeout", "commands", "reschedule"  # why an idle wait ended


class QueueFullError(Exception):
    """Raised when the command queue is full."""

    pass


@dataclass(frozen=True, slots=True)
class Command:
    """A command to be applied to the pump."""

    key: str
    value: int | float | bool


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
        stop_timeout_s: float = 5.0,
        throttle: LogThrottle | None = None,
        monotonic: Callable[[], float] = time.monotonic,
    ):
        """
        Initialize the poll loop.

        Args:
            client: ModbusClient for poll() and write() operations
            config: Initial configuration (poll_interval_s, etc.)
            state: AppState to maintain (mutable internally, frozen externally)
            config_updater: Optional ConfigUpdater to register for config changes
            sleep_fn: Optional async sleep function (for testing; defaults to asyncio.sleep)
            stop_timeout_s: How long stop() lets an active poll or write finish before cancelling it
        """
        self._client = client
        self._throttle = throttle or LogThrottle(logger)
        self._config = config
        self._state = state
        self._config_updater = config_updater
        self._sleep_fn = sleep_fn or asyncio.sleep
        self._command_queue: deque[Command] = deque(maxlen=100)
        self._poll_interval_s = config.control.poll_interval_s
        self._stop_timeout_s = stop_timeout_s
        self._shutdown = False
        self._wake = asyncio.Event()  # set by stop() to end the idle wait between polls
        self._commands_ready = asyncio.Event()  # set by enqueue: ends the wait once a poll has completed (L1.5)
        self._monotonic = monotonic
        self._interval_changed = asyncio.Event()  # set by a config update: re-plan the current wait (L5.3)
        self._cycle_start = 0.0  # monotonic time the current cycle is measured from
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
        1. Wait until the next poll is due (one interval after the previous poll started); queued
           commands are written during the wait, once a first poll has completed
        2. Check shutdown flag
        3. Call client.poll()
        4. Update state.poll_snapshot and notify subscribers
        5. Apply the commands queued during the poll (each write notifies subscribers itself)

        Once a first poll has completed, commands queued during a poll are applied between its
        blocks (L8), so one waits for the block in progress, not for the rest of the pass.
        """
        self._shutdown = False  # Reset shutdown flag to allow restart
        self._wake.clear()
        self._run_task = asyncio.current_task()
        try:
            # Start-to-start schedule (L5): each poll is due one interval after the previous poll
            # started, so the time a poll takes on the bus does not stretch the cycle. An overrun
            # starts the next poll at once; missed slots are not caught up.
            self._cycle_start = self._monotonic()
            next_start = self._cycle_start + self._poll_interval_s
            while not self._shutdown:
                # Wait for the next poll; queued commands are written in between, without a poll (L1.5).
                while (remaining := next_start - self._monotonic()) > 0:
                    woken = await self._idle_wait(remaining)
                    if woken == _COMMANDS:
                        await self._apply_commands(between_polls=True)
                    elif woken != _RESCHEDULE:
                        break
                    if self._shutdown:
                        break
                    # Re-plan from the last start after every wake, so an interval changed while a
                    # command was being written is not lost (L5.3).
                    next_start = self._cycle_start + self._poll_interval_s

                # Recheck shutdown after sleep (P10.1)
                if self._shutdown:
                    break
                await asyncio.sleep(0)  # an overrun goes straight to the next poll: still let others run
                if self._shutdown:
                    break

                # Poll the pump. stop() does not cancel this: an active poll or write runs to the end
                # (bounded by stop_timeout_s) so that a write accepted by the pump keeps its read-back.
                self._cycle_start = self._monotonic()
                next_start = self._cycle_start + self._poll_interval_s
                try:
                    snapshot = await self._client.poll(self._between_blocks)
                except Exception as e:
                    # Taken after the poll: it already holds the writes made between its blocks (L8.6)
                    old_state = self._state
                    self._throttle.error(
                        POLL_RAISED, "Poll failed with exception: %s: %s", type(e).__name__, safe_text(e)
                    )
                    self._state = replace(self._state, poll_error_count=self._state.poll_error_count + 1)
                    self._notify_subscribers(old_state, self._state)
                    # A change of interval during the failed poll counts from its start (L5.1)
                    next_start = self._cycle_start + self._poll_interval_s
                    continue

                self._throttle.clear(POLL_RAISED)
                old_state = self._state  # includes the writes made during the poll, which were notified then (L8.6)

                # Update poll snapshot and connection state; read self._state after the await so a
                # config update received during the poll is kept
                self._state = self._update_state_from_poll(self._state, snapshot)

                # Notify subscribers of the poll once, before its queued writes, so a write's read-back
                # is not replaced by the older snapshot (K8)
                self._notify_subscribers(old_state, self._state)
                if self._command_queue:
                    await self._apply_commands()

                # A change of interval during the poll counts from this poll's start (L5.1)
                next_start = self._cycle_start + self._poll_interval_s

        except asyncio.CancelledError:
            logger.debug("Poll loop cancelled")
        finally:
            self._run_task = None

    async def stop(self) -> None:
        """
        Gracefully stop the poll loop.

        Sets the shutdown flag, wakes the idle wait between polls, and lets an active poll or
        write finish, for at most stop_timeout_s (P10.2). Only if it is still running then is
        the loop cancelled, and the client connection closed so that a half-finished exchange
        cannot be picked up by the next request. All queued commands are discarded.
        """
        logger.debug("Stopping poll loop")
        self._shutdown = True
        self._command_queue.clear()
        self._wake.set()

        task = self._run_task
        if task is None or task.done():
            return
        _, pending = await asyncio.wait({task}, timeout=self._stop_timeout_s)
        if pending:
            logger.warning(f"Poll loop still busy after {self._stop_timeout_s}s; cancelling and closing the connection")
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task
            self._client.close()

    def _commands_may_wake(self) -> bool:
        # Before the first poll there is no state to route commands from: they wait for it (L1.6).
        return self._state.poll_snapshot is not None

    async def _idle_wait(self, duration: float) -> str:
        """Wait `duration`. Returns why it ended: the time ran out or stop() (`_TIMEOUT`), queued
        commands (`_COMMANDS`), or a changed poll interval (`_RESCHEDULE`)."""
        if self._wake.is_set():
            return _TIMEOUT
        self._commands_ready.clear()
        self._interval_changed.clear()
        if self._command_queue and self._commands_may_wake():
            return _COMMANDS
        sleep = asyncio.ensure_future(self._sleep_fn(duration))
        wake = asyncio.ensure_future(self._wake.wait())
        rescheduled = asyncio.ensure_future(self._interval_changed.wait())
        waiters = {sleep, wake, rescheduled}
        commands = None
        if self._commands_may_wake():
            commands = asyncio.ensure_future(self._commands_ready.wait())
            waiters.add(commands)
        try:
            await asyncio.wait(waiters, return_when=asyncio.FIRST_COMPLETED)
        finally:
            for pending in waiters:
                pending.cancel()
            await asyncio.gather(*waiters, return_exceptions=True)
        if self._wake.is_set() or (sleep.done() and not sleep.cancelled()):
            return _TIMEOUT
        if commands is not None and self._command_queue:
            return _COMMANDS
        if self._interval_changed.is_set():
            return _RESCHEDULE
        return _TIMEOUT

    def get_state(self) -> AppState:
        """Return a frozen copy of the current application state."""
        return self._state

    def enqueue_command(self, key: str, value: int | float | bool) -> None:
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
        self._commands_ready.set()

    def enqueue_commands(self, commands: Sequence[tuple[str, int | float | bool]]) -> None:
        """
        Enqueue several commands all-or-nothing.

        Raises:
            QueueFullError: If they do not all fit; nothing is queued then.
        """
        if len(self._command_queue) + len(commands) > 100:
            raise QueueFullError("Command queue is full (100 entries)")
        for key, value in commands:
            self._command_queue.append(Command(key=key, value=value))
        if commands:
            self._commands_ready.set()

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
        # The client reports lost transport as failed blocks rather than raising, so ask it whether
        # the connection is still up: down is FAILED. On a live connection a complete snapshot is
        # CONNECTED and an incomplete one (partial register coverage) keeps the previous state (P1.3).
        if not self._client.connected:
            new_connection_state = ConnectionState.FAILED
        elif snapshot.complete:
            new_connection_state = ConnectionState.CONNECTED
        else:
            new_connection_state = state.connection_state

        new_state = replace(
            state,
            poll_snapshot=snapshot,
            connection_state=new_connection_state,
            updated_at=snapshot.taken_at,  # Use snapshot timestamp, not loop time (P1.2)
        )

        # Count failures: both REFUSED (Modbus exceptions) and other failures (P12.2, P12.3). One
        # throttled line per condition, not one per block: an outage fails every block of every pass.
        poll_error_count = state.poll_error_count
        failures: list[str] = []
        for block in snapshot.blocks:
            if block.outcome == Outcome.REFUSED and block.exception_code is not None:
                failures.append(
                    f"{block.spec.table}[{block.spec.start}:{block.spec.start + block.spec.count}] refused "
                    f"(exception code {block.exception_code})"
                )
                poll_error_count += 1
            elif block.outcome == Outcome.FAILED:
                reason = f" ({block.reason})" if block.reason else ""
                code = f" exception code {block.exception_code}" if block.exception_code is not None else ""
                failures.append(
                    f"{block.spec.table}[{block.spec.start}:{block.spec.start + block.spec.count}] failed{reason}{code}"
                )
                poll_error_count += 1
        if failures:
            self._throttle.warning(
                POLL_BLOCKS_FAILED,
                "Poll: %d of %d block(s) failed, first: %s",
                len(failures),
                len(snapshot.blocks),
                failures[0],
            )
        else:
            self._throttle.clear(POLL_BLOCKS_FAILED)

        return replace(new_state, poll_error_count=poll_error_count)

    async def _between_blocks(self) -> list[str]:
        """Called by client.poll() between two blocks: write what is queued, return the keys attempted."""
        if self._shutdown or not self._command_queue or self._state.poll_snapshot is None:
            return []  # stop() requested, nothing queued, or the first poll (L8.2, L8.7)
        return await self._apply_commands()

    async def _apply_commands(self, between_polls: bool = False) -> list[str]:
        """
        Apply all queued commands via client.write(); returns the keys it attempted.

        Each result is merged into the loop's latest state once its write returns, not into a
        copy taken before the await, so a config update received during the write (or made by a
        subscriber callback) is kept. Each result is published before the next write (P4.5).
        """
        # Only the commands queued now: later arrivals wait for the next drain, so a steady stream
        # cannot hold back the next poll and the availability check.
        pending = len(self._command_queue)
        attempted: list[str] = []
        while self._command_queue and pending > 0:
            pending -= 1
            # Between polls only until the next poll is due, recomputed before each write so an
            # interval change made during a write applies to the rest of the burst.
            if between_polls and self._monotonic() >= self._cycle_start + self._poll_interval_s:
                return attempted  # the rest follows that poll
            command = self._command_queue.popleft()
            attempted.append(command.key)
            failed = False
            try:
                result = await self._client.write(command.key, command.value)
            except Exception as e:
                # Exception path: log at error level with diagnostics (P4.4)
                self._throttle.error(
                    WRITE_RAISED,
                    "Write %s=%s raised exception: %s: %s",
                    command.key,
                    command.value,
                    type(e).__name__,
                    safe_text(e),
                )
                key, status, failed, read_back = command.key, "failed", True, None
            else:
                key, status = result.key, result.status
                read_back = result.read_back if status in ("confirmed", "mismatch") else None
                logger.debug(f"Write {command.key}={command.value} -> {result.status}")
                if result.status == "failed":
                    # Normal failure path: log at error level (P4.4)
                    self._throttle.error(
                        WRITE_FAILED,
                        "Write %s=%s failed: %s (exception_code=%s)",
                        command.key,
                        command.value,
                        result.status,
                        result.exception_code,
                    )
                    failed = True

            before = self._state
            # Record the original command value, not the encoded written value (P4.1)
            after = replace(
                before,
                last_write=LastWrite(
                    key=key,
                    attempted_value=command.value,
                    result=status,
                    timestamp=datetime.now(UTC),
                    read_back=read_back,
                ),
                write_error_count=before.write_error_count + (1 if failed else 0),
            )
            self._state = after
            self._notify_subscribers(before, after)
        return attempted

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
        if new_config.control.poll_interval_s != self._poll_interval_s:
            self._poll_interval_s = new_config.control.poll_interval_s
            self._interval_changed.set()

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
