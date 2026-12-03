"""Write-check report and transcript (write-check W7)."""

from __future__ import annotations

import json
from dataclasses import replace
from datetime import UTC, datetime

from app.modbus.boards import mwh366
from app.modbus.model import Table
from app.modbus.write_check import (
    CandidateCheck,
    ManualAction,
    RestoreCheck,
    RunEnd,
    SideEffect,
    ValueCheck,
    ValueResult,
    WriteCheckRun,
)
from app.modbus.write_check_report import build_transcript, render_report

M366 = mwh366.PROFILE
C, H = Table.COIL, Table.HOLDING
REQ = ({"function_code": 6, "table": "holding", "address": 1, "value": 1, "outcome": "ok"},)


def sample(manual=()):
    return WriteCheckRun(
        "mwh366",
        datetime(2026, 12, 3, 9, tzinfo=UTC),
        5,
        (
            CandidateCheck(
                "power_mode",
                H,
                1,
                0,
                (
                    ValueCheck(1, ValueResult.CONFIRMED, 1, 1),
                    ValueCheck(2, ValueResult.REFUSED, exception_code=3),
                    ValueCheck(3, ValueResult.MISMATCH, 3, 0, (SideEffect("target_temp_auto", 2, 112, 120),)),
                ),
                RestoreCheck(True, 0),
            ),
            CandidateCheck(
                "target_temp_heating",
                H,
                3,
                112,
                (ValueCheck(96, ValueResult.CONFIRMED, 96, 96),),
                RestoreCheck(False, 96, reason="read-back differs"),
            ),  # fmt: skip
            CandidateCheck("power", C, 0, None, skipped_reason="not attempted: run aborted_restore_not_confirmed"),
        ),
        REQ,
        RunEnd.ABORTED_RESTORE,
        manual,
    )


def test_report_lists_each_candidate_and_value():
    text = render_report(sample(), M366)
    assert "power_mode  (holding 1)  original 0 (smart)  -> partly confirmed" in text
    assert "2 (super silence)" in text and "refused" in text and "exception 3" in text
    assert "3 (turbo)" in text and "mismatch" in text and "after settle 0" in text
    assert "side effect: target_temp_auto 112 -> 120" in text
    assert "restore: confirmed at 0 (smart)" in text
    assert "96 (18 °C)" in text
    assert "restore: NOT CONFIRMED (read-back differs)" in text
    assert "power  (coil 0)  original —  -> skipped" in text


def test_report_shows_the_reason_of_a_confirmed_restore():
    run = sample()
    reason = "confirmed by a re-read after reconnecting (write lost)"
    power_mode = replace(run.candidates[0], restore=RestoreCheck(True, 0, reason=reason))
    text = render_report(replace(run, candidates=(power_mode,)), M366)
    assert f"restore: confirmed at 0 (smart) ({reason})" in text


def test_report_ends_with_a_summary_per_candidate():
    tail = render_report(sample(), M366).split("Summary:")[1]
    assert "power_mode           partly confirmed" in tail
    assert "target_temp_heating  all confirmed" in tail
    assert "power                skipped" in tail


def test_manual_actions_come_first():
    text = render_report(sample((ManualAction("target_temp_heating", H, 3, 112, 96),)), M366)
    assert text.startswith("MANUAL ACTION NEEDED")
    assert "target_temp_heating (holding 3): set to 112, last read 96" in text.splitlines()[1]


def test_transcript_holds_requests_and_results_but_no_host():
    data = build_transcript(sample(), port=4196, unit_id=1, framing="rtu", timeout_s=3.0, version="1.2.3")
    text = json.dumps(data)
    assert data["program"] == "write_check"
    assert (data["version"], data["board"], data["unit_id"], data["framing"], data["settle_s"]) == (
        "1.2.3",
        "mwh366",
        1,
        "rtu",
        5,
    )
    assert data["started_utc"] == "2026-12-03T09:00:00+00:00"
    assert data["requests"] == list(REQ)
    first = data["candidates"][0]
    assert [v["result"] for v in first["values"]] == ["confirmed", "refused", "mismatch"]
    assert first["values"][2]["side_effects"] == [
        {"name": "target_temp_auto", "address": 2, "before": 112, "after": 120}
    ]
    assert data["candidates"][1]["restore"]["confirmed"] is False
    assert data["candidates"][2]["restore"] is None
    assert "host" not in text
