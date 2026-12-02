"""LogThrottle: first line, suppression window, counts, recovery, independence, safe text."""

from __future__ import annotations

import logging

import pytest

from app.log_throttle import LogThrottle, safe_text
from tests.unit.fakes import FakeClock

LOGGER = "test.throttle"


@pytest.fixture
def clock() -> FakeClock:
    return FakeClock()


@pytest.fixture
def throttle(clock: FakeClock, caplog: pytest.LogCaptureFixture) -> LogThrottle:
    caplog.set_level(logging.DEBUG, logger=LOGGER)
    return LogThrottle(logging.getLogger(LOGGER), suppress_seconds=60.0, clock=clock.monotonic)


def test_first_occurrence_logged_at_requested_level(throttle, caplog):  # L1.1
    throttle.warning("k", "bad %s", "thing")
    throttle.error("e", "worse")
    assert [(r.levelno, r.getMessage()) for r in caplog.records] == [
        (logging.WARNING, "bad thing"),
        (logging.ERROR, "worse"),
    ]


def test_repeat_inside_window_is_suppressed(throttle, clock, caplog):  # L1.2
    throttle.warning("k", "bad")
    clock.advance(59.9)
    throttle.warning("k", "bad")
    assert len(caplog.records) == 1


def test_line_after_window_states_count_and_restarts(throttle, clock, caplog):  # L1.3
    throttle.warning("k", "bad")
    for _ in range(3):
        clock.advance(10)
        throttle.warning("k", "bad")
    clock.advance(30)
    throttle.warning("k", "bad")
    assert caplog.records[-1].getMessage() == "bad (repeated 3 times since last log)"
    clock.advance(60)
    throttle.warning("k", "bad")
    assert caplog.records[-1].getMessage() == "bad"  # nothing suppressed in the new window


def test_clear_logs_recovery_once_with_count(throttle, clock, caplog):  # L2.1
    throttle.warning("k", "bad")
    clock.advance(1)
    throttle.warning("k", "bad")
    throttle.clear("k")
    throttle.clear("k")
    infos = [r for r in caplog.records if r.levelno == logging.INFO]
    assert len(infos) == 1
    assert "1" in infos[0].getMessage()
    assert "k" in infos[0].getMessage()


def test_clear_silent_for_unlogged_condition(throttle, caplog):  # L2.2
    throttle.clear("never")
    throttle.reset("never")
    assert caplog.records == []


def test_reset_is_silent_and_forgets_condition(throttle, caplog):
    throttle.warning("k", "bad")
    throttle.reset("k")
    throttle.clear("k")
    assert len(caplog.records) == 1


def test_recurrence_after_clear_is_first_occurrence(throttle, clock, caplog):  # L2.3
    throttle.warning("k", "bad")
    throttle.clear("k")
    clock.advance(1)
    throttle.warning("k", "bad")
    assert caplog.records[-1].getMessage() == "bad"
    assert caplog.records[-1].levelno == logging.WARNING


def test_info_level_is_throttled(throttle, clock, caplog):
    throttle.info("i", "hello")
    throttle.info("i", "hello")
    assert len(caplog.records) == 1
    assert caplog.records[0].levelno == logging.INFO


def test_keys_are_independent(throttle, clock, caplog):  # L3.1
    throttle.warning("a", "A")
    clock.advance(30)
    throttle.warning("b", "B")
    clock.advance(30)
    throttle.warning("a", "A")  # a's window has passed, b's has not
    throttle.warning("b", "B")
    assert [r.getMessage() for r in caplog.records] == ["A", "B", "A"]


def test_safe_text_truncates_and_escapes():  # L6.1
    assert safe_text("x" * 100) == "x" * 64
    assert safe_text("a\nb\r\x00\x1b[0m\t") == "a\\nb\\r\\x00\\x1b[0m\\t"
    assert safe_text(ValueError("boom\nFAKE line")) == "boom\\nFAKE line"
    assert safe_text("short") == "short"
    assert safe_text("x" * 64) == "x" * 64


def test_safe_text_result_never_exceeds_limit_after_escaping():  # L6.1
    assert safe_text("\n" * 100) == "\\n" * 32
    out = safe_text("\x07" * 200)
    assert len(out) <= 64
    assert out == "\\x07" * 16
    out = safe_text("a" + "\x07" * 200)  # 1 + 4k <= 64 leaves 3 spare characters: no partial escape
    assert len(out) == 61
    assert out == "a" + "\\x07" * 15
    assert len(safe_text("\x1b" * 200, limit=10)) <= 10
    assert safe_text("\x07" * 5, limit=3) == ""


def test_one_hour_outage_is_bounded(throttle, clock, caplog):  # L4.1
    for _ in range(3600):
        throttle.warning("read", "read failed")
        clock.advance(1)
    throttle.clear("read")
    warnings = [r for r in caplog.records if r.levelno == logging.WARNING]
    infos = [r for r in caplog.records if r.levelno == logging.INFO]
    assert len(warnings) <= 61
    assert len(infos) == 1
