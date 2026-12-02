"""Rate-limited logging for conditions that repeat while a failure persists."""

from __future__ import annotations

import logging
import time
from collections.abc import Callable
from dataclasses import dataclass


def safe_text(value: object, limit: int = 64) -> str:
    """Escape control characters so a value cannot forge a log line, then cut to at most `limit` characters.

    Escape sequences are kept whole: a trailing one that does not fit is dropped.
    """
    out: list[str] = []
    used = 0
    for ch in str(value):
        code = ord(ch)
        if ch == "\n":
            piece = "\\n"
        elif ch == "\r":
            piece = "\\r"
        elif ch == "\t":
            piece = "\\t"
        elif code < 0x20 or code == 0x7F:
            piece = f"\\x{code:02x}"
        else:
            piece = ch
        if used + len(piece) > limit:
            break
        out.append(piece)
        used += len(piece)
    return "".join(out)


@dataclass(slots=True)
class _State:
    last_logged: float
    suppressed: int = 0


class LogThrottle:
    """Logs a condition on first occurrence, then at most once per window with a repeat count.

    Keys must be string constants naming the condition, never built from payloads or exception text.
    """

    def __init__(
        self,
        logger: logging.Logger,
        suppress_seconds: float = 60.0,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._logger = logger
        self._window = suppress_seconds
        self._clock = clock
        self._states: dict[str, _State] = {}

    def warning(self, key: str, msg: str, *args: object) -> None:
        self._emit(logging.WARNING, key, msg, args)

    def info(self, key: str, msg: str, *args: object) -> None:
        self._emit(logging.INFO, key, msg, args)

    def error(self, key: str, msg: str, *args: object) -> None:
        self._emit(logging.ERROR, key, msg, args)

    def clear(self, key: str) -> None:
        """Log one info line if the condition was logged; silent otherwise."""
        state = self._states.pop(key, None)
        if state is not None:
            self._logger.info("%s cleared (%d repeats suppressed since last log)", key, state.suppressed)

    def reset(self, key: str) -> None:
        """Forget the condition without logging."""
        self._states.pop(key, None)

    def _emit(self, level: int, key: str, msg: str, args: tuple[object, ...]) -> None:
        now = self._clock()
        state = self._states.get(key)
        if state is None:
            self._states[key] = _State(last_logged=now)
            self._logger.log(level, msg, *args)
            return
        if now - state.last_logged < self._window:
            state.suppressed += 1
            return
        suffix = f" (repeated {state.suppressed} times since last log)" if state.suppressed else ""
        state.last_logged = now
        state.suppressed = 0
        self._logger.log(level, msg + suffix.replace("%", "%%"), *args)
