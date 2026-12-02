"""Tests for the poll loop implementation."""

from __future__ import annotations

import asyncio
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
            restore_unit_id=False,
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
