"""Tests for the poll loop implementation."""

from __future__ import annotations

import asyncio
import logging
from dataclasses import replace
from datetime import UTC, datetime
from unittest.mock import AsyncMock, MagicMock, Mock

import pytest

from app.config import BrokerConfig, Config, ConfigUpdater, ControlConfig, ModbusConfig
from app.control import PollLoop, QueueFullError
from app.modbus.client import ModbusClient, PollSnapshot, WriteResult, WriteStatus
from app.modbus.model import Table
from app.modbus.readonly_link import BlockResult, BlockSpec, FailReason, Outcome
from app.state import AppState, ConnectionState, ControlSettings


@pytest.fixture
def config() -> Config:
    """Create a test config."""
    return Config(
        broker=BrokerConfig(host="localhost", port=1883, username=None, password=None),
        modbus=ModbusConfig(
            mode="tcp",
            host="localhost",
            port=4196,
            unit_id=1,
            framing="TCP",
            timeout=3,
        ),
        board_profile_key="mwh366",
        control=ControlConfig(poll_interval_s=10.0, heating_target_c=28.0, cooling_target_c=20.0),
    )


@pytest.fixture
def app_state() -> AppState:
    """Create a test app state."""
    return AppState(
        poll_snapshot=None,
        settings=ControlSettings(poll_interval_s=10.0, heating_target_c=28.0, cooling_target_c=20.0),
        connection_state=ConnectionState.DISCONNECTED,
        last_write=None,
        updated_at=datetime.now(UTC),
    )


@pytest.fixture
def mock_client() -> AsyncMock:
    """Create a mock ModbusClient."""
    return AsyncMock(spec=ModbusClient)


@pytest.fixture
def poll_loop(mock_client, config) -> PollLoop:
    """Create a poll loop with mocked dependencies and minimal sleep for testing."""

    async def mock_sleep(seconds: float) -> None:
        await asyncio.sleep(0.001)  # Minimal sleep for testing

    # Create fresh app state for each test
    app_state = AppState(
        poll_snapshot=None,
        settings=ControlSettings(poll_interval_s=10.0, heating_target_c=28.0, cooling_target_c=20.0),
        connection_state=ConnectionState.DISCONNECTED,
        last_write=None,
        updated_at=datetime.now(UTC),
    )

    return PollLoop(
        client=mock_client,
        config=config,
        state=app_state,
        config_updater=None,
        sleep_fn=mock_sleep,
    )


def make_snapshot(values: dict[str, int | bool] | None = None, complete: bool = True) -> PollSnapshot:
    """Helper to create a PollSnapshot."""
    if values is None:
        values = {}

    block_spec = BlockSpec(table=Table.COIL, start=0, count=1, extended=False)
    if complete:
        block_result = BlockResult(
            spec=block_spec,
            outcome=Outcome.OK,
            values=(1,),
        )
        blocks = (block_result,)
    else:
        blocks = (BlockResult(spec=block_spec, outcome=Outcome.FAILED, reason=FailReason.NO_REPLY),)

    return PollSnapshot(
        values=values,
        blocks=blocks,
        taken_at=datetime.now(UTC),
        complete=complete,
    )


class TestPollCycle:
    """Tests for core polling cycle."""

    @pytest.mark.asyncio
    async def test_poll_cycle_completes(self, poll_loop, mock_client):
        """Test that one poll cycle completes and updates state."""
        snapshot = make_snapshot({"power": 1, "mode": 2})
        mock_client.poll.return_value = snapshot

        task = asyncio.create_task(poll_loop.run())
        await asyncio.sleep(0.1)
        await poll_loop.stop()
        await task

        state = poll_loop.get_state()
        assert state.poll_snapshot is not None
        assert state.poll_snapshot.complete
        assert state.connection_state == ConnectionState.CONNECTED

    @pytest.mark.asyncio
    async def test_partial_poll_results(self, poll_loop, mock_client):
        """Test that partial poll results (complete=False) are still handled without changing connection state."""
        snapshot = make_snapshot({"power": 1}, complete=False)
        mock_client.poll.return_value = snapshot

        task = asyncio.create_task(poll_loop.run())
        await asyncio.sleep(0.1)
        await poll_loop.stop()
        await task

        state = poll_loop.get_state()
        assert state.poll_snapshot is not None
        assert not state.poll_snapshot.complete
        # Partial polls preserve previous connection state (incomplete register coverage, not transport loss)
        assert state.connection_state == ConnectionState.DISCONNECTED


class TestStateImmutability:
    """Tests for state immutability."""

    @pytest.mark.asyncio
    async def test_returned_state_is_frozen(self, poll_loop, mock_client):
        """Test that get_state() returns a frozen copy."""
        snapshot = make_snapshot()
        mock_client.poll.return_value = snapshot

        task = asyncio.create_task(poll_loop.run())
        await asyncio.sleep(0.1)
        await poll_loop.stop()
        await task

        state = poll_loop.get_state()
        # Try to modify the frozen state
        with pytest.raises(Exception):  # FrozenInstanceError
            state.connection_state = ConnectionState.DISCONNECTED


class TestSubscribers:
    """Tests for subscriber callbacks."""

    @pytest.mark.asyncio
    async def test_subscribers_invoked_on_poll(self, poll_loop, mock_client):
        """Test that subscribers are invoked after a poll."""
        callback = Mock()
        poll_loop.on_state_changed(callback)

        snapshot = make_snapshot({"power": 1})
        mock_client.poll.return_value = snapshot

        task = asyncio.create_task(poll_loop.run())
        await asyncio.sleep(0.1)
        await poll_loop.stop()
        await task

        # Verify callback was invoked at least once
        callback.assert_called()
        # Get the last call (which should be a poll cycle)
        args = callback.call_args[0]
        old_state, new_state = args
        assert isinstance(old_state, AppState)
        assert isinstance(new_state, AppState)
        # New state should have the updated snapshot
        assert new_state.poll_snapshot is not None
        assert new_state.poll_snapshot.values == {"power": 1}

    @pytest.mark.asyncio
    async def test_multiple_subscribers_all_invoked(self, poll_loop, mock_client):
        """Test that all registered subscribers are invoked."""
        callback1 = Mock()
        callback2 = Mock()
        callback3 = Mock()
        poll_loop.on_state_changed(callback1)
        poll_loop.on_state_changed(callback2)
        poll_loop.on_state_changed(callback3)

        snapshot = make_snapshot()
        mock_client.poll.return_value = snapshot

        task = asyncio.create_task(poll_loop.run())
        await asyncio.sleep(0.1)
        await poll_loop.stop()
        await task

        callback1.assert_called()
        callback2.assert_called()
        callback3.assert_called()

    @pytest.mark.asyncio
    async def test_callback_exception_does_not_stop_loop(self, poll_loop, mock_client):
        """Test that if one callback raises, others are still invoked."""
        callback1 = Mock(side_effect=RuntimeError("Test error"))
        callback2 = Mock()
        poll_loop.on_state_changed(callback1)
        poll_loop.on_state_changed(callback2)

        snapshot = make_snapshot()
        mock_client.poll.return_value = snapshot

        task = asyncio.create_task(poll_loop.run())
        await asyncio.sleep(0.1)
        await poll_loop.stop()
        await task

        callback1.assert_called()
        callback2.assert_called()


class TestCommandQueue:
    """Tests for command enqueueing and processing."""

    def test_enqueue_command(self, poll_loop):
        """Test that a command can be enqueued."""
        poll_loop.enqueue_command("power", 1)
        assert len(poll_loop._command_queue) == 1

    def test_queue_full_raises_error(self, poll_loop):
        """Test that enqueueing to a full queue raises QueueFullError."""
        for i in range(100):
            poll_loop.enqueue_command("register", i % 2)

        with pytest.raises(QueueFullError):
            poll_loop.enqueue_command("register", 1)

    @pytest.mark.asyncio
    async def test_write_application(self, poll_loop, mock_client):
        """Test that queued commands trigger client.write() calls."""
        poll_loop.enqueue_command("power", 1)

        poll_snapshot = make_snapshot()
        mock_client.poll.return_value = poll_snapshot

        write_result = WriteResult(
            key="power",
            status=WriteStatus.CONFIRMED,
            written=1,
            read_back=1,
        )
        mock_client.write.return_value = write_result

        task = asyncio.create_task(poll_loop.run())
        await asyncio.sleep(0.1)
        await poll_loop.stop()
        await task

        mock_client.write.assert_called_once_with("power", 1)
        state = poll_loop.get_state()
        assert state.last_write is not None
        assert state.last_write.result == "confirmed"

    @pytest.mark.asyncio
    async def test_multiple_writes_per_cycle(self, poll_loop, mock_client):
        """Test that all queued commands are applied in one cycle."""
        poll_loop.enqueue_command("power", 1)
        poll_loop.enqueue_command("mode", 2)
        poll_loop.enqueue_command("setpoint", 28)

        poll_snapshot = make_snapshot()
        mock_client.poll.return_value = poll_snapshot

        write_result = WriteResult(
            key="power",
            status=WriteStatus.CONFIRMED,
            written=1,
            read_back=1,
        )
        mock_client.write.return_value = write_result

        task = asyncio.create_task(poll_loop.run())
        await asyncio.sleep(0.1)
        await poll_loop.stop()
        await task

        assert mock_client.write.call_count == 3

    @pytest.mark.asyncio
    async def test_write_failure_recorded(self, poll_loop, mock_client):
        """Test that write failures are recorded in state."""
        poll_loop.enqueue_command("power", 1)

        poll_snapshot = make_snapshot()
        mock_client.poll.return_value = poll_snapshot

        write_result = WriteResult(
            key="power",
            status=WriteStatus.FAILED,
            written=1,
            reason="gateway_error",
        )
        mock_client.write.return_value = write_result

        task = asyncio.create_task(poll_loop.run())
        await asyncio.sleep(0.1)
        await poll_loop.stop()
        await task

        state = poll_loop.get_state()
        assert state.last_write is not None
        assert state.last_write.result == "failed"


class TestDecimalCommands:
    """A decimal value reaches the client unchanged; client errors do not stop the queue (L3.4)."""

    @pytest.mark.asyncio
    async def test_float_reaches_client_unchanged(self, poll_loop, mock_client):
        poll_loop.enqueue_command("target_temp_heating", 28.5)
        mock_client.poll.return_value = make_snapshot()
        mock_client.write.return_value = WriteResult(
            key="target_temp_heating", status=WriteStatus.CONFIRMED, written=28.5, read_back=28.5
        )

        task = asyncio.create_task(poll_loop.run())
        await asyncio.sleep(0.1)
        await poll_loop.stop()
        await task

        mock_client.write.assert_called_once_with("target_temp_heating", 28.5)
        assert isinstance(mock_client.write.call_args.args[1], float)

    @pytest.mark.asyncio
    @pytest.mark.parametrize("error", [ValueError("off step"), PermissionError("unverified")])
    async def test_client_error_is_a_failed_write_and_later_commands_run(self, poll_loop, mock_client, error):
        poll_loop.enqueue_command("target_temp_heating", 28.25)
        poll_loop.enqueue_command("power", True)
        mock_client.poll.return_value = make_snapshot()
        mock_client.write.side_effect = [
            error,
            WriteResult(key="power", status=WriteStatus.CONFIRMED, written=True, read_back=True),
        ]

        task = asyncio.create_task(poll_loop.run())
        await asyncio.sleep(0.1)
        await poll_loop.stop()
        await task

        assert [c.args for c in mock_client.write.call_args_list] == [("target_temp_heating", 28.25), ("power", True)]
        assert poll_loop.get_state().last_write.result == "confirmed"


class TestGracefulShutdown:
    """Tests for graceful shutdown."""

    @pytest.mark.asyncio
    async def test_graceful_shutdown(self, poll_loop, mock_client):
        """Test that stop() shuts down cleanly."""
        snapshot = make_snapshot()
        mock_client.poll.return_value = snapshot

        task = asyncio.create_task(poll_loop.run())
        await asyncio.sleep(0.1)
        await poll_loop.stop()
        await task

        assert poll_loop._shutdown

    @pytest.mark.asyncio
    async def test_shutdown_drains_queue(self, poll_loop, mock_client):
        """Test that queued commands are discarded on shutdown."""
        poll_loop.enqueue_command("power", 1)
        poll_loop.enqueue_command("mode", 2)

        snapshot = make_snapshot()
        mock_client.poll.return_value = snapshot

        task = asyncio.create_task(poll_loop.run())
        await asyncio.sleep(0.0001)  # Minimal wait to let loop start, not poll
        await poll_loop.stop()
        await task

        # Queue should be empty (drained)
        assert len(poll_loop._command_queue) == 0


class TestErrorHandling:
    """Tests for error handling."""

    @pytest.mark.asyncio
    async def test_poll_exception_logged_and_continues(self, poll_loop, mock_client):
        """Test that poll exceptions are caught and logged."""
        mock_client.poll.side_effect = RuntimeError("Connection error")

        callback = Mock()
        poll_loop.on_state_changed(callback)

        task = asyncio.create_task(poll_loop.run())
        await asyncio.sleep(0.2)
        await poll_loop.stop()
        await task

        assert poll_loop._shutdown


class TestConfigUpdates:
    """Tests for config update handling."""

    def test_config_update_callback(self, mock_client, app_state):
        """Test that config updates change poll interval."""
        config_updater = ConfigUpdater()
        poll_loop = PollLoop(
            client=mock_client,
            config=MagicMock(spec=Config),
            state=app_state,
            config_updater=config_updater,
        )

        poll_loop._poll_interval_s = 10.0

        new_config = MagicMock(spec=Config)
        new_config.control.poll_interval_s = 15.0

        old_config = poll_loop._config
        poll_loop._on_config_update(old_config, new_config)

        assert poll_loop._poll_interval_s == 15.0


# ---- review of 2026-12-02: shutdown during I/O, error notification, link loss, concurrent updates ----


class GatedClient:
    """A client whose poll and write can be held open until the test releases them."""

    def __init__(self, snapshot=None, hang=False):
        self.snapshot = snapshot or make_snapshot()
        self.connected = True
        self.closed = 0
        self.polls = 0
        self.writes: list[tuple[str, int | bool]] = []
        self.hang = hang
        self.poll_gate: asyncio.Event | None = None
        self.write_gate: asyncio.Event | None = None
        self.in_poll = asyncio.Event()
        self.in_write = asyncio.Event()
        self.poll_error: Exception | None = None

    async def poll(self, between_blocks=None):
        self.polls += 1
        self.in_poll.set()
        if self.hang:
            await asyncio.Event().wait()
        if self.poll_gate is not None:
            await self.poll_gate.wait()
        if self.poll_error is not None:
            raise self.poll_error
        return self.snapshot

    async def write(self, key, value):
        self.writes.append((key, value))
        self.in_write.set()
        if self.write_gate is not None:
            await self.write_gate.wait()
            self.write_gate = None
        return WriteResult(key=key, status=WriteStatus.CONFIRMED, written=int(value), read_back=int(value))

    def close(self):
        self.closed += 1
        self.connected = False


async def fast_sleep(seconds: float) -> None:
    await asyncio.sleep(0.001)


def make_loop(client, config, state=None, **kw) -> PollLoop:
    state = state or AppState(
        poll_snapshot=None,
        settings=ControlSettings(poll_interval_s=10.0, heating_target_c=28.0, cooling_target_c=20.0),
        connection_state=ConnectionState.DISCONNECTED,
        last_write=None,
        updated_at=datetime.now(UTC),
    )
    kw.setdefault("sleep_fn", fast_sleep)
    return PollLoop(client=client, config=config, state=state, **kw)


def with_interval(config: Config, seconds: float) -> Config:
    from dataclasses import replace

    return replace(config, control=replace(config.control, poll_interval_s=seconds))


class TestShutdownDuringIO:
    async def test_stop_wakes_the_idle_wait_without_polling(self, config):
        client = GatedClient()
        loop = make_loop(client, config, sleep_fn=asyncio.sleep)  # a real 10 s interval
        task = asyncio.create_task(loop.run())
        await asyncio.sleep(0.01)
        started = asyncio.get_running_loop().time()
        await loop.stop()
        await task
        assert asyncio.get_running_loop().time() - started < 1.0
        assert client.polls == 0 and client.closed == 0

    async def test_stop_lets_an_active_poll_finish(self, config):
        client = GatedClient()
        client.poll_gate = asyncio.Event()
        loop = make_loop(client, config)
        task = asyncio.create_task(loop.run())
        await client.in_poll.wait()
        stopping = asyncio.create_task(loop.stop())
        await asyncio.sleep(0.02)
        assert not stopping.done(), "stop() must wait for the active poll, not cancel it"
        client.poll_gate.set()
        await stopping
        await task
        assert loop.get_state().poll_snapshot is client.snapshot
        assert client.polls == 1 and client.closed == 0

    async def test_stop_lets_an_active_write_finish_and_records_it(self, config):
        client = GatedClient()
        client.write_gate = asyncio.Event()
        loop = make_loop(client, config)
        loop.enqueue_command("power_mode", 1)
        task = asyncio.create_task(loop.run())
        await client.in_write.wait()
        stopping = asyncio.create_task(loop.stop())
        await asyncio.sleep(0.02)
        assert not stopping.done(), "stop() must wait for the active write and its read-back"
        client.write_gate.set()
        await stopping
        await task
        last = loop.get_state().last_write
        assert last is not None and (last.key, last.attempted_value, last.result) == (
            "power_mode",
            1,
            WriteStatus.CONFIRMED,
        )
        assert client.closed == 0

    async def test_io_that_outlasts_the_timeout_is_cancelled_and_the_connection_closed(self, config):
        client = GatedClient(hang=True)
        loop = make_loop(client, config, stop_timeout_s=0.05)
        task = asyncio.create_task(loop.run())
        await client.in_poll.wait()
        await loop.stop()
        assert task.done()
        assert client.closed == 1


class TestErrorNotification:
    async def test_a_poll_exception_is_published_to_subscribers(self, config):
        client = GatedClient()
        client.poll_error = RuntimeError("bus down")
        loop = make_loop(client, config)
        seen: list[tuple[int, int]] = []
        loop.on_state_changed(lambda old, new: seen.append((old.poll_error_count, new.poll_error_count)))
        task = asyncio.create_task(loop.run())
        await asyncio.sleep(0.05)
        await loop.stop()
        await task
        assert seen and seen[0] == (0, 1)
        assert all(new == old + 1 for old, new in seen)


class TestConnectionState:
    def connected_state(self):
        return AppState(
            poll_snapshot=None,
            settings=ControlSettings(poll_interval_s=10.0, heating_target_c=28.0, cooling_target_c=20.0),
            connection_state=ConnectionState.CONNECTED,
            last_write=None,
            updated_at=datetime.now(UTC),
        )

    async def run_one_poll(self, loop, client):
        task = asyncio.create_task(loop.run())
        await client.in_poll.wait()
        await asyncio.sleep(0.01)
        await loop.stop()
        await task

    async def test_a_lost_connection_after_a_good_poll_is_failed(self, config):
        client = GatedClient(snapshot=make_snapshot(complete=False))
        client.connected = False  # the client returns failed blocks, it does not raise
        loop = make_loop(client, config, state=self.connected_state())
        await self.run_one_poll(loop, client)
        assert loop.get_state().connection_state == ConnectionState.FAILED

    async def test_an_incomplete_poll_on_a_live_connection_keeps_the_state(self, config):
        client = GatedClient(snapshot=make_snapshot(complete=False))
        loop = make_loop(client, config, state=self.connected_state())
        await self.run_one_poll(loop, client)
        assert loop.get_state().connection_state == ConnectionState.CONNECTED


class TestUpdatesDuringWrites:
    async def test_a_config_update_during_a_write_is_kept(self, config):
        client = GatedClient()
        client.write_gate = asyncio.Event()
        updater = ConfigUpdater()
        loop = make_loop(client, config, config_updater=updater)
        loop.enqueue_command("power_mode", 1)
        task = asyncio.create_task(loop.run())
        await client.in_write.wait()
        updater.update_config(with_interval(config, 15.0))
        client.write_gate.set()
        await asyncio.sleep(0.01)
        await loop.stop()
        await task
        state = loop.get_state()
        assert state.settings.poll_interval_s == 15.0
        assert state.last_write is not None and state.last_write.key == "power_mode"

    async def test_a_config_update_made_by_a_subscriber_is_kept(self, config):
        client = GatedClient()
        updater = ConfigUpdater()
        loop = make_loop(client, config, config_updater=updater)

        def on_change(old, new):
            if new.last_write is not None and new.last_write.key == "power_mode":
                updater.update_config(with_interval(config, 20.0))

        loop.on_state_changed(on_change)
        loop.enqueue_command("power_mode", 1)
        loop.enqueue_command("power", True)
        task = asyncio.create_task(loop.run())
        await asyncio.sleep(0.05)
        await loop.stop()
        await task
        state = loop.get_state()
        assert state.settings.poll_interval_s == 20.0
        assert state.last_write is not None and state.last_write.key == "power"
        assert client.writes == [("power_mode", 1), ("power", True)]


# ---- recurring failure logs are throttled (log-throttling L4.1, L5.1) -----------------------------


class TestThrottledFailureLogs:
    @staticmethod
    def failing_snapshot(blocks: int = 26):
        from app.modbus.client import PollSnapshot as ClientSnapshot
        from app.modbus.model import Table
        from app.modbus.readonly_link import BlockResult, BlockSpec, FailReason, Outcome

        results = tuple(
            BlockResult(BlockSpec(Table.HOLDING, i * 3, 3), Outcome.FAILED, reason=FailReason.CONNECTION_LOST)
            for i in range(blocks)
        )
        return ClientSnapshot(values={}, blocks=results, taken_at=datetime.now(UTC), complete=False)

    async def test_a_one_hour_gateway_outage_logs_at_most_61_lines_and_one_recovery(self, config, caplog):
        from app.log_throttle import LogThrottle
        from tests.unit.fakes import FakeClock

        clock = FakeClock()
        throttle = LogThrottle(logging.getLogger("app.control.poll_loop"), clock=clock.monotonic)
        loop = make_loop(AsyncMock(spec=ModbusClient), config, throttle=throttle)
        loop._client.connected = False
        state = loop.get_state()
        with caplog.at_level(logging.INFO, logger="app.control.poll_loop"):
            for _ in range(3600):  # one failed pass per second, 26 failed blocks each
                state = loop._update_state_from_poll(state, self.failing_snapshot())
                clock.advance(1.0)
            outage_lines = len(caplog.records)
            recovered = self.failing_snapshot(0)
            loop._update_state_from_poll(state, recovered)
        assert 1 <= outage_lines <= 61
        assert len(caplog.records) == outage_lines + 1
        assert state.poll_error_count == 3600 * 26, "every failed block is still counted"

    async def test_a_pass_that_raises_is_logged_once_per_window(self, config, caplog):
        client = AsyncMock(spec=ModbusClient)
        client.poll.side_effect = RuntimeError("bus down")
        loop = make_loop(client, config)
        with caplog.at_level(logging.WARNING, logger="app.control.poll_loop"):
            task = asyncio.create_task(loop.run())
            while client.poll.await_count < 20:
                await asyncio.sleep(0.001)
            await loop.stop()
            await task
        assert [r for r in caplog.records if "Poll failed" in r.getMessage()].__len__() == 1

    async def test_repeated_write_failures_and_exceptions_log_once_per_window(self, config, caplog):
        client = AsyncMock(spec=ModbusClient)
        client.poll.return_value = make_snapshot()
        client.write.side_effect = [
            WriteResult(key="power", status=WriteStatus.FAILED, written=1, reason="gateway_error")
            if i % 2
            else RuntimeError("bus down")
            for i in range(50)
        ]
        loop = make_loop(client, config)
        for _ in range(50):
            loop.enqueue_command("power", True)
        with caplog.at_level(logging.WARNING, logger="app.control.poll_loop"):
            task = asyncio.create_task(loop.run())
            while client.write.await_count < 50:
                await asyncio.sleep(0.001)
            await loop.stop()
            await task
        errors = [r for r in caplog.records if r.levelno >= logging.ERROR]
        assert len(errors) == 2, "one per failure kind"


class TestEnqueueCommands:
    def test_the_whole_plan_is_admitted_or_nothing_is(self, poll_loop):
        for i in range(99):
            poll_loop.enqueue_command("register", i % 2)
        with pytest.raises(QueueFullError):
            poll_loop.enqueue_commands([("power", True), ("operating_mode", 2)])
        assert len(poll_loop._command_queue) == 99
        poll_loop.enqueue_commands([("power", True)])  # exactly one free slot
        assert len(poll_loop._command_queue) == 100


# ---- responsive-controls: commands wake the idle wait (L1.5 to L1.8) ----------------------------


class Sleeper:
    """A sleep_fn that records each duration and blocks until the test releases it."""

    def __init__(self) -> None:
        self.calls: list[float] = []
        self._current: asyncio.Event | None = None

    async def __call__(self, seconds: float) -> None:
        self.calls.append(seconds)
        self._current = asyncio.Event()
        await self._current.wait()

    def release(self) -> None:
        assert self._current is not None
        self._current.set()


class Clock:
    def __init__(self) -> None:
        self.now = 100.0

    def __call__(self) -> float:
        return self.now


async def until(predicate, tries: int = 500) -> None:
    for _ in range(tries):
        if predicate():
            return
        await asyncio.sleep(0.001)
    raise AssertionError("condition not reached")


async def started(config, client=None):
    client = client or GatedClient()
    sleeper, clock = Sleeper(), Clock()
    loop = make_loop(client, config, sleep_fn=sleeper, monotonic=clock)
    task = asyncio.create_task(loop.run())
    return loop, client, sleeper, clock, task


async def finish(loop, task):
    await loop.stop()
    await task


class TestCommandsWakeTheWait:
    async def test_a_command_during_the_wait_is_written_without_a_poll(self, config):
        """L1.5"""
        loop, client, sleeper, clock, task = await started(config)
        await until(lambda: len(sleeper.calls) == 1)
        sleeper.release()  # first interval ends: poll 1
        await until(lambda: client.polls == 1 and len(sleeper.calls) == 2)
        clock.now += 3.0
        loop.enqueue_command("power_mode", 1)
        await until(lambda: client.writes == [("power_mode", 1)])
        assert client.polls == 1
        await until(lambda: len(sleeper.calls) == 3)
        assert sleeper.calls == [10.0, 10.0, pytest.approx(7.0)]  # the next poll keeps its schedule
        assert loop.get_state().last_write.read_back == 1
        await finish(loop, task)

    async def test_a_command_before_the_first_poll_waits_for_it(self, config):
        """L1.6"""
        loop, client, sleeper, _, task = await started(config)
        await until(lambda: len(sleeper.calls) == 1)
        loop.enqueue_command("power", True)
        await asyncio.sleep(0.01)
        assert client.writes == [] and client.polls == 0
        sleeper.release()
        await until(lambda: client.writes == [("power", True)])
        assert client.polls == 1
        await finish(loop, task)

    async def test_a_command_during_the_last_block_of_a_poll_is_written_when_it_ends(self, config):
        """L1.7: a command queued during the last block is written when the poll ends (earlier blocks: L8.1)"""
        client = GatedClient()
        client.poll_gate = asyncio.Event()
        loop, client, sleeper, _, task = await started(config, client)
        await until(lambda: len(sleeper.calls) == 1)
        sleeper.release()
        await until(lambda: client.in_poll.is_set())
        loop.enqueue_command("power_mode", 2)
        assert client.writes == []
        client.poll_gate.set()
        await until(lambda: client.writes == [("power_mode", 2)])
        await until(lambda: len(sleeper.calls) == 2)
        assert sleeper.calls[1] == 10.0
        await finish(loop, task)

    async def test_without_commands_each_wait_is_the_interval(self, config):
        """L1.8"""
        loop, client, sleeper, _, task = await started(config)
        for n in range(1, 4):
            await until(lambda n=n: len(sleeper.calls) == n)
            sleeper.release()
        await until(lambda: client.polls == 3)
        assert sleeper.calls[:3] == [10.0, 10.0, 10.0]
        assert client.writes == []
        await finish(loop, task)

    async def test_a_plan_is_written_in_order_in_one_wake(self, config):
        loop, client, sleeper, _, task = await started(config)
        await until(lambda: len(sleeper.calls) == 1)
        sleeper.release()
        await until(lambda: len(sleeper.calls) == 2)
        loop.enqueue_commands([("power", True), ("operating_mode", 1)])
        await until(lambda: len(client.writes) == 2)
        assert client.writes == [("power", True), ("operating_mode", 1)]
        assert client.polls == 1
        await finish(loop, task)

    async def test_stop_during_a_command_wait_ends_the_loop(self, config):
        loop, client, sleeper, _, task = await started(config)
        await until(lambda: len(sleeper.calls) == 1)
        sleeper.release()
        await until(lambda: len(sleeper.calls) == 2)
        await asyncio.wait_for(finish(loop, task), timeout=1)
        assert client.polls == 1

    async def test_a_wait_that_ran_out_polls_next(self, config):
        loop, client, sleeper, clock, task = await started(config)
        await until(lambda: len(sleeper.calls) == 1)
        sleeper.release()
        await until(lambda: len(sleeper.calls) == 2)
        clock.now += 11.0  # the interval is already over when the command arrives
        loop.enqueue_command("power_mode", 1)
        # The second sleep was never released, so reaching poll 2 proves no further wait was needed.
        await until(lambda: client.polls == 2)
        await until(lambda: client.writes == [("power_mode", 1)])  # written after that poll
        assert sleeper.calls[:2] == [10.0, 10.0]
        await finish(loop, task)


class WritesAdvanceClock(GatedClient):
    def __init__(self, clock, per_write):
        super().__init__()
        self._clock, self._per_write = clock, per_write
        self.writes_at_poll: list[int] = []

    async def poll(self, between_blocks=None):
        self.writes_at_poll.append(len(self.writes))
        return await super().poll(between_blocks)

    async def write(self, key, value):
        self._clock.now += self._per_write
        return await super().write(key, value)


async def test_a_burst_of_commands_does_not_push_the_next_poll_back(config):
    """Safety review of responsive-controls: draining between polls stops when the next poll is due."""
    clock = Clock()
    client = WritesAdvanceClock(clock, per_write=0.3)
    sleeper = Sleeper()
    loop = make_loop(client, config, sleep_fn=sleeper, monotonic=clock)
    task = asyncio.create_task(loop.run())
    await until(lambda: len(sleeper.calls) == 1)
    sleeper.release()
    await until(lambda: client.polls == 1 and len(sleeper.calls) == 2)
    loop.enqueue_commands([("power_mode", n % 4) for n in range(60)])  # 18 s of writes, 10 s interval
    await until(lambda: client.polls == 2)
    await until(lambda: len(client.writes) == 60)  # the rest follow that poll
    written_before_poll = client.writes_at_poll[1]
    assert 0 < written_before_poll < 60  # the poll was not held until the queue emptied
    assert written_before_poll * 0.3 <= 10.0 + 0.3
    await loop.stop()
    await task


# ---- start-to-start schedule (L5.1, L5.3, L5.4) ------------------------------------------------


class SlowPollClient(GatedClient):
    """A poll that takes `poll_s` seconds on the test clock."""

    def __init__(self, clock, poll_s):
        super().__init__()
        self._clock = clock
        self._durations = list(poll_s) if isinstance(poll_s, list) else None
        self._poll_s = poll_s
        self.poll_starts: list[float] = []

    async def poll(self, between_blocks=None):
        self.poll_starts.append(self._clock.now)
        if self._durations is not None:
            self._clock.now += self._durations.pop(0) if self._durations else 0.0
        else:
            self._clock.now += self._poll_s
        return await super().poll(between_blocks)


async def scheduled(config, poll_s, interval=10.0):
    clock, sleeper = Clock(), Sleeper()
    client = SlowPollClient(clock, poll_s)
    loop = make_loop(client, with_interval(config, interval), sleep_fn=sleeper, monotonic=clock)
    task = asyncio.create_task(loop.run())
    return loop, client, sleeper, clock, task


def release_and_advance(sleeper, clock):
    clock.now += sleeper.calls[-1]
    sleeper.release()


class TestStartToStart:
    async def test_the_poll_time_is_not_added_to_the_cycle(self, config):
        """L5.4: a 1.5 s poll at a 10 s interval gives a poll every 10 s."""
        loop, client, sleeper, clock, task = await started_scheduled(config, poll_s=1.5)
        for n in range(1, 4):
            await until(lambda n=n: len(sleeper.calls) == n)
            release_and_advance(sleeper, clock)
        await until(lambda: client.polls == 3)
        assert sleeper.calls[:3] == [10.0, pytest.approx(8.5), pytest.approx(8.5)]
        starts = client.poll_starts
        assert [round(b - a, 6) for a, b in zip(starts, starts[1:], strict=False)] == [10.0, 10.0]
        await finish(loop, task)

    async def test_an_overrun_starts_the_next_poll_at_once_and_does_not_catch_up(self, config):
        """L5.4: a 12 s poll at a 10 s interval: next poll at once, then back to the interval."""
        loop, client, sleeper, clock, task = await started_scheduled(config, poll_s=[12.0, 0.0, 0.0])
        await until(lambda: len(sleeper.calls) == 1)
        release_and_advance(sleeper, clock)  # poll 1 takes 12 s
        await until(lambda: client.polls == 2)  # poll 2 at once, no wait between them
        first, second = client.poll_starts
        assert second - first == pytest.approx(12.0)  # right after the 12 s poll
        await until(lambda: len(sleeper.calls) == 2)
        assert sleeper.calls[1] == pytest.approx(10.0)  # then one full interval after poll 2 started
        await finish(loop, task)

    async def test_a_shorter_interval_during_the_wait_applies_at_once(self, config):
        """L5.3: 10 s to 5 s, 3 s into the wait: the poll is due 2 s later, not 7 s."""
        loop, client, sleeper, clock, task = await started_scheduled(config, poll_s=0.0)
        await until(lambda: len(sleeper.calls) == 1)
        release_and_advance(sleeper, clock)
        await until(lambda: client.polls == 1 and len(sleeper.calls) == 2)
        clock.now += 3.0
        loop._on_config_update(config, with_interval(config, 5.0))
        await until(lambda: len(sleeper.calls) == 3)
        assert sleeper.calls[2] == pytest.approx(2.0)
        await finish(loop, task)

    async def test_a_shorter_interval_already_due_polls_at_once(self, config):
        loop, client, sleeper, clock, task = await started_scheduled(config, poll_s=0.0)
        await until(lambda: len(sleeper.calls) == 1)
        release_and_advance(sleeper, clock)
        await until(lambda: client.polls == 1 and len(sleeper.calls) == 2)
        clock.now += 6.0
        loop._on_config_update(config, with_interval(config, 5.0))
        await until(lambda: client.polls == 2)
        first, second = client.poll_starts
        assert second - first == pytest.approx(6.0)  # polled when the change arrived, not later
        await until(lambda: len(sleeper.calls) == 3)
        assert sleeper.calls[2] == pytest.approx(5.0)  # then the new interval from that poll
        await finish(loop, task)

    async def test_a_longer_interval_during_the_wait_extends_it(self, config):
        loop, client, sleeper, clock, task = await started_scheduled(config, poll_s=0.0, interval=5.0)
        await until(lambda: len(sleeper.calls) == 1)
        release_and_advance(sleeper, clock)
        await until(lambda: client.polls == 1 and len(sleeper.calls) == 2)
        clock.now += 3.0
        loop._on_config_update(config, with_interval(config, 10.0))
        await until(lambda: len(sleeper.calls) == 3)
        assert sleeper.calls[2] == pytest.approx(7.0)
        await finish(loop, task)

    async def test_an_unchanged_interval_does_not_interrupt_the_wait(self, config):
        loop, client, sleeper, clock, task = await started_scheduled(config, poll_s=0.0)
        await until(lambda: len(sleeper.calls) == 1)
        loop._on_config_update(config, config)
        await asyncio.sleep(0.01)
        assert len(sleeper.calls) == 1 and client.polls == 0
        await finish(loop, task)


async def started_scheduled(config, poll_s, interval=10.0):
    return await scheduled(config, poll_s, interval)


class ChangesIntervalDuringPoll(SlowPollClient):
    """Calls the loop's config callback from inside a poll, as a Home Assistant change would."""

    def __init__(self, clock, poll_s, config, new_interval):
        super().__init__(clock, poll_s)
        self.loop = None
        self._config, self._new = config, new_interval

    async def poll(self, between_blocks=None):
        result = await super().poll(between_blocks)
        if len(self.poll_starts) == 1:
            self.loop._on_config_update(self._config, with_interval(self._config, self._new))
        return result


async def _with_change_during_poll(config, poll_s, new_interval):
    clock, sleeper = Clock(), Sleeper()
    client = ChangesIntervalDuringPoll(clock, poll_s, config, new_interval)
    loop = make_loop(client, with_interval(config, 10.0), sleep_fn=sleeper, monotonic=clock)
    client.loop = loop
    task = asyncio.create_task(loop.run())
    return loop, client, sleeper, clock, task


class TestStartToStartReview:
    """Safety review of poll-schedule: L5.1, the lost reschedule, L5.5 and a raising overrun."""

    async def test_a_change_during_a_poll_counts_from_that_poll_start(self, config):
        """L5.1: 10 s to 5 s during a 1.5 s poll: the next wait is 3.5 s."""
        loop, client, sleeper, clock, task = await _with_change_during_poll(config, 1.5, 5.0)
        await until(lambda: len(sleeper.calls) == 1)
        release_and_advance(sleeper, clock)
        await until(lambda: len(sleeper.calls) == 2)
        assert sleeper.calls[1] == pytest.approx(3.5)
        await finish(loop, task)

    async def test_a_change_during_a_long_poll_polls_again_at_once(self, config):
        """L5.1: 10 s to 5 s during a 7 s poll: the next poll is already due."""
        loop, client, sleeper, clock, task = await _with_change_during_poll(config, [7.0, 0.0, 0.0], 5.0)
        await until(lambda: len(sleeper.calls) == 1)
        release_and_advance(sleeper, clock)
        await until(lambda: client.polls >= 2)
        first, second = client.poll_starts[:2]
        assert second - first == pytest.approx(7.0)
        await finish(loop, task)

    async def test_an_interval_change_during_a_command_write_is_not_lost(self, config):
        """L5.3: the change arrives while a command between polls is being written."""

        class WriteChangesInterval(SlowPollClient):
            async def write(self, key, value):
                loop._on_config_update(config, with_interval(config, 5.0))
                return await super().write(key, value)

        clock, sleeper = Clock(), Sleeper()
        client = WriteChangesInterval(clock, 0.0)
        loop = make_loop(client, with_interval(config, 10.0), sleep_fn=sleeper, monotonic=clock)
        task = asyncio.create_task(loop.run())
        await until(lambda: len(sleeper.calls) == 1)
        release_and_advance(sleeper, clock)
        await until(lambda: client.polls == 1 and len(sleeper.calls) == 2)
        clock.now += 1.0
        loop.enqueue_command("power_mode", 1)
        await until(lambda: len(sleeper.calls) == 3)
        assert sleeper.calls[2] == pytest.approx(4.0)  # 5 s from the poll start, 1 s already gone
        await finish(loop, task)

    async def test_an_interval_change_during_a_command_burst_shortens_the_rest_of_it(self, config):
        """L5.3: the deadline follows the interval for every write, not only the first."""

        class WriteChangesInterval(SlowPollClient):
            burst = 0

            async def write(self, key, value):
                if self.polls == 1:
                    self.burst += 1  # writes made before the next poll
                if self.burst == 1:
                    loop._on_config_update(config, with_interval(config, 1.0))
                self._clock.now += 0.3
                return await super().write(key, value)

        clock, sleeper = Clock(), Sleeper()
        client = WriteChangesInterval(clock, 0.0)
        loop = make_loop(client, with_interval(config, 10.0), sleep_fn=sleeper, monotonic=clock)
        task = asyncio.create_task(loop.run())
        await until(lambda: len(sleeper.calls) == 1)
        release_and_advance(sleeper, clock)
        await until(lambda: client.polls == 1 and len(sleeper.calls) == 2)
        for _ in range(20):
            loop.enqueue_command("power_mode", 1)
        await until(lambda: client.polls >= 2)
        assert client.burst == 4  # 1 s of 0.3 s writes before the next poll, not all 20 queued
        await finish(loop, task)

    async def test_a_setpoint_only_update_leaves_the_wait_running(self, config):
        """L5.5: a config change that keeps the interval does not end or restart the wait."""
        loop, client, sleeper, clock, task = await started_scheduled(config, poll_s=0.0)
        await until(lambda: len(sleeper.calls) == 1)
        changed = replace(config, control=replace(config.control, heating_target_c=30.0))
        loop._on_config_update(config, changed)
        await asyncio.sleep(0.01)
        assert len(sleeper.calls) == 1 and client.polls == 0
        assert not sleeper._current.is_set()  # the original wait is still pending
        await finish(loop, task)

    async def test_a_raising_poll_that_overruns_polls_once_more_at_once_without_replaying_writes(self, config):
        """Safety review finding 5."""

        class RaisingSlowPoll(SlowPollClient):
            async def poll(self, between_blocks=None):
                self.poll_starts.append(self._clock.now)
                self.polls += 1
                if self.polls == 1:
                    self._clock.now += 12.0
                    raise RuntimeError("bus error")
                return self.snapshot

        clock, sleeper = Clock(), Sleeper()
        client = RaisingSlowPoll(clock, 0.0)
        loop = make_loop(client, with_interval(config, 10.0), sleep_fn=sleeper, monotonic=clock)
        task = asyncio.create_task(loop.run())
        await until(lambda: len(sleeper.calls) == 1)
        release_and_advance(sleeper, clock)
        await until(lambda: client.polls == 2)
        first, second = client.poll_starts
        assert second - first == pytest.approx(12.0)
        await until(lambda: len(sleeper.calls) == 2)
        assert sleeper.calls[1] == pytest.approx(10.0)
        assert client.writes == []
        await finish(loop, task)


class TestReviewRoundTwo:
    """PR review: poll notification order and an interval change during a raising poll."""

    async def test_a_poll_is_published_once_before_its_queued_writes(self, config):
        """Each write's read-back must come after the poll snapshot, never be replaced by it."""
        client = GatedClient()
        loop = make_loop(client, config)
        events: list[tuple[str, object]] = []

        def on_change(old, new):
            if new.poll_snapshot is not old.poll_snapshot:
                events.append(("poll", None))
            if new.last_write is not old.last_write:
                events.append(("write", new.last_write.key))

        loop.on_state_changed(on_change)
        loop.enqueue_command("power_mode", 1)
        loop.enqueue_command("power", True)
        task = asyncio.create_task(loop.run())
        await until(lambda: client.polls >= 1 and len(client.writes) == 2)
        await asyncio.sleep(0.01)
        await finish(loop, task)
        assert [e[0] for e in events] == ["poll", "write", "write"]

    async def test_an_interval_change_during_a_raising_poll_is_not_lost(self, config):
        class RaisingChange(SlowPollClient):
            async def poll(self, between_blocks=None):
                self.polls += 1
                self.poll_starts.append(self._clock.now)
                if self.polls == 1:
                    loop._on_config_update(config, with_interval(config, 5.0))
                    raise RuntimeError("bus error")
                return self.snapshot

        clock, sleeper = Clock(), Sleeper()
        client = RaisingChange(clock, 0.0)
        loop = make_loop(client, with_interval(config, 10.0), sleep_fn=sleeper, monotonic=clock)
        task = asyncio.create_task(loop.run())
        await until(lambda: len(sleeper.calls) == 1)
        release_and_advance(sleeper, clock)
        await until(lambda: len(sleeper.calls) == 2)
        assert sleeper.calls[1] == pytest.approx(5.0)
        await finish(loop, task)


async def test_commands_arriving_during_the_post_poll_drain_wait_for_the_next_poll(config):
    """Review: a steady stream of commands must not hold the loop in the post-poll drain."""
    clock, sleeper = Clock(), Sleeper()
    holder = []

    class Refilling(GatedClient):
        async def write(self, key, value):
            if len(self.writes) > 20:
                await asyncio.sleep(0)  # let a failing run time out instead of spinning
            holder[0].enqueue_command("power_mode", 1)  # a new command arrives during every write
            clock.now += 20.0  # past the next poll: later drains between polls stop at once
            return await super().write(key, value)

    client = Refilling()
    loop = make_loop(client, config, sleep_fn=sleeper, monotonic=clock)
    holder.append(loop)
    task = asyncio.create_task(loop.run())
    await until(lambda: len(sleeper.calls) == 1)
    sleeper.release()
    await until(lambda: client.polls == 1 and len(sleeper.calls) == 2)
    client.poll_gate = asyncio.Event()
    clock.now += 10.0
    sleeper.release()
    await until(lambda: client.polls == 2)
    loop.enqueue_commands([("power_mode", 0), ("power_mode", 2)])  # arrive during the poll
    first_gate, client.poll_gate = client.poll_gate, asyncio.Event()  # holds poll 3 open
    first_gate.set()
    await until(lambda: client.polls == 3)  # the loop got back to polling
    assert client.writes == [("power_mode", 0), ("power_mode", 2)]  # the refills stay queued
    client.poll_gate.set()
    await finish(loop, task)


# ---- commands-between-blocks: commands are written between the blocks of a poll (L8) ------------


class BlockwiseClient(GatedClient):
    """A client whose poll reads `blocks` blocks and awaits the loop's callback between them, as the real one does.

    Block 0 reads `power`; a key the callback reports as written is read again, like the real client's re-read.
    """

    def __init__(self, blocks: int = 5):
        super().__init__()
        self.blocks = blocks
        self.events: list[tuple] = []
        self.device: dict[str, int | bool] = {"power": False}
        self.on_block = None  # async (poll number, block index) called after each block is read
        self.on_write = None  # async (key, value) called when a write starts
        self.write_outcome = None  # callable(key, value) -> WriteResult or raises
        self.skip_callback_after: int | None = None  # a lost connection: no callback after this block

    async def poll(self, between_blocks=None):
        self.polls += 1
        self.in_poll.set()
        seen = None
        for i in range(self.blocks):
            self.events.append(("block", self.polls, i))
            if i == 0:
                seen = self.device["power"]
            if self.on_block is not None:
                await self.on_block(self.polls, i)
            if self.skip_callback_after is not None and i >= self.skip_callback_after:
                continue
            if i < self.blocks - 1 and between_blocks is not None:
                written = await between_blocks()
                self.events.append(("gap", self.polls, i, tuple(written)))
                if "power" in written:
                    seen = self.device["power"]
        self.events.append(("poll_end", self.polls))
        return make_snapshot({"power": seen})

    async def write(self, key, value):
        self.events.append(("write", key, value))
        if self.on_write is not None:
            await self.on_write(key, value)
        if self.write_outcome is not None:
            return self.write_outcome(key, value)
        self.device[key] = value
        self.writes.append((key, value))
        return WriteResult(key=key, status=WriteStatus.CONFIRMED, written=int(value), read_back=int(value))


async def second_poll(config, client, hook=None):
    """Start a loop on `client`, finish poll 1 and let poll 2 begin with `hook` installed. Returns the handles."""
    loop, client, sleeper, clock, task = await started(config, client)
    await until(lambda: len(sleeper.calls) == 1)
    sleeper.release()
    await until(lambda: ("poll_end", 1) in client.events and len(sleeper.calls) == 2)
    if hook is not None:
        client.on_block = hook(loop)
    sleeper.release()
    return loop, client, sleeper, clock, task


class TestCommandsBetweenBlocks:
    async def test_a_command_queued_during_block_3_is_written_before_block_4(self, config):
        """L8.1"""

        def hook(loop):
            async def on_block(poll, i):
                if poll == 2 and i == 2:
                    loop.enqueue_command("power", True)

            return on_block

        client = BlockwiseClient(blocks=6)
        loop, client, sleeper, _, task = await second_poll(config, client, hook)
        seen = []
        loop.on_state_changed(lambda old, new: seen.append("write" if new.last_write is not old.last_write else "poll"))
        await until(lambda: ("poll_end", 2) in client.events)
        second = [e for e in client.events if len(e) > 1 and e[1] == 2 or e[0] == "write"]
        order = [e[0] if e[0] != "block" else f"b{e[2]}" for e in second if e[0] in ("block", "write", "poll_end")]
        assert order == ["b0", "b1", "b2", "write", "b3", "b4", "b5", "poll_end"]
        await until(lambda: "poll" in seen)
        assert seen == ["write", "poll"]  # the read-back reached the subscribers before the poll ended
        assert loop.get_state().poll_snapshot.values["power"] is True
        await finish(loop, task)

    async def test_a_command_queued_during_the_first_poll_waits_for_it(self, config):
        """L8.2"""
        client = BlockwiseClient(blocks=4)

        async def on_block(poll, i):
            if poll == 1 and i == 1:
                loop.enqueue_command("power", True)

        client.on_block = on_block
        loop, client, sleeper, _, task = await started(config, client)
        await until(lambda: len(sleeper.calls) == 1)
        sleeper.release()
        await until(lambda: ("write", "power", True) in client.events)
        assert client.events.index(("poll_end", 1)) < client.events.index(("write", "power", True))
        await finish(loop, task)

    async def test_commands_queued_before_a_gap_are_written_in_fifo_order_and_later_ones_wait(self, config):
        """L8.3"""
        client = BlockwiseClient(blocks=4)
        extra = []

        async def on_write(key, value):
            if not extra:
                extra.append(1)
                loop.enqueue_command("power_mode", 9)  # arrives while the gap's writes are going on

        client.on_write = on_write

        def hook(lp):
            async def on_block(poll, i):
                if poll == 2 and i == 0:
                    lp.enqueue_commands([("power", True), ("operating_mode", 1), ("power_mode", 2)])

            return on_block

        loop, client, sleeper, _, task = await second_poll(config, client, hook)
        await until(lambda: ("poll_end", 2) in client.events)
        writes = [(e[1], e[2]) for e in client.events if e[0] == "write"]
        assert writes == [("power", True), ("operating_mode", 1), ("power_mode", 2), ("power_mode", 9)]
        gaps = [e for e in client.events if e[0] == "gap" and e[1] == 2]
        assert gaps[0][3] == ("power", "operating_mode", "power_mode") and gaps[1][3] == ("power_mode",)
        await finish(loop, task)

    @pytest.mark.parametrize("outcome", ["mismatch", "failed", "raises"])
    async def test_a_bad_write_is_recorded_and_the_poll_goes_on(self, config, outcome):
        """L8.4"""
        client = BlockwiseClient(blocks=4)

        def write_outcome(key, value):
            if outcome == "raises":
                raise RuntimeError("bus down")
            status = WriteStatus.MISMATCH if outcome == "mismatch" else WriteStatus.FAILED
            return WriteResult(
                key=key,
                status=status,
                written=1,
                read_back=0 if outcome == "mismatch" else None,
                reason=None if outcome == "mismatch" else "no_reply",
            )

        client.write_outcome = write_outcome

        def hook(lp):
            async def on_block(poll, i):
                if poll == 2 and i == 0:
                    lp.enqueue_command("power", True)

            return on_block

        loop, client, sleeper, _, task = await second_poll(config, client, hook)
        await until(lambda: ("poll_end", 2) in client.events)
        state = loop.get_state()
        assert state.last_write.result == ("mismatch" if outcome == "mismatch" else "failed")
        assert state.write_error_count == (0 if outcome == "mismatch" else 1)
        assert [e[2] for e in client.events if e[0] == "block" and e[1] == 2] == [0, 1, 2, 3]
        assert client.writes == [] or outcome == "mismatch"  # nothing is repeated
        assert sum(1 for e in client.events if e[0] == "write") == 1
        await finish(loop, task)

    async def test_the_poll_end_snapshot_holds_the_post_write_reading_and_the_write_is_notified_once(self, config):
        """L8.5, L8.6"""
        client = BlockwiseClient(blocks=4)

        def hook(lp):
            async def on_block(poll, i):
                if poll == 2 and i == 1:
                    lp.enqueue_command("power", True)

            return on_block

        loop, client, sleeper, _, task = await second_poll(config, client, hook)
        notes = []
        loop.on_state_changed(lambda old, new: notes.append(new.last_write is not old.last_write))
        await until(lambda: ("poll_end", 2) in client.events)
        await until(lambda: len(notes) >= 2)
        assert loop.get_state().poll_snapshot.values["power"] is True  # block 0 was read before the write
        assert notes == [True, False]  # one write notification, then the poll's own
        await finish(loop, task)

    async def test_stop_during_the_poll_starts_no_further_command(self, config):
        """L8.7"""
        client = BlockwiseClient(blocks=4)

        def hook(lp):
            async def on_block(poll, i):
                if poll == 2 and i == 1:
                    lp.enqueue_command("power", True)
                    asyncio.create_task(lp.stop())
                    await asyncio.sleep(0)

            return on_block

        loop, client, sleeper, _, task = await second_poll(config, client, hook)
        await asyncio.wait_for(task, timeout=2)
        assert not [e for e in client.events if e[0] == "write"]
        assert ("poll_end", 2) in client.events

    async def test_a_lost_connection_applies_no_command_until_the_poll_ends(self, config):
        """L8.9"""
        client = BlockwiseClient(blocks=5)

        def hook(lp):
            async def on_block(poll, i):
                if poll == 2 and i == 1:
                    client.connected = False
                    client.skip_callback_after = 1
                    lp.enqueue_command("power", True)

            return on_block

        loop, client, sleeper, _, task = await second_poll(config, client, hook)
        await until(lambda: ("write", "power", True) in client.events)
        assert client.events.index(("poll_end", 2)) < client.events.index(("write", "power", True))
        await finish(loop, task)

    async def test_a_poll_lengthened_by_writes_is_followed_at_once_by_the_next(self, config):
        """L8.8"""
        client = BlockwiseClient(blocks=4)
        holder = {}

        async def on_write(key, value):
            holder["clock"].now += 15.0  # the write takes longer than the interval

        client.on_write = on_write

        def hook(lp):
            async def on_block(poll, i):
                if poll == 2 and i == 0:
                    lp.enqueue_command("power", True)

            return on_block

        loop, client, sleeper, clock, task = await started(config, client)
        holder["clock"] = clock
        await until(lambda: len(sleeper.calls) == 1)
        sleeper.release()
        await until(lambda: ("poll_end", 1) in client.events and len(sleeper.calls) == 2)
        client.on_block = hook(loop)
        sleeper.release()
        # Poll 3 ran although the second wait was released only once: no wait followed the overrun
        await until(lambda: ("poll_end", 3) in client.events and len(sleeper.calls) == 3)
        assert client.polls == 3 and sleeper.calls == [10.0, 10.0, 10.0]
        await finish(loop, task)
