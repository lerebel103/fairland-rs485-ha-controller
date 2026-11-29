"""Registry of board profiles."""

from __future__ import annotations

from collections.abc import Mapping

from app.modbus.boards import mwh298, mwh366
from app.modbus.model import BoardProfile

DEFAULT_BOARD = "mwh366"

PROFILES: Mapping[str, BoardProfile] = {
    mwh366.PROFILE.key: mwh366.PROFILE,
    mwh298.PROFILE.key: mwh298.PROFILE,
}


def get_profile(key: str) -> BoardProfile:
    """The profile for this board key; KeyError listing the known keys otherwise."""
    try:
        return PROFILES[key]
    except KeyError:
        raise KeyError(f"unknown board '{key}'; known boards: {', '.join(PROFILES)}") from None
