"""The write-check run and command line (write-check W1, W3-W6, W8). No network, no hardware."""

from __future__ import annotations

import asyncio
import io
import json
from dataclasses import replace
from datetime import UTC, datetime

import pytest
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from app.modbus.boards import PROFILES, mwh298, mwh366
from app.modbus.codec import encode
from app.modbus.model import Table
from app.modbus.write_check import (
    CANDIDATES,
    EXIT_INCOMPLETE,
    EXIT_INTERRUPTED,
    EXIT_NOT_RESTORED,
    EXIT_NOT_STARTED,
    EXIT_OK,
    CandidateCheck,
    ManualAction,
    RestoreCheck,
    RunEnd,
    ValueCheck,
    ValueResult,
    WriteCheckRun,
    block_spec,
    candidate_error,
    estimate_s,
    exit_status,
    full_range,
    main,
    planned_writes,
    run_write_check,
    values_to_test,
    write_targets,
)
from app.modbus.write_check_link import WriteCheckLink
from tests.unit.fakes import FakeClock
from tests.unit.fakes_write_check import FakePump, image_from

M366 = mwh366.PROFILE
C, H = Table.COIL, Table.HOLDING
ORIGINAL = {
    "power": 0,
    "operating_mode": 0,
    "power_mode": 0,
    "target_temp_auto": 112,
    "target_temp_heating": 112,
    "target_temp_cooling": 100,
}


def pump_for(profile=M366, values=None, **kw) -> tuple[FakePump, FakeClock]:
    clock = FakeClock()
    return FakePump(clock, image_from(profile, ORIGINAL | (values or {})), **kw), clock


def link_for(pump, clock, profile=M366, keys=CANDIDATES, order_matched=False) -> WriteCheckLink:
    return WriteCheckLink(
        pump,
        unit_id=1,
        read_blocks=frozenset(block_spec(profile, profile.register(k)) for k in keys),
        write_targets=write_targets(profile, keys),
        min_gap_s=0.06,
        sleep=clock.sleep,
        monotonic=clock.monotonic,
        order_matched=order_matched,
    )


def go(pump, clock, keys=CANDIDATES, profile=M366, order_matched=False, reopen=None, should_stop=lambda: False):
    link = link_for(pump, clock, profile, keys, order_matched)
    return asyncio.run(
        run_write_check(
            link,
            profile=profile,
            keys=keys,
            settle_s=5,
            should_stop=should_stop,
            reopen=reopen,
            sleep=clock.sleep,
            now=lambda: datetime(2026, 12, 3, tzinfo=UTC),
        )
    )


def by_key(run, key) -> CandidateCheck:
    return next(c for c in run.candidates if c.key == key)


def address(key, profile=M366):
    r = profile.register(key)
    return (r.table, r.address)


# ---- W1: candidate set ----------------------------------------------------


def test_candidate_set_is_pinned():
    """Widening this set needs an approved OpenSpec change."""
    assert CANDIDATES == (
        "power",
        "operating_mode",
        "power_mode",
        "target_temp_auto",
        "target_temp_heating",
        "target_temp_cooling",
    )


@pytest.mark.parametrize("key", ["unit_id", "forced_defrost", "factory_reset", "pump_mode", "inlet_temp"])
def test_forbidden_keys_are_not_candidates(key):
    assert key not in CANDIDATES
    assert "not a write-check candidate" in (candidate_error(M366, key) or "")


@pytest.mark.parametrize("profile", PROFILES.values(), ids=list(PROFILES))
def test_every_candidate_is_checkable_on_both_profiles(profile):
    for key in CANDIDATES:
        assert candidate_error(profile, key) is None


@pytest.mark.parametrize("profile", PROFILES.values(), ids=list(PROFILES))
def test_no_candidate_is_outside_device_writable_registers(profile):
    for key in CANDIDATES:
        register = profile.register(key)
        assert register.device_writable
        assert register.table in (C, H)


def test_a_key_the_profile_marks_not_writable_is_refused():
    registers = tuple(
        replace(r, device_writable=False, app_writable=False) if r.key == "power_mode" else r for r in M366.registers
    )
    profile = replace(M366, registers=registers)
    assert "device-writable" in (candidate_error(profile, "power_mode") or "")


def test_the_controller_write_gate_is_unchanged():
    """The program never relies on, or opens, the controller's gate: unverified profiles still refuse."""
    from app.modbus.model import Verification

    unverified = replace(M366, verification=Verification.UNVERIFIED)
    for key in CANDIDATES:
        with pytest.raises(PermissionError):
            encode(unverified, key, 1)
        with pytest.raises(PermissionError):
            encode(mwh298.PROFILE, key, 1)


def test_run_refuses_a_non_candidate_before_sending():
    pump, clock = pump_for()
    link = link_for(pump, clock, keys=("power_mode",))
    with pytest.raises(ValueError):
        asyncio.run(run_write_check(link, profile=M366, keys=("power_mode", "unit_id"), settle_s=0))
    assert pump.calls == []


# ---- W3.2: test values -----------------------------------------------------


@pytest.mark.parametrize(("original", "expected"), [(0, (1,)), (1, (0,))])
def test_power_goes_to_the_opposite(original, expected):
    assert values_to_test(M366.register("power"), original) == expected


def test_modes_try_every_other_value_ascending():
    assert values_to_test(M366.register("power_mode"), 1) == (0, 2, 3)
    assert values_to_test(M366.register("operating_mode"), 0) == (1, 2)


@pytest.mark.parametrize("key", ["target_temp_auto", "target_temp_heating", "target_temp_cooling"])
def test_setpoints_sweep_their_whole_range(key):
    register = M366.register(key)
    values = values_to_test(register, register.raw_min + 2)
    assert values[0] == register.raw_min
    assert values[-1] == register.raw_max
    assert register.raw_min + 2 not in values
    assert list(values) == sorted(values)
    assert all((v - register.raw_min) % register.raw_step == 0 for v in values)
    assert len(values) == len(full_range(register)) - 1


def test_plan_size_and_estimate():
    assert planned_writes(M366, CANDIDATES) == 1 + 2 + 3 + 28 + 22 + 18
    assert 6 * 60 < estimate_s(M366, CANDIDATES, 5) < 9 * 60


# ---- W3: the sequence -------------------------------------------------------


def test_all_confirmed_and_restored():
    pump, clock = pump_for()
    before = dict(pump.image)
    run = go(pump, clock)
    assert run.end is RunEnd.COMPLETE
    assert [c.summary for c in run.candidates] == ["all confirmed"] * len(CANDIDATES)
    assert all(c.restore is not None and c.restore.confirmed for c in run.candidates)
    assert pump.image == before
    assert exit_status(run) == EXIT_OK
    assert len(pump.writes()) == planned_writes(M366, CANDIDATES) + len(CANDIDATES)


def test_writes_only_reach_candidate_addresses():
    pump, clock = pump_for()
    go(pump, clock)
    targets = {(("write_coil" if t is C else "write_register"), a) for t, a in map(address, CANDIDATES)}
    assert {(name, addr) for name, addr, _ in pump.writes()} <= targets


def test_each_value_is_read_twice_with_the_settle_between():
    pump, clock = pump_for()
    go(pump, clock, keys=("power",))
    names = [c[0] for c in pump.calls]
    assert names == ["read_coils", "write_coil", "read_coils", "read_coils", "write_coil", "read_coils"]
    assert 5 in clock.sleeps


def test_the_original_is_restored_after_each_candidate_before_the_next():
    pump, clock = pump_for()
    go(pump, clock, keys=("power_mode", "operating_mode"))
    writes = [(a, v) for _, a, v in pump.writes()]
    assert writes == [(1, 1), (1, 2), (1, 3), (1, 0), (0, 1), (0, 2), (0, 0)]


def test_a_refused_value_is_an_answer_and_the_next_is_tried():
    pump, clock = pump_for(refuse=lambda t, a, v: 2 if (t, a, v) == (H, 1, 2) else None)
    run = go(pump, clock, keys=("power_mode",))
    results = [(v.raw, v.result) for v in by_key(run, "power_mode").values]
    assert results == [(1, ValueResult.CONFIRMED), (2, ValueResult.REFUSED), (3, ValueResult.CONFIRMED)]
    assert by_key(run, "power_mode").values[1].exception_code == 2
    assert by_key(run, "power_mode").summary == "partly confirmed"
    assert exit_status(run) == EXIT_INCOMPLETE


def test_a_value_overwritten_after_the_settle_is_a_mismatch():
    pump, clock = pump_for(revert_on_read={(H, 1): 1})
    run = go(pump, clock, keys=("power_mode",))
    first = by_key(run, "power_mode").values[0]
    assert (first.result, first.read_now, first.read_settled) == (ValueResult.MISMATCH, 1, 0)


def test_an_acknowledged_but_ignored_write_is_a_mismatch():
    pump, clock = pump_for(drop_writes={(H, 1, 3)})
    run = go(pump, clock, keys=("power_mode",))
    last = by_key(run, "power_mode").values[-1]
    assert (last.raw, last.result, last.read_now, last.read_settled) == (
        3,
        ValueResult.MISMATCH,
        2,
        2,
    )  # still the previous value


def test_a_failed_first_read_skips_the_candidate_with_nothing_written():
    pump, clock = pump_for(fail_at={0: "no_reply"})
    run = go(pump, clock, keys=("power_mode", "operating_mode"))
    assert by_key(run, "power_mode").summary == "skipped"
    assert "first read failed" in (by_key(run, "power_mode").skipped_reason or "")
    assert ("write_register", 1, 1) not in pump.writes()
    assert by_key(run, "operating_mode").summary == "all confirmed"


def test_an_original_outside_the_map_is_not_touched():
    pump, clock = pump_for(values={"target_temp_auto": 0})
    run = go(pump, clock, keys=("target_temp_auto",))
    assert "outside the map's range" in (by_key(run, "target_temp_auto").skipped_reason or "")
    assert pump.writes() == []
    assert exit_status(run) == EXIT_INCOMPLETE


def test_a_neighbour_change_is_recorded_as_a_side_effect():
    def after(p, t, a, v):
        if (t, a) == (H, 0):
            p.image[(H, 2)] = 120

    pump, clock = pump_for(after_write=after)
    run = go(pump, clock, keys=("operating_mode",))
    first = by_key(run, "operating_mode").values[0]
    assert first.result is ValueResult.CONFIRMED
    assert [(e.name, e.before, e.after) for e in first.side_effects] == [("target_temp_auto", 112, 120)]


def test_a_neighbour_left_changed_after_restore_is_a_manual_action():
    def after(p, t, a, v):
        if (t, a) == (H, 0):
            p.image[(H, 2)] = 120

    pump, clock = pump_for(after_write=after)
    run = go(pump, clock, keys=("operating_mode", "power_mode"))
    restore = by_key(run, "operating_mode").restore
    assert restore is not None and restore.confirmed
    assert [(e.name, e.before, e.after) for e in restore.left_changed] == [("target_temp_auto", 112, 120)]
    assert run.manual_actions == (ManualAction("target_temp_auto", H, 2, 112, 120),)
    assert by_key(run, "power_mode").summary == "skipped"  # the run stops testing
    assert exit_status(run) == EXIT_NOT_RESTORED


def test_a_failed_restore_still_reports_a_neighbour_left_changed():
    def after(p, t, a, v):
        if (t, a) == (H, 0):
            p.image[(H, 2)] = 120

    pump, clock = pump_for(after_write=after, refuse=lambda t, a, v: 3 if (t, a, v) == (H, 0, 0) else None)
    run = go(pump, clock, keys=("operating_mode",))
    restore = by_key(run, "operating_mode").restore
    assert restore is not None and not restore.confirmed
    assert [(e.name, e.before, e.after) for e in restore.left_changed] == [("target_temp_auto", 112, 120)]
    assert ManualAction("target_temp_auto", H, 2, 112, 120) in run.manual_actions
    assert exit_status(run) == EXIT_NOT_RESTORED


def test_rtu_reads_after_a_timeout_cannot_confirm():
    # Requests: 0 read, 1 write 1, 2 read (timeout), 3 read settled, ...
    pump, clock = pump_for(fail_at={2: "no_reply"})
    run = go(pump, clock, keys=("power_mode",), order_matched=True)
    values = by_key(run, "power_mode").values
    assert all(v.result is not ValueResult.CONFIRMED for v in values)
    assert exit_status(run) == EXIT_NOT_RESTORED  # the restore cannot be confirmed either


# ---- W3.7: the pump runs while the others are tested --------------------------


def test_a_stopped_pump_is_switched_on_first_and_off_last():
    pump, clock = pump_for()  # power 0
    run = go(pump, clock, keys=("power_mode", "power"))
    writes = [(n[6:], a, v) for n, a, v in pump.writes()]
    assert writes == [("coil", 0, 1), *(("register", 1, v) for v in (1, 2, 3, 0)), ("coil", 0, 0)]
    power = by_key(run, "power")
    assert [(v.raw, v.result) for v in power.values] == [(1, ValueResult.CONFIRMED)]
    assert power.restore is not None and power.restore.confirmed
    assert pump.image[(C, 0)] == 0
    assert [c.key for c in run.candidates] == ["power_mode", "power"]  # the order asked for
    assert exit_status(run) == EXIT_OK


def test_a_running_pump_is_switched_off_last_and_back_on():
    pump, clock = pump_for(values={"power": 1})
    run = go(pump, clock, keys=("power", "power_mode"))
    writes = [(n[6:], a, v) for n, a, v in pump.writes()]
    assert writes == [*(("register", 1, v) for v in (1, 2, 3, 0)), ("coil", 0, 0), ("coil", 0, 1)]
    assert pump.image[(C, 0)] == 1
    assert exit_status(run) == EXIT_OK


def test_an_interrupt_while_running_restores_the_register_then_power():
    pump, clock = pump_for()
    run = go(pump, clock, keys=("power", "power_mode"), should_stop=lambda: len(pump.writes()) >= 2)
    writes = [(n[6:], a, v) for n, a, v in pump.writes()]
    assert writes == [("coil", 0, 1), ("register", 1, 1), ("register", 1, 0), ("coil", 0, 0)]
    assert (pump.image[(C, 0)], pump.image[(H, 1)]) == (0, 0)
    assert exit_status(run) == EXIT_INTERRUPTED


def test_a_refused_power_on_skips_the_others():
    pump, clock = pump_for(refuse=lambda t, a, v: 2 if (t, a) == (C, 0) else None)
    run = go(pump, clock, keys=("power", "power_mode"))
    assert by_key(run, "power").values[0].result is ValueResult.REFUSED
    assert by_key(run, "power").restore is None
    assert by_key(run, "power_mode").summary == "skipped"
    assert "switched on" in (by_key(run, "power_mode").skipped_reason or "")
    assert pump.writes() == [("write_coil", 0, 1)]


def test_a_power_on_that_does_not_take_skips_the_others_and_restores_power():
    pump, clock = pump_for(drop_writes={(C, 0, 1)})
    run = go(pump, clock, keys=("power", "power_mode"))
    assert by_key(run, "power").values[0].result is ValueResult.MISMATCH
    assert by_key(run, "power_mode").summary == "skipped"
    assert [w for w in pump.writes() if w[0] == "write_register"] == []
    assert by_key(run, "power").restore is not None


def test_power_alone_is_tested_like_any_candidate():
    pump, clock = pump_for()
    run = go(pump, clock, keys=("power",))
    assert [(n, v) for n, _, v in pump.writes()] == [("write_coil", 1), ("write_coil", 0)]
    assert exit_status(run) == EXIT_OK


# ---- W4, W5: restore and stopping ------------------------------------------


def test_an_unexpected_error_mid_sweep_restores_and_reports():
    def boom(p, t, a, v):
        if (t, a, v) == (H, 1, 2):
            raise RuntimeError("odd reply")

    pump, clock = pump_for(after_write=boom)
    run = go(pump, clock, keys=("power_mode", "operating_mode"))
    assert pump.image[(H, 1)] == 0
    check = by_key(run, "power_mode")
    assert check.restore is not None and check.restore.confirmed
    assert "unexpected error (RuntimeError: odd reply)" in (check.skipped_reason or "")
    assert by_key(run, "operating_mode").summary == "skipped"
    assert run.end is RunEnd.ABORTED_ERROR
    assert run.errors == ("RuntimeError: odd reply",)
    assert exit_status(run) == EXIT_INCOMPLETE


def test_an_unexpected_error_while_running_still_switches_power_off():
    def boom(p, t, a, v):
        if (t, a, v) == (H, 1, 1):
            raise RuntimeError("odd reply")

    pump, clock = pump_for(after_write=boom)
    run = go(pump, clock, keys=("power", "power_mode"))
    assert (pump.image[(C, 0)], pump.image[(H, 1)]) == (0, 0)
    assert exit_status(run) == EXIT_INCOMPLETE


def test_an_unexpected_error_in_the_restore_is_a_manual_action():
    def boom(p, t, a, v):
        if (t, a, v) == (H, 1, 0):
            raise RuntimeError("odd reply")

    pump, clock = pump_for(after_write=boom)
    run = go(pump, clock, keys=("power_mode",))
    assert run.manual_actions == (ManualAction("power_mode", H, 1, 0, None),)
    assert exit_status(run) == EXIT_NOT_RESTORED


def test_an_unexpected_error_in_the_first_read_writes_nothing():
    pump, clock = pump_for()
    link = link_for(pump, clock, keys=("power_mode",))

    async def broken(spec):
        raise RuntimeError("bad")

    link.read_block = broken  # type: ignore[method-assign]
    run = asyncio.run(run_write_check(link, profile=M366, keys=("power_mode",), settle_s=0, sleep=clock.sleep))
    assert pump.writes() == []
    assert "unexpected error" in (by_key(run, "power_mode").skipped_reason or "")


def test_a_restore_applied_late_is_confirmed_by_one_more_read():
    pump, clock = pump_for(late={(H, 1, 0): 2})
    run = go(pump, clock, keys=("power_mode",))
    restore = by_key(run, "power_mode").restore
    assert restore is not None and restore.confirmed
    assert [w for w in pump.writes() if w[2] == 0] == [("write_register", 1, 0)]  # one restore write
    assert exit_status(run) == EXIT_OK


def test_a_silent_drop_before_the_restore_uses_the_reconnect():
    # power_mode: 0 read, then 3 values x (write, read, read) = 9 more requests; drop after the last read.
    pump, clock = pump_for(drop_after_calls=10)
    at_reopen: list[int] = []

    async def reopen():
        pump.connected = True
        pump.drop_after_calls = None
        at_reopen.append(len(clock.sleeps))
        return link_for(pump, clock, keys=("power_mode",))

    run = go(pump, clock, keys=("power_mode",), reopen=reopen)
    assert run.reconnected
    assert clock.sleeps[at_reopen[0]] == pytest.approx(0.06)  # the first wait on the new link is the board gap
    restore = by_key(run, "power_mode").restore
    assert restore is not None and restore.confirmed
    assert exit_status(run) == EXIT_OK


def test_two_failures_in_a_row_stop_testing_and_restore():
    pump, clock = pump_for(fail_at={2: "no_reply", 3: "no_reply"})
    # Requests: 0 read, 1 write 1, 2 read-back (no reply), 3 write 2 (no reply): two in a row.
    run = go(pump, clock, keys=("power_mode", "operating_mode"))
    check = by_key(run, "power_mode")
    assert [(v.raw, v.result) for v in check.values] == [(1, ValueResult.FAILED), (2, ValueResult.FAILED)]
    assert check.restore is not None and check.restore.confirmed
    assert pump.image[(H, 1)] == 0
    assert run.end is RunEnd.ABORTED_FAILURES
    assert by_key(run, "operating_mode").summary == "skipped"
    assert ("write_register", 0, 1) not in pump.writes()
    assert exit_status(run) == EXIT_INCOMPLETE


def test_an_interrupt_stops_test_writes_and_restores():
    pump, clock = pump_for()
    run = go(pump, clock, keys=("power_mode", "operating_mode"), should_stop=lambda: len(pump.writes()) >= 1)
    assert [v.raw for v in by_key(run, "power_mode").values] == [1]
    assert pump.image[(H, 1)] == 0
    assert run.end is RunEnd.INTERRUPTED
    assert exit_status(run) == EXIT_INTERRUPTED


def test_a_stop_during_the_bus_gap_sends_no_test_write():
    pump, clock = pump_for()
    calls = []

    def stop():
        calls.append(1)
        return len(calls) >= 3  # begin, before the sweep write, then the recheck after the gap

    run = go(pump, clock, keys=("power_mode",), should_stop=stop)
    assert pump.writes() == []
    assert run.end is RunEnd.INTERRUPTED
    assert exit_status(run) == EXIT_INTERRUPTED


def _reopen_for(pump, clock):
    async def reopen():
        pump.connected = True
        return link_for(pump, clock, keys=("power_mode",))

    return reopen


def test_a_drop_before_the_restore_was_applied_is_a_manual_action_with_no_second_write():
    """W4.1, W4.4: the restore is written at most once; after the reconnect it is only re-read."""
    # Requests: 0 read, 1..9 the sweep, 10 the restore write (lost, not applied), then reconnect and re-read.
    pump, clock = pump_for(fail_at={10: "lost"})
    run = go(pump, clock, keys=("power_mode",), reopen=_reopen_for(pump, clock))
    assert run.reconnected
    restore = by_key(run, "power_mode").restore
    assert restore is not None and not restore.confirmed
    assert restore.reason == (
        "connection lost during the restore (restore write connection_lost); re-read after reconnecting shows 3"
    )  # the first write's outcome stays in the report (review finding 3)
    assert run.manual_actions == (ManualAction("power_mode", H, 1, 0, 3),)
    assert [w for w in pump.writes() if w == ("write_register", 1, 0)] == [("write_register", 1, 0)]
    assert exit_status(run) == EXIT_NOT_RESTORED


def test_a_drop_after_the_restore_was_applied_is_confirmed_by_the_re_read():
    """W4.4: lost only in its read-back; the re-read shows the original, and the report says how."""
    pump, clock = pump_for(fail_at={11: "lost"})
    run = go(pump, clock, keys=("power_mode",), reopen=_reopen_for(pump, clock))
    restore = by_key(run, "power_mode").restore
    assert restore is not None and restore.confirmed
    assert "confirmed by a re-read after reconnecting (restore write acknowledged)" == restore.reason
    assert [w for w in pump.writes() if w == ("write_register", 1, 0)] == [("write_register", 1, 0)]
    assert pump.image[(H, 1)] == 0
    assert exit_status(run) == EXIT_OK  # every value confirmed and the register restored


def test_the_re_read_after_a_reconnect_waits_the_settle_time():
    """PR #15 review: a restore applied late is not reported as a manual action."""
    pump, clock = pump_for(fail_at={11: "lost"})
    at_reopen: list[int] = []

    async def reopen():
        at_reopen.append(len(clock.sleeps))
        pump.connected = True
        return link_for(pump, clock, keys=("power_mode",))

    run = go(pump, clock, keys=("power_mode",), reopen=reopen)
    assert 5 in clock.sleeps[at_reopen[0] :]
    assert by_key(run, "power_mode").restore.confirmed


def test_a_timed_out_restore_is_a_manual_action_with_no_second_write():
    """PR #15 review: no reply to the restore write is not a drop, so no reconnect and no second write."""
    pump, clock = pump_for(fail_at={10: "no_reply"})
    opened: list[int] = []

    async def reopen():
        opened.append(1)
        return link_for(pump, clock, keys=("power_mode",))

    run = go(pump, clock, keys=("power_mode",), reopen=reopen)
    assert opened == []
    assert [w for w in pump.writes() if w == ("write_register", 1, 0)] == [("write_register", 1, 0)]
    assert run.manual_actions == (ManualAction("power_mode", H, 1, 0, 3),)
    assert exit_status(run) == EXIT_NOT_RESTORED


def test_a_failed_reconnect_during_the_restore_is_a_manual_action():
    """PR #15 review: the drop path with a reconnect that fails."""
    pump, clock = pump_for(fail_at={11: "lost"})

    async def reopen():
        raise ConnectionError("no")

    run = go(pump, clock, keys=("power_mode",), reopen=reopen)
    assert run.manual_actions == (ManualAction("power_mode", H, 1, 0, None),)
    assert [w for w in pump.writes() if w == ("write_register", 1, 0)] == [("write_register", 1, 0)]
    assert exit_status(run) == EXIT_NOT_RESTORED


def test_a_refused_restore_with_a_lost_read_back_is_not_written_again():
    """Review finding 2: a refusal is an answer, not a drop: no reconnect, no second write."""
    pump, clock = pump_for(fail_at={11: "lost"}, refuse=lambda t, a, v: 4 if (t, a, v) == (H, 1, 0) else None)
    opened = []

    async def reopen():
        opened.append(1)
        pump.connected = True
        return link_for(pump, clock, keys=("power_mode",))

    run = go(pump, clock, keys=("power_mode",), reopen=reopen)
    assert opened == []
    assert [w for w in pump.writes() if w == ("write_register", 1, 0)] == [("write_register", 1, 0)]
    assert run.manual_actions and run.manual_actions[0].name == "power_mode"
    assert exit_status(run) == EXIT_NOT_RESTORED


def test_a_lost_connection_reconnects_once_and_restores():
    pump, clock = pump_for(fail_at={3: "lost"})
    opened = []

    async def reopen():
        pump.connected = True
        opened.append(1)
        return link_for(pump, clock, keys=("power_mode",))

    run = go(pump, clock, keys=("power_mode",), reopen=reopen)
    check = by_key(run, "power_mode")
    assert opened == [1]
    assert run.reconnected
    assert check.restore is not None and check.restore.confirmed
    assert pump.image[(H, 1)] == 0
    assert run.end is RunEnd.ABORTED_CONNECTION
    assert exit_status(run) == EXIT_INCOMPLETE
    assert any(r["function_code"] == 6 and r["value"] == 0 for r in run.requests)


def test_a_failed_reconnect_is_a_manual_action():
    pump, clock = pump_for(fail_at={3: "lost"})

    async def reopen():
        raise ConnectionError("no")

    run = go(pump, clock, keys=("power_mode",), reopen=reopen)
    assert run.manual_actions == (ManualAction("power_mode", H, 1, 0, None),)
    assert exit_status(run) == EXIT_NOT_RESTORED


def test_a_refused_restore_is_not_retried():
    pump, clock = pump_for(refuse=lambda t, a, v: 4 if (t, a, v) == (H, 1, 0) else None)
    run = go(pump, clock, keys=("power_mode", "operating_mode"))
    assert [w for w in pump.writes() if w[1] == 1] == [("write_register", 1, v) for v in (1, 2, 3, 0)]
    restore = by_key(run, "power_mode").restore
    assert restore is not None and not restore.confirmed
    assert run.manual_actions == (ManualAction("power_mode", H, 1, 0, 3),)
    assert by_key(run, "operating_mode").summary == "skipped"
    assert run.end is RunEnd.ABORTED_RESTORE
    assert exit_status(run) == EXIT_NOT_RESTORED


_KINDS = st.sampled_from(["no_reply", "lost", "gateway"])
_SMALL = ("power", "operating_mode", "power_mode")


@settings(max_examples=150, deadline=None, suppress_health_check=[HealthCheck.too_slow])
@given(
    faults=st.dictionaries(st.integers(0, 40), _KINDS, max_size=6),
    refused=st.sets(st.tuples(st.sampled_from([(H, 0), (H, 1), (C, 0)]), st.integers(0, 3)), max_size=4),
    rtu=st.booleans(),
)
def test_the_pump_is_left_as_found_or_the_difference_is_reported(faults, refused, rtu):
    """W4 property: every register is back at its original, or listed as a manual action."""
    pump, clock = pump_for(fail_at=faults, refuse=lambda t, a, v: 2 if ((t, a), v) in refused else None)
    before = dict(pump.image)

    async def reopen():
        pump.connected = True
        return link_for(pump, clock, keys=_SMALL, order_matched=rtu)

    run = go(pump, clock, keys=_SMALL, order_matched=rtu, reopen=reopen)
    manual = {(a.table, a.address) for a in run.manual_actions}
    for place, value in before.items():
        if pump.image[place] != value:
            assert place in manual
    targets = {address(k) for k in _SMALL}
    assert {(C if n == "write_coil" else H, a) for n, a, _ in pump.writes()} <= targets
    assert exit_status(run) in (EXIT_OK, EXIT_INCOMPLETE, EXIT_NOT_RESTORED)


# ---- W8: exit status ---------------------------------------------------------


def _run(end=RunEnd.COMPLETE, candidates=(), manual=()):
    return WriteCheckRun("mwh366", datetime(2026, 12, 3, tzinfo=UTC), 5, candidates, (), end, manual)


def test_exit_3_takes_precedence_over_interrupt():
    assert exit_status(_run(RunEnd.INTERRUPTED, manual=(ManualAction("power", C, 0, 0, 1),))) == EXIT_NOT_RESTORED


def test_an_unconfirmed_restore_is_exit_3_even_without_a_manual_list():
    check = CandidateCheck("power", C, 0, 0, (ValueCheck(1, ValueResult.CONFIRMED),), RestoreCheck(False, 1))
    assert exit_status(_run(candidates=(check,))) == EXIT_NOT_RESTORED


def test_a_skipped_candidate_is_exit_1():
    assert exit_status(_run(candidates=(CandidateCheck("power", C, 0, None, skipped_reason="x"),))) == EXIT_INCOMPLETE


# ---- W6: command line ----------------------------------------------------------


class Tty(io.StringIO):
    def isatty(self) -> bool:
        return True


def cli(argv, answer="write\n", *, tty=True, pump=None, open_error=None):
    stdin = Tty(answer) if tty else io.StringIO(answer)
    out, err = io.StringIO(), io.StringIO()
    opened = []
    pump = pump or pump_for()[0]

    async def opener(host, port, timeout, framing):
        opened.append((host, port, framing))
        if open_error is not None:
            raise open_error
        pump.connected = True
        return pump

    status = main(argv, stdin=stdin, stdout=out, stderr=err, open=opener, install_interrupt=lambda f: None)
    return status, out.getvalue(), err.getvalue(), opened


FAST = ["gw.local", "--keys", "power_mode,power", "--settle", "0"]


def test_non_interactive_stdin_is_refused_with_nothing_opened():
    status, _, err, opened = cli(FAST, tty=False)
    assert (status, opened) == (EXIT_NOT_STARTED, [])
    assert "interactive" in err


@pytest.mark.parametrize("answer", ["", "yes\n", "WRITE\n", "write now\n"])
def test_anything_but_write_declines(answer):
    status, _, err, opened = cli(FAST, answer)
    assert (status, opened) == (EXIT_NOT_STARTED, [])
    assert "declined" in err


def test_there_is_no_flag_to_skip_the_prompt():
    with pytest.raises(SystemExit):
        cli([*FAST, "--yes"])


def test_the_prompt_lists_the_writes_and_the_duration():
    _, out, _, _ = cli(["gw.local"], answer="no\n")
    assert "WRITES to the heat pump" in out
    assert "no water flow" in out
    assert "target_temp_auto" in out and "84..140" in out
    assert "74 test writes" in out
    assert "switched on first" in out
    assert "minutes" in out


@pytest.mark.parametrize(
    "argv",
    [
        ["gw.local", "--keys", "unit_id"],
        ["gw.local", "--keys", "power,power"],
        ["gw.local", "--keys", ","],
        ["gw.local", "--board", "nope"],
        ["gw.local", "--port", "0"],
        ["gw.local", "--unit-id", "99"],
        ["gw.local", "--settle", "-1"],
        ["gw.local", "--timeout", "0"],
    ],
)
def test_invalid_arguments_exit_2_with_nothing_opened(argv):
    status, _, _, opened = cli(argv)
    assert (status, opened) == (EXIT_NOT_STARTED, [])


def test_a_failed_connection_exits_2():
    status, _, err, _ = cli(FAST, open_error=ConnectionError("no"))
    assert status == EXIT_NOT_STARTED
    assert "could not connect" in err


def test_a_full_run_reports_and_exits_0(tmp_path):
    out_file = tmp_path / "wc.json"
    status, out, _, opened = cli([*FAST, "--framing", "rtu", "--output", str(out_file)])
    assert status == EXIT_OK
    assert opened[0][2].value == "rtu"
    assert "power_mode" in out and "all confirmed" in out
    transcript = json.loads(out_file.read_text())
    assert transcript["board"] == "mwh366"
    assert "gw.local" not in out_file.read_text()
    assert [c["summary"] for c in transcript["candidates"]] == ["all confirmed", "all confirmed"]


def test_an_existing_output_is_not_replaced(tmp_path):
    out_file = tmp_path / "wc.json"
    out_file.write_text("{}")
    status, _, err, opened = cli([*FAST, "--output", str(out_file)])
    assert (status, opened) == (EXIT_NOT_STARTED, [])
    assert "already exists" in err


def test_an_interrupt_at_the_prompt_exits_130():
    class Interrupting(Tty):
        def readline(self, *a):
            raise KeyboardInterrupt

    out, err = io.StringIO(), io.StringIO()

    async def opener(*a):
        raise AssertionError("opened")

    status = main(FAST, stdin=Interrupting(""), stdout=out, stderr=err, open=opener, install_interrupt=lambda f: None)
    assert status == EXIT_INTERRUPTED


def test_an_error_escaping_the_run_after_connecting_exits_3(monkeypatch):
    import app.modbus.write_check as wc

    async def broken(*a, **k):
        raise RuntimeError("bad")

    monkeypatch.setattr(wc, "run_write_check", broken)
    status, _, err, _ = cli(FAST)
    assert status == EXIT_NOT_RESTORED
    assert "Writes may have been sent" in err


def test_the_prompt_names_the_board_and_its_status():
    _, out, _, _ = cli(["gw.local"], answer="no\n")
    assert "Board mwh366 (MWH366 / MWH367 / MWH381), profile verified" in out


def test_an_unrestored_run_exits_3_and_lists_the_manual_action():
    pump, _ = pump_for(refuse=lambda t, a, v: 4 if (t, a, v) == (H, 1, 0) else None)
    status, out, _, _ = cli(FAST, pump=pump)
    assert status == EXIT_NOT_RESTORED
    assert out.split('Type "write" to continue: ')[1].startswith("MANUAL ACTION NEEDED")
    assert "power_mode (holding 1): set to 0" in out


def test_the_prompt_warns_when_power_is_not_in_the_run():
    _, out, _, _ = cli(["gw.local", "--keys", "power_mode"], answer="no\n")
    assert "switch it on first" in out


def test_a_failing_report_still_prints_the_manual_actions(monkeypatch):
    import app.modbus.write_check_report as report

    def broken(*a, **k):
        raise RuntimeError("bad")

    monkeypatch.setattr(report, "render_report", broken)
    pump, _ = pump_for(refuse=lambda t, a, v: 4 if (t, a, v) == (H, 1, 0) else None)
    status, out, err, _ = cli(FAST, pump=pump)
    assert status == EXIT_NOT_RESTORED
    assert "MANUAL ACTION: power_mode (holding 1): set to 0" in out
    assert "could not be rendered" in err
