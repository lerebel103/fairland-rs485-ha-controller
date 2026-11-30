"""Tests for state management."""

from datetime import UTC, datetime

import pytest

from app.state import AppState, BlockResult, ConnectionState, ControlSettings, LastWrite, PollSnapshot


def test_app_state_is_frozen():
    """Test that AppState is frozen and immutable."""
    settings = ControlSettings(poll_interval_s=10, heating_target_c=28, cooling_target_c=20)
    state = AppState(
        poll_snapshot=None,
        settings=settings,
        connection_state=ConnectionState.CONNECTED,
        last_write=None,
        updated_at=datetime.now(UTC),
    )

    with pytest.raises(Exception):  # dataclass FrozenInstanceError
        state.settings = ControlSettings(poll_interval_s=15, heating_target_c=28, cooling_target_c=20)  # type: ignore


def test_poll_snapshot_is_immutable():
    """Test that PollSnapshot is frozen."""
    snapshot = PollSnapshot(
        values={"temp": 42},
        blocks=(BlockResult(table="coil", start=0, count=48, success=True),),
        taken_at=datetime.now(UTC),
        complete=True,
    )

    with pytest.raises(Exception):  # dataclass FrozenInstanceError
        snapshot.complete = False  # type: ignore


def test_connection_state_enum_values():
    """Test ConnectionState enum has expected values."""
    assert ConnectionState.DISCONNECTED == "disconnected"
    assert ConnectionState.CONNECTING == "connecting"
    assert ConnectionState.CONNECTED == "connected"
    assert ConnectionState.FAILED == "failed"


def test_app_state_with_changed_settings_creates_new_instance():
    """Test that changing settings creates a new frozen AppState."""
    settings1 = ControlSettings(poll_interval_s=10, heating_target_c=28, cooling_target_c=20)
    state1 = AppState(
        poll_snapshot=None,
        settings=settings1,
        connection_state=ConnectionState.CONNECTED,
        last_write=None,
        updated_at=datetime.now(UTC),
    )

    # Create a new state with different settings
    settings2 = ControlSettings(poll_interval_s=15, heating_target_c=30, cooling_target_c=20)
    state2 = AppState(
        poll_snapshot=state1.poll_snapshot,
        settings=settings2,
        connection_state=state1.connection_state,
        last_write=state1.last_write,
        updated_at=datetime.now(UTC),
    )

    assert state1.settings.poll_interval_s == 10
    assert state2.settings.poll_interval_s == 15
    assert state1 is not state2


def test_app_state_timestamps_are_set():
    """Test that AppState timestamps are properly set."""
    now = datetime.now(UTC)
    settings = ControlSettings(poll_interval_s=10, heating_target_c=28, cooling_target_c=20)
    state = AppState(
        poll_snapshot=None,
        settings=settings,
        connection_state=ConnectionState.CONNECTED,
        last_write=None,
        updated_at=now,
    )

    assert state.updated_at == now


def test_last_write_immutability():
    """Test that LastWrite is frozen and immutable."""
    last_write = LastWrite(key="power", attempted_value=1, result="confirmed", timestamp=datetime.now(UTC))

    with pytest.raises(Exception):  # dataclass FrozenInstanceError
        last_write.result = "failed"  # type: ignore


def test_poll_snapshot_values_mapping():
    """Test PollSnapshot holds register values by key."""
    values = {"temp": 85, "running": 1}
    snapshot = PollSnapshot(
        values=values,
        blocks=(BlockResult(table="input", start=0, count=3, success=True),),
        taken_at=datetime.now(UTC),
        complete=True,
    )

    assert snapshot.values["temp"] == 85
    assert snapshot.values["running"] == 1


def test_poll_snapshot_failed_block():
    """Test PollSnapshot can represent failed blocks."""
    block_result = BlockResult(
        table="holding",
        start=0,
        count=3,
        success=False,
        error="Connection timeout",
    )
    snapshot = PollSnapshot(
        values={},  # No values if block failed
        blocks=(block_result,),
        taken_at=datetime.now(UTC),
        complete=False,
    )

    assert snapshot.complete is False
    assert snapshot.blocks[0].success is False
    assert snapshot.blocks[0].error == "Connection timeout"


def test_control_settings_frozen():
    """Test that ControlSettings is frozen."""
    settings = ControlSettings(poll_interval_s=10, heating_target_c=28, cooling_target_c=20)

    with pytest.raises(Exception):  # dataclass FrozenInstanceError
        settings.poll_interval_s = 15  # type: ignore


def test_app_state_with_poll_snapshot():
    """Test AppState with a complete poll snapshot."""
    snapshot = PollSnapshot(
        values={
            "power": 1,
            "running": 1,
            "outlet_temp": 85,
        },
        blocks=(
            BlockResult(table="coil", start=0, count=48, success=True),
            BlockResult(table="input", start=0, count=3, success=True),
        ),
        taken_at=datetime.now(UTC),
        complete=True,
    )

    settings = ControlSettings(poll_interval_s=10, heating_target_c=28, cooling_target_c=20)
    state = AppState(
        poll_snapshot=snapshot,
        settings=settings,
        connection_state=ConnectionState.CONNECTED,
        last_write=None,
        updated_at=datetime.now(UTC),
    )

    assert state.poll_snapshot is not None
    assert state.poll_snapshot.complete is True
    assert state.poll_snapshot.values["power"] == 1
