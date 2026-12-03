"""Runtime state management for the application."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum


class ConnectionState(StrEnum):
    """Current connection state to the gateway."""

    DISCONNECTED = "disconnected"
    CONNECTING = "connecting"
    CONNECTED = "connected"
    FAILED = "failed"


@dataclass(frozen=True, slots=True)
class BlockResult:
    """Result of a single Modbus read block."""

    table: str
    start: int
    count: int
    success: bool
    error: str | None = None


@dataclass(frozen=True, slots=True)
class PollSnapshot:
    """Immutable snapshot of a poll result."""

    values: Mapping[str, int | bool]
    blocks: tuple[BlockResult, ...]
    taken_at: datetime
    complete: bool


@dataclass(frozen=True, slots=True)
class LastWrite:
    """Result of the last attempted write."""

    key: str
    attempted_value: int | bool
    result: str  # "confirmed" | "mismatch" | "failed" | "none"
    timestamp: datetime
    read_back: int | None = None  # raw value the pump reported after the write (confirmed, mismatch)


@dataclass(frozen=True, slots=True)
class ControlSettings:
    """Mutable settings held in AppState (via frozen copy)."""

    poll_interval_s: float
    heating_target_c: float
    cooling_target_c: float


@dataclass(frozen=True, slots=True)
class AppState:
    """Immutable application state snapshot."""

    poll_snapshot: PollSnapshot | None
    settings: ControlSettings
    connection_state: ConnectionState
    last_write: LastWrite | None
    updated_at: datetime
    poll_error_count: int = 0  # Cumulative failed polls
    write_error_count: int = 0  # Cumulative failed writes
