"""What the Home Assistant side consumes from the poll loop, settings store and gateway."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Protocol

from app.modbus.model import Fault


@dataclass(frozen=True, slots=True)
class PollSnapshot:
    taken_at: datetime  # UTC, tz-aware
    duration_s: float
    blocks_ok: int
    blocks_failed: int
    values: Mapping[str, float | int | bool]  # decoded, only keys read this pass
    active_faults: tuple[Fault, ...]  # from decode_faults
    faults_read: bool  # fault block read this pass


class SettingRejectedError(ValueError):
    """The settings store refused a value (for example gateway edits in serial mode); nothing changed."""


class SettingsPort(Protocol):
    gateway_host: str | None
    gateway_port: int
    poll_interval_s: int
    modbus_timeout: float
    modbus_retries: int

    def update(self, **changes: str | int | float) -> None:
        """Apply and schedule debounced persistence. Raise `SettingRejectedError` if the store refuses the value."""
        ...


class GatewayPort(Protocol):
    async def reconnect(self, host: str, port: int) -> None: ...
    async def set_timeout(self, seconds: float) -> None: ...
    def set_retries(self, retries: int) -> None: ...


class CommandRejectedError(Exception):
    """The command queue refused the command (queue full or refused); nothing was queued."""


class CommandPort(Protocol):
    def enqueue_all(self, commands: Sequence[tuple[str, bool | int | float]]) -> None:
        """Queue writes, in order, for the poll loop, all or none. Raise `CommandRejectedError` if not queued."""
        ...
