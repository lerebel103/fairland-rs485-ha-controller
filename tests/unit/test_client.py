"""ModbusClient (spec modbus-client, C1 to C5). No test opens a socket or really sleeps."""

import asyncio
from dataclasses import replace
from datetime import UTC, datetime

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from app.modbus.boards import mwh298, mwh366
from app.modbus.client import BACKOFF_MAX_S, ModbusClient, PollSnapshot, WriteStatus
from app.modbus.model import BlockDef, Table, Verification
from app.modbus.readonly_link import QUIET_AFTER_FAILURE_S, FailReason, Framing, Outcome
from tests.unit.fakes import FakeClock, FakeWritableClient, ack, bits, error, lost, no_reply, registers

C, D, H, I = Table.COIL, Table.DISCRETE_INPUT, Table.HOLDING, Table.INPUT  # noqa: E741
M366, M298 = mwh366.PROFILE, mwh298.PROFILE
V366 = replace(M366, verification=Verification.VERIFIED)
V298 = replace(M298, verification=Verification.VERIFIED)
GAP = 0.06
NOW = datetime(2026, 11, 29, 12, 0, tzinfo=UTC)


def reply_for(block: BlockDef):
    if block.table in (C, D):
        return bits([i % 2 == 0 for i in range(block.count)])
    return registers([block.start + i for i in range(block.count)])


def full_poll_script(profile=M366):
    return [reply_for(b) for b in profile.poll_blocks]


class Rig:
    """A client wired to fake sockets; every connect hands out the next fake (or raises)."""

    def __init__(self, profile=M366, *clients_or_errors, clock=None, framing=Framing.TCP, **kw):
        self.clock = clock or FakeClock()
        kw.setdefault("retries", 0)  # the older scenarios assume one attempt; retries have their own tests
        self.connects = 0
        self.connect_times: list[float] = []
        self._queue = list(clients_or_errors) or [FakeWritableClient(self.clock)]
        self.first = self._queue[0]
        self.client = ModbusClient(
            profile,
            connector=self._connect,
            framing=framing,
            sleep=self.clock.sleep,
            monotonic=self.clock.monotonic,
            now=lambda: NOW,
            **kw,
        )

    async def _connect(self):
        self.connects += 1
        self.connect_times.append(self.clock.now)
        item = self._queue.pop(0) if len(self._queue) > 1 else self._queue[0]
        if isinstance(item, Exception):
            raise item
        return item


# ---- construction (C5) ----------------------------------------------------------------------


@pytest.mark.parametrize(("profile", "unit_id"), [(M366, 0), (M366, 17), (M298, 248)])
def test_unit_id_outside_the_profile_range_is_rejected(profile, unit_id):
    """C5.2"""
    with pytest.raises(ValueError, match="unit id"):
        ModbusClient(profile, unit_id=unit_id)


async def test_default_unit_id_is_the_profiles():
    clock = FakeClock()
    client = FakeWritableClient(clock, [registers([1, 2, 3])])
    rig = Rig(M366, client, clock=clock)
    await rig.client.read_block(BlockDef(H, 0, 3))
    assert client.calls[0].device_id == 1


async def test_configured_unit_id_is_used():
    clock = FakeClock()
    client = FakeWritableClient(clock, [registers([1, 2, 3])])
    rig = Rig(M366, client, unit_id=5, clock=clock)
    await rig.client.read_block(BlockDef(H, 0, 3))
    assert client.calls[0].device_id == 5


async def test_default_connector_opens_the_gateway_with_the_framing(monkeypatch):
    """C5.1: RTU framing is requested from the shared connection helper."""
    seen = []

    async def fake_open(host, port, timeout, framing):
        seen.append((host, port, timeout, framing))
        return FakeWritableClient(FakeClock(), [registers([1, 2, 3])])

    monkeypatch.setattr("app.modbus.client.open_client", fake_open)
    client = ModbusClient(M366, host="gw", port=8899, framing=Framing.RTU, timeout=2.0)
    await client.read_block(BlockDef(H, 0, 3))
    assert seen == [("gw", 8899, 2.0, Framing.RTU)]


# ---- spacing and read rules (C1) ------------------------------------------------------------


async def test_second_read_waits_the_board_gap():
    """C1.1"""
    clock = FakeClock()
    client = FakeWritableClient(clock, [registers([1, 2, 3]), registers([4, 5, 6])])
    rig = Rig(M366, client, clock=clock)
    await rig.client.read_block(BlockDef(H, 0, 3))
    await rig.client.read_block(BlockDef(H, 3, 3))
    assert client.calls[1].time - client.ends[0] == pytest.approx(GAP)


async def test_a_read_and_a_write_sent_together_are_spaced_the_same():
    """C1.2"""
    clock = FakeClock()
    client = FakeWritableClient(clock, [registers([1, 2, 3]), ack(), registers([1, 1, 3])])
    rig = Rig(V366, client, clock=clock)
    results = await asyncio.gather(rig.client.read_block(BlockDef(H, 0, 3)), rig.client.write("power_mode", 1))
    assert results[0].outcome is Outcome.OK
    assert results[1].status is WriteStatus.CONFIRMED
    assert [c.method for c in client.calls] == ["read_holding_registers", "write_register", "read_holding_registers"]
    for before, after in zip(client.ends, [c.time for c in client.calls[1:]], strict=False):
        assert after - before >= GAP - 1e-9


@pytest.mark.parametrize(
    "block", [BlockDef(H, 0, 9), BlockDef(D, 1, 48), BlockDef(H, 0, 0), BlockDef(H, 12, 3), BlockDef(H, 200, 3)]
)
async def test_a_read_the_rules_forbid_is_refused_before_sending(block):
    """C1.3 (mwh366)"""
    clock = FakeClock()
    client = FakeWritableClient(clock)
    rig = Rig(M366, client, clock=clock)
    with pytest.raises(ValueError, match="poll plan"):
        await rig.client.read_block(block)
    assert client.calls == [] and rig.connects == 0


@pytest.mark.parametrize("block", [BlockDef(H, 24, 3), BlockDef(H, 0, 2), BlockDef(I, 15, 3)])
async def test_a_read_the_fixed_shapes_forbid_is_refused_before_sending(block):
    """C1.3 (mwh298)"""
    clock = FakeClock()
    client = FakeWritableClient(clock)
    rig = Rig(M298, client, clock=clock)
    with pytest.raises(ValueError, match="poll plan"):
        await rig.client.read_block(block)
    assert client.calls == [] and rig.connects == 0


# ---- poll (C2) -------------------------------------------------------------------------------


def make_rig(profile=M366, script=None, **kw):
    clock = FakeClock()
    client = FakeWritableClient(clock, script if script is not None else full_poll_script(profile))
    rig = Rig(profile, client, clock=clock, **kw)
    rig.fake = client
    return rig


async def test_a_full_poll_holds_every_covered_register():
    """C2.1"""
    rig = make_rig()
    snap = await rig.client.poll()
    assert snap.complete and snap.taken_at == NOW
    assert [(r.spec.table, r.spec.start, r.spec.count) for r in snap.blocks] == [
        (b.table, b.start, b.count) for b in M366.poll_blocks
    ]
    expected = {r.key for r in M366.registers if r.poll}
    assert set(snap.values) == expected
    assert snap.values["power"] is True and snap.values["inlet_temp"] == 3
    assert snap.values["power_mode"] == 1  # holding 1, from the block at 0: values 0, 1, 2
    assert rig.connects == 1


async def test_snapshot_values_are_immutable():
    snap = await make_rig().client.poll()
    with pytest.raises(TypeError):
        snap.values["power"] = False  # type: ignore[index]
    with pytest.raises(AttributeError):
        snap.complete = False  # type: ignore[misc]
    assert isinstance(snap, PollSnapshot)


async def test_a_failed_block_is_absent_and_the_rest_is_still_read():
    """C2.2 and C2.3"""
    script = full_poll_script()
    script[3] = no_reply()  # holding 0
    script[4] = error(2)  # holding 3 refused
    rig = make_rig(script=script)
    snap = await rig.client.poll()
    assert not snap.complete
    assert snap.blocks[3].outcome is Outcome.FAILED and snap.blocks[3].reason is FailReason.NO_REPLY
    assert snap.blocks[4].outcome is Outcome.REFUSED and snap.blocks[4].exception_code == 2
    assert not {"operating_mode", "power_mode", "target_temp_auto", "target_temp_heating", "pump_mode"} & set(
        snap.values
    )
    assert "pump_time" in snap.values  # holding 6, a later block
    assert len(rig.fake.calls) == len(M366.poll_blocks)
    assert rig.clock.sleeps.count(QUIET_AFTER_FAILURE_S) == 1  # only the failed block, not the refused one


async def test_no_value_is_carried_over_from_an_earlier_poll():
    """C2.2"""
    script = full_poll_script() + full_poll_script()
    script[len(M366.poll_blocks) + 3] = no_reply()
    rig = make_rig(script=script)
    first = await rig.client.poll()
    second = await rig.client.poll()
    assert "operating_mode" in first.values and "operating_mode" not in second.values


async def test_quiet_period_follows_a_failed_block_before_the_next_request():
    """C2.3"""
    script = full_poll_script()
    script[0] = no_reply()
    rig = make_rig(script=script)
    await rig.client.poll()
    assert rig.fake.calls[1].time - rig.fake.ends[0] >= QUIET_AFTER_FAILURE_S


async def test_connection_lost_mid_poll_reports_the_rest_without_sending():
    """C2.4"""
    script = full_poll_script()[:5] + [lost()]
    rig = make_rig(script=script)
    snap = await rig.client.poll()
    assert len(rig.fake.calls) == 6
    tail = snap.blocks[5:]
    assert all(r.outcome is Outcome.FAILED and r.reason is FailReason.CONNECTION_LOST for r in tail)
    assert len(snap.blocks) == len(M366.poll_blocks) and not snap.complete
    assert rig.fake.closed == 1 and not rig.client.connected


async def test_raw_socket_error_is_a_lost_connection():
    class Boom(FakeWritableClient):
        async def read_coils(self, address, *, count, device_id):
            raise ConnectionResetError

    rig = make_rig()
    rig.client._client = Boom(rig.clock)
    result = await rig.client.read_block(BlockDef(C, 0, 48))
    assert result.reason is FailReason.CONNECTION_LOST and not rig.client.connected


async def test_after_a_timeout_on_rtu_later_ok_blocks_are_unconfirmed_and_excluded():
    """Design decision 9"""
    script = full_poll_script()
    script[3] = no_reply()
    rig = make_rig(script=script, framing=Framing.RTU)
    snap = await rig.client.poll()
    assert not snap.complete
    assert all(r.unconfirmed for r in snap.blocks[4:])
    assert all(not r.unconfirmed for r in snap.blocks[:3])
    assert set(snap.values) <= {r.key for r in M366.registers if r.table in (C, D)}
    assert "power" in snap.values  # the blocks before the timeout stay


async def test_the_next_poll_reopens_an_rtu_stream_that_timed_out():
    clock = FakeClock()
    script1 = full_poll_script()
    script1[3] = no_reply()
    first = FakeWritableClient(clock, script1)
    second = FakeWritableClient(clock, full_poll_script())
    rig = Rig(M366, first, second, clock=clock, framing=Framing.RTU)
    await rig.client.poll()
    snap = await rig.client.poll()
    assert first.closed == 1 and rig.connects == 2
    assert snap.complete and not any(r.unconfirmed for r in snap.blocks)


async def test_on_tcp_a_timeout_does_not_taint_later_blocks():
    script = full_poll_script()
    script[3] = no_reply()
    snap = await make_rig(script=script).client.poll()
    assert not any(r.unconfirmed for r in snap.blocks)


_ACTIONS = st.sampled_from(["ok", "ok", "refused", "no_reply", "gateway"])


@settings(max_examples=60, deadline=None)
@given(st.lists(_ACTIONS, min_size=len(M366.poll_blocks), max_size=len(M366.poll_blocks)))
def test_snapshot_holds_exactly_the_registers_of_ok_blocks_and_requests_keep_the_gap(kinds):
    async def run():
        script = [
            reply_for(b) if k == "ok" else error(2 if k == "refused" else 0x0B) if k != "no_reply" else no_reply()
            for b, k in zip(M366.poll_blocks, kinds, strict=True)
        ]
        rig = make_rig(script=script)
        snap = await rig.client.poll()
        expected = {
            r.key
            for r in M366.registers
            for b, k in zip(M366.poll_blocks, kinds, strict=True)
            if k == "ok" and b.table is r.table and b.start <= r.address < b.start + b.count
        }
        assert set(snap.values) == expected
        assert snap.complete == all(k == "ok" for k in kinds)
        for end, call in zip(rig.fake.ends, rig.fake.calls[1:], strict=False):
            assert call.time - end >= GAP - 1e-9

    asyncio.run(run())


# ---- reconnect and backoff (C3) --------------------------------------------------------------


def down(n):
    return [ConnectionError("down")] * n


async def test_waits_between_failed_attempts_are_1_2_4_seconds():
    """C3.1"""
    clock = FakeClock()
    rig = Rig(M366, *down(1), clock=clock)
    spacing = []
    for _ in range(4):
        before = clock.now
        await rig.client.read_block(BlockDef(H, 0, 3))
        # the attempt happens as soon as the wait has elapsed
        spacing.append(rig.client._next_attempt_at - before)
        clock.now = rig.client._next_attempt_at
    assert spacing == [1, 2, 4, 8]
    assert rig.connect_times == [1000.0, 1001.0, 1003.0, 1007.0]


async def test_the_backoff_resets_only_once_a_request_is_answered_on_the_new_connection():
    """C3.2"""
    clock = FakeClock()
    good = FakeWritableClient(clock, [registers([1, 2, 3]), lost()])
    rig = Rig(M366, ConnectionError("a"), ConnectionError("b"), good, ConnectionError("c"), clock=clock)
    await rig.client.read_block(BlockDef(H, 0, 3))  # fails, wait 1
    clock.now += 1
    await rig.client.read_block(BlockDef(H, 0, 3))  # fails, wait 2
    clock.now += 2
    assert (await rig.client.read_block(BlockDef(H, 0, 3))).outcome is Outcome.OK  # connects, answered: reset
    assert (await rig.client.read_block(BlockDef(H, 0, 3))).reason is FailReason.CONNECTION_LOST
    clock.now += 1
    await rig.client.read_block(BlockDef(H, 0, 3))  # the next connect fails: back at 1 s, not 4
    assert rig.client._next_attempt_at - clock.now == pytest.approx(1.0)


async def test_a_connection_lost_before_any_request_is_answered_keeps_the_backoff_growing():
    """C3.2: connecting alone proves nothing."""
    clock = FakeClock()
    fakes = [FakeWritableClient(clock, [lost()]) for _ in range(3)]
    rig = Rig(M366, *fakes, clock=clock)
    waits = []
    for _ in range(3):
        before = clock.now
        await rig.client.read_block(BlockDef(H, 0, 3))
        waits.append(rig.client._next_attempt_at - before)
        clock.now = rig.client._next_attempt_at
    assert waits == [1, 2, 4]


@pytest.mark.parametrize("error", [RuntimeError("boom"), TimeoutError(), OSError("no route")])
async def test_any_connector_error_records_the_backoff(error):
    """C3.5"""
    clock = FakeClock()
    rig = Rig(M366, error, clock=clock)
    result = await rig.client.read_block(BlockDef(H, 0, 3))
    assert result.reason is FailReason.CONNECTION_LOST
    assert rig.client._next_attempt_at - clock.now == pytest.approx(1.0)
    assert rig.client._backoff_s == 2.0


async def test_a_lost_connection_is_followed_by_the_quiet_period_before_any_reconnect():
    """C3.4: the pause the probe applies after a failure also precedes a reconnect."""
    clock = FakeClock()
    first = FakeWritableClient(clock, [registers([1, 2, 3]), lost()])
    second = FakeWritableClient(clock, [registers([1, 2, 3])])
    rig = Rig(M366, first, second, clock=clock)
    await rig.client.read_block(BlockDef(H, 0, 3))
    assert (await rig.client.read_block(BlockDef(H, 0, 3))).reason is FailReason.CONNECTION_LOST
    assert (await rig.client.read_block(BlockDef(H, 0, 3))).reason is FailReason.CONNECTION_LOST
    assert rig.connects == 1  # too early: no attempt
    clock.now += QUIET_AFTER_FAILURE_S
    assert (await rig.client.read_block(BlockDef(H, 0, 3))).outcome is Outcome.OK
    assert rig.connects == 2


async def test_the_wait_is_capped_at_60_seconds():
    """C3.3"""
    clock = FakeClock()
    rig = Rig(M366, ConnectionError("x"), clock=clock)
    waits = []
    for _ in range(9):
        before = clock.now
        await rig.client.read_block(BlockDef(H, 0, 3))
        waits.append(rig.client._next_attempt_at - before)
        clock.now = rig.client._next_attempt_at
    assert waits == [1, 2, 4, 8, 16, 32, 60, 60, 60] and max(waits) == BACKOFF_MAX_S


async def test_while_the_wait_runs_poll_and_write_return_connection_lost_without_waiting():
    """C3.6"""
    clock = FakeClock()
    rig = Rig(V366, ConnectionError("down"), clock=clock)
    await rig.client.read_block(BlockDef(H, 0, 3))
    assert rig.connects == 1
    clock.sleeps.clear()
    snap = await rig.client.poll()
    write = await rig.client.write("power", True)
    assert rig.connects == 1 and clock.sleeps == []  # no attempt, no waiting
    assert len(snap.blocks) == len(M366.poll_blocks) and not snap.values and not snap.complete
    assert all(r.reason is FailReason.CONNECTION_LOST for r in snap.blocks)
    assert write.status is WriteStatus.FAILED and write.reason == FailReason.CONNECTION_LOST


async def test_poll_reconnects_once_the_wait_has_elapsed():
    """C3.6"""
    clock = FakeClock()
    good = FakeWritableClient(clock, full_poll_script())
    rig = Rig(M366, ConnectionError("down"), good, clock=clock)
    assert not (await rig.client.poll()).complete
    clock.now += 1
    snap = await rig.client.poll()
    assert snap.complete and rig.connects == 2 and rig.client.connected


async def test_a_lost_connection_is_reconnected_on_the_next_poll():
    clock = FakeClock()
    first = FakeWritableClient(clock, [lost()])
    second = FakeWritableClient(clock, full_poll_script())
    rig = Rig(M366, first, second, clock=clock)
    await rig.client.poll()
    clock.now += 1  # the wait after a loss
    snap = await rig.client.poll()
    assert snap.complete and rig.connects == 2 and first.closed == 1


async def test_timeouts_never_drop_a_connection_that_is_still_open():
    """C3.7: the client closes nothing itself on timeouts; open_client switches pymodbus' counter off."""
    script = [no_reply()] * len(M366.poll_blocks) * 3
    rig = make_rig(script=script)
    for _ in range(3):
        await rig.client.poll()
    assert rig.fake.closed == 0 and rig.client.connected and rig.connects == 1


def test_close_closes_the_socket():
    rig = make_rig()
    rig.client._client = rig.fake
    rig.client.close()
    assert rig.fake.closed == 1 and not rig.client.connected


# ---- writes (C4) ------------------------------------------------------------------------------


U366 = replace(M366, verification=Verification.UNVERIFIED)


@pytest.mark.parametrize("profile", [U366, M298], ids=["mwh366-unverified", "mwh298"])
@pytest.mark.parametrize(("key", "value"), [("power", True), ("power_mode", 1)])
async def test_unverified_profiles_refuse_every_write_before_any_io(profile, key, value):
    """C4.1"""
    rig = make_rig(profile)
    with pytest.raises(PermissionError):
        await rig.client.write(key, value)
    assert rig.fake.calls == [] and rig.connects == 0


@pytest.mark.parametrize("key", ["unit_id", "forced_defrost", "factory_reset", "pump_mode", "eev_superheat_heating"])
async def test_a_key_off_the_allowlist_is_refused_even_when_verified(key):
    """C4.1, C4.6 (mwh366)"""
    rig = make_rig(V366)
    with pytest.raises(PermissionError):
        await rig.client.write(key, 1)
    assert rig.fake.calls == [] and rig.connects == 0


@pytest.mark.parametrize(
    ("key", "value"), [("power_mode", 4), ("power_mode", 1.5), ("power_mode", -1), ("power", 1), ("power", "on")]
)
async def test_a_bad_value_is_refused_before_any_io(key, value):
    """C4.2"""
    rig = make_rig(V366)
    with pytest.raises(ValueError):
        await rig.client.write(key, value)
    assert rig.fake.calls == [] and rig.connects == 0


async def test_a_confirmed_coil_write():
    """C4.3"""
    rig = make_rig(V366, script=[ack(), bits([True] * 48)])
    result = await rig.client.write("power", True)
    assert (result.status, result.written, result.read_back) == (WriteStatus.CONFIRMED, 1, 1)
    write, read = rig.fake.calls
    assert (write.method, write.address, write.value) == ("write_coil", 0, True)
    assert (read.method, read.address, read.count) == ("read_coils", 0, 48)


async def test_a_confirmed_holding_write_reads_back_through_the_plan_block():
    """C4.3: power_mode is holding 1, read back through the block starting at 0."""
    rig = make_rig(V366, script=[ack(), registers([0, 3, 0])])
    result = await rig.client.write("power_mode", 3)
    assert result.status is WriteStatus.CONFIRMED and result.read_back == 3
    write, read = rig.fake.calls
    assert (write.method, write.address, write.value) == ("write_register", 1, 3)
    assert (read.method, read.address, read.count) == ("read_holding_registers", 0, 3)


async def test_a_different_read_back_is_a_mismatch_with_both_values():
    """C4.4"""
    rig = make_rig(V366, script=[ack(), registers([0, 1, 0])])
    result = await rig.client.write("power_mode", 3)
    assert (result.status, result.written, result.read_back) == (WriteStatus.MISMATCH, 3, 1)
    assert [c.method for c in rig.fake.calls] == ["write_register", "read_holding_registers"]  # no second write


@pytest.mark.parametrize(
    ("script", "reason", "code"),
    [
        ([no_reply()], FailReason.NO_REPLY, None),
        ([error(3)], "refused", 3),
        ([error(0x0B)], FailReason.GATEWAY_EXCEPTION, 0x0B),
        ([lost()], FailReason.CONNECTION_LOST, None),
        ([ack(), no_reply()], FailReason.NO_REPLY, None),
        ([ack(), error(2)], "refused", 2),
        ([ack(), lost()], FailReason.CONNECTION_LOST, None),
    ],
    ids=["timeout", "refused", "gateway", "lost", "readback-timeout", "readback-refused", "readback-lost"],
)
async def test_a_failed_write_or_read_back_is_reported_and_never_retried(script, reason, code):
    """C4.5"""
    rig = make_rig(V366, script=script)
    result = await rig.client.write("power_mode", 2)
    assert result.status is WriteStatus.FAILED and result.reason == reason and result.exception_code == code
    assert [c.method for c in rig.fake.calls].count("write_register") == 1
    assert len(rig.fake.calls) == len(script)


async def test_after_a_write_timeout_on_rtu_the_next_write_reopens_the_stream():
    clock = FakeClock()
    first = FakeWritableClient(clock, [no_reply()])
    second = FakeWritableClient(clock, [ack(), registers([0, 2, 0])])
    rig = Rig(V366, first, second, clock=clock, framing=Framing.RTU)
    assert (await rig.client.write("power_mode", 2)).status is WriteStatus.FAILED
    assert (await rig.client.write("power_mode", 2)).status is WriteStatus.CONFIRMED
    assert first.closed == 1 and rig.connects == 2


@pytest.mark.parametrize(
    ("profile", "writable"),
    [
        (
            V298,
            {"power", "operating_mode", "power_mode", "target_temp_auto", "target_temp_heating", "target_temp_cooling"},
        ),
        (
            V366,
            {"power", "operating_mode", "power_mode", "target_temp_auto", "target_temp_heating", "target_temp_cooling"},
        ),
    ],
    ids=["mwh298", "mwh366"],
)
async def test_only_the_intended_allowlist_is_writable_on_a_verified_copy(profile, writable):
    """C4.6"""
    rig = make_rig(profile)
    refused = []
    for register in profile.registers:
        try:
            if register.key in writable:
                continue
            await rig.client.write(register.key, 0)
        except PermissionError:
            refused.append(register.key)
    assert set(refused) == {r.key for r in profile.registers} - writable
    assert rig.fake.calls == [] and rig.connects == 0


async def test_mwh298_holding_write_uses_function_06_to_its_own_address():
    """C4.6: the setpoint is holding 2; its block starts at 0."""
    rig = make_rig(V298, script=[ack(), registers([0, 0, 112])])
    result = await rig.client.write("target_temp_auto", 26.0)
    assert result.status is WriteStatus.CONFIRMED and result.written == 112
    write, read = rig.fake.calls
    assert (write.method, write.address, write.value) == ("write_register", 2, 112)
    assert (read.address, read.count) == (0, 3)


async def test_write_without_a_covering_poll_block_is_refused():
    """Cannot happen with a validated profile (B7.3); the client still refuses rather than write blind."""
    rig = make_rig(V366)
    rig.client._profile = _Uncovered(V366)
    with pytest.raises(PermissionError, match="read back"):
        await rig.client.write("power", True)
    assert rig.fake.calls == []


class _Uncovered:
    """A profile that finds no poll block for any register."""

    def __init__(self, inner):
        self._inner = inner

    def poll_block_for(self, register):
        return None

    def __getattr__(self, name):
        return getattr(self._inner, name)


async def test_read_block_after_an_rtu_timeout_reopens_the_socket_like_poll_and_write():
    clock = FakeClock()
    first = FakeWritableClient(clock, [no_reply()])
    second = FakeWritableClient(clock, [registers([1, 2, 3])])
    rig = Rig(M366, first, second, clock=clock, framing=Framing.RTU)
    assert (await rig.client.read_block(BlockDef(H, 0, 3))).reason is FailReason.NO_REPLY
    result = await rig.client.read_block(BlockDef(H, 0, 3))
    assert result.outcome is Outcome.OK and not result.unconfirmed
    assert first.closed == 1 and rig.connects == 2


async def test_the_real_connection_helper_switches_pymodbus_disconnect_counter_off(monkeypatch):
    """C3.7: the default connector goes through open_client, which disables the library's counter."""
    from types import SimpleNamespace

    made = []

    class FakeTcp(FakeWritableClient):
        def __init__(self, host, **kwargs):
            super().__init__(FakeClock(), [registers([1, 2, 3])])
            self.ctx = SimpleNamespace(max_until_disconnect=3, count_until_disconnect=3)
            self.kwargs = kwargs
            made.append(self)

        async def connect(self):
            return True

    monkeypatch.setattr("app.modbus.readonly_link.AsyncModbusTcpClient", FakeTcp)
    client = ModbusClient(M366, host="gw", port=502)
    assert (await client.read_block(BlockDef(H, 0, 3))).outcome is Outcome.OK
    assert made[0].ctx.max_until_disconnect >= 10**9 and made[0].ctx.count_until_disconnect >= 10**9
    assert made[0].kwargs["retries"] == 0 and made[0].kwargs["reconnect_delay"] == 0


# ---- serial connector ------------------------------------------------------------------------------


@pytest.fixture
def serial_opens(monkeypatch):
    """Replace both connection helpers; record every serial open and the clients it hands out."""
    opened, clients = [], []

    async def fake_open_serial(port, baudrate, parity, bytesize, stopbits, timeout):
        opened.append((port, baudrate, parity, bytesize, stopbits, timeout))
        return clients.pop(0)

    async def fake_open_tcp(*a, **kw):
        raise AssertionError("a serial client must not open a TCP connection")

    monkeypatch.setattr("app.modbus.client.open_serial_client", fake_open_serial)
    monkeypatch.setattr("app.modbus.client.open_client", fake_open_tcp)
    return opened, clients


async def test_serial_port_selects_the_serial_connector_with_its_parameters(serial_opens):
    opened, clients = serial_opens
    clients.append(FakeWritableClient(FakeClock(), [registers([1, 2, 3])]))
    client = ModbusClient(
        M366, serial_port="/dev/ttyUSB0", baudrate=19200, parity="E", bytesize=7, stopbits=2, timeout=1.5
    )
    assert (await client.read_block(BlockDef(H, 0, 3))).outcome is Outcome.OK
    assert opened == [("/dev/ttyUSB0", 19200, "E", 7, 2, 1.5)]


async def test_no_serial_port_still_selects_the_tcp_connector(monkeypatch):
    seen = []

    async def fake_open(host, port, timeout, framing):
        seen.append(host)
        return FakeWritableClient(FakeClock(), [registers([1, 2, 3])])

    async def no_serial(*a, **kw):
        raise AssertionError("TCP must not open a serial port")

    monkeypatch.setattr("app.modbus.client.open_client", fake_open)
    monkeypatch.setattr("app.modbus.client.open_serial_client", no_serial)
    await ModbusClient(M366, host="gw").read_block(BlockDef(H, 0, 3))
    assert seen == ["gw"]


async def test_serial_is_always_rtu_so_a_timeout_drops_the_connection(serial_opens):
    """Whatever framing is passed, a serial client closes after a timeout and does not reuse a stale stream."""
    opened, clients = serial_opens
    clock = FakeClock()
    first = FakeWritableClient(clock, [no_reply()])
    second = FakeWritableClient(clock, [registers([1, 2, 3])])
    clients.extend([first, second])
    client = ModbusClient(
        M366,
        serial_port="/dev/ttyUSB0",
        framing=Framing.TCP,
        retries=0,
        sleep=clock.sleep,
        monotonic=clock.monotonic,
    )
    assert (await client.read_block(BlockDef(H, 0, 3))).reason is FailReason.NO_REPLY
    result = await client.read_block(BlockDef(H, 0, 3))
    assert result.outcome is Outcome.OK and not result.unconfirmed
    assert first.closed == 1 and len(opened) == 2


async def test_a_failed_serial_connection_is_a_connection_failure(monkeypatch):
    async def refuse(*a, **kw):
        raise ConnectionError("could not connect to serial port /dev/ttyUSB0")

    monkeypatch.setattr("app.modbus.client.open_serial_client", refuse)
    result = await ModbusClient(M366, serial_port="/dev/ttyUSB0").read_block(BlockDef(H, 0, 3))
    assert result.outcome is Outcome.FAILED and result.reason is FailReason.CONNECTION_LOST


# ---- reconnect to a new gateway address (C6) ---------------------------------------------------------


@pytest.fixture
def tcp_opens(monkeypatch):
    """Replace the TCP connection helper; record the host and port of every open."""
    opened, clients = [], []

    async def fake_open(host, port, timeout, framing):
        opened.append((host, port))
        item = clients.pop(0)
        if isinstance(item, Exception):
            raise item
        return item

    monkeypatch.setattr("app.modbus.client.open_client", fake_open)
    return opened, clients


async def test_the_next_read_after_a_reconnect_goes_to_the_new_address(tcp_opens):
    """C6.2"""
    opened, clients = tcp_opens
    clock = FakeClock()
    old = FakeWritableClient(clock, [registers([1, 2, 3])])
    new = FakeWritableClient(clock, [registers([4, 5, 6])])
    clients.extend([old, new])
    client = ModbusClient(M366, host="old-gw", port=502, sleep=clock.sleep, monotonic=clock.monotonic)
    await client.read_block(BlockDef(H, 0, 3))
    await client.reconnect("new-gw", 4196)
    assert old.closed == 1
    result = await client.read_block(BlockDef(H, 0, 3))
    assert result.values == (4, 5, 6)
    assert opened == [("old-gw", 502), ("new-gw", 4196)]
    assert len(old.calls) == 1 and len(new.calls) == 1


async def test_reconnect_keeps_the_unit_id(tcp_opens):
    opened, clients = tcp_opens
    clock = FakeClock()
    new = FakeWritableClient(clock, [registers([1, 2, 3])])
    clients.append(new)
    client = ModbusClient(M366, host="old-gw", unit_id=5, sleep=clock.sleep, monotonic=clock.monotonic)
    await client.reconnect("new-gw", 4196)
    await client.read_block(BlockDef(H, 0, 3))
    assert new.calls[0].device_id == 5


async def test_reconnect_waits_for_the_request_in_flight(tcp_opens):
    """C6.1: the read in flight finishes on the old address; nothing is sent there afterwards."""
    opened, clients = tcp_opens
    clock = FakeClock()
    started, release = asyncio.Event(), asyncio.Event()

    class SlowClient(FakeWritableClient):
        async def read_holding_registers(self, address, *, count, device_id):
            started.set()
            await release.wait()
            return await super().read_holding_registers(address, count=count, device_id=device_id)

    old = SlowClient(clock, [registers([1, 2, 3])])
    new = FakeWritableClient(clock, [registers([4, 5, 6])])
    clients.extend([old, new])
    client = ModbusClient(M366, host="old-gw", sleep=clock.sleep, monotonic=clock.monotonic)
    read = asyncio.create_task(client.read_block(BlockDef(H, 0, 3)))
    await started.wait()
    switch = asyncio.create_task(client.reconnect("new-gw", 4196))
    await asyncio.sleep(0)
    assert not switch.done() and old.closed == 0
    release.set()
    assert (await read).values == (1, 2, 3)
    await switch
    assert old.closed == 1 and len(old.calls) == 1
    assert (await client.read_block(BlockDef(H, 0, 3))).values == (4, 5, 6)
    assert opened == [("old-gw", 502), ("new-gw", 4196)]


async def test_reconnect_skips_an_earlier_backoff_and_a_failed_connect_backs_off_again(tcp_opens):
    """C6.2"""
    opened, clients = tcp_opens
    clock = FakeClock()
    clients.extend([OSError("down"), OSError("still down"), FakeWritableClient(clock, [registers([1, 2, 3])])])
    client = ModbusClient(M366, host="old-gw", sleep=clock.sleep, monotonic=clock.monotonic)
    assert (await client.read_block(BlockDef(H, 0, 3))).reason is FailReason.CONNECTION_LOST
    await client.reconnect("new-gw", 4196)
    assert (await client.read_block(BlockDef(H, 0, 3))).reason is FailReason.CONNECTION_LOST  # tried at once
    assert opened == [("old-gw", 502), ("new-gw", 4196)]
    assert (await client.read_block(BlockDef(H, 0, 3))).reason is FailReason.CONNECTION_LOST  # now backing off
    assert len(opened) == 2
    clock.advance(1.0)
    assert (await client.read_block(BlockDef(H, 0, 3))).outcome is Outcome.OK
    assert opened[-1] == ("new-gw", 4196)


async def test_a_serial_client_refuses_to_reconnect(serial_opens):
    """C6.3"""
    opened, clients = serial_opens
    device = FakeWritableClient(FakeClock(), [registers([1, 2, 3])])
    clients.append(device)
    client = ModbusClient(M366, serial_port="/dev/ttyUSB0")
    await client.read_block(BlockDef(H, 0, 3))
    with pytest.raises(ValueError, match="serial"):
        await client.reconnect("gw", 4196)
    assert device.closed == 0 and client.connected
    assert len(opened) == 1


async def test_a_poll_pass_spanning_a_gateway_change_is_discarded(tcp_opens):
    """No snapshot may mix readings from two gateways: the pass is void and the rest is not read."""
    opened, clients = tcp_opens
    clock = FakeClock()
    started, release = asyncio.Event(), asyncio.Event()
    blocks = M366.poll_blocks

    class GatedClient(FakeWritableClient):
        async def _call(self, *args, **kwargs):
            if len(self.calls) == 2:  # hold the pass after two blocks
                started.set()
                await release.wait()
            return await super()._call(*args, **kwargs)

    old = GatedClient(clock, [reply_for(b) for b in blocks])
    new = FakeWritableClient(clock, [reply_for(b) for b in blocks])
    clients.extend([old, new])
    client = ModbusClient(M366, host="old-gw", sleep=clock.sleep, monotonic=clock.monotonic)
    poll = asyncio.create_task(client.poll())
    await started.wait()
    switch = asyncio.create_task(client.reconnect("new-gw", 4196))
    release.set()
    snapshot = await poll
    await switch
    assert snapshot.values == {} and not snapshot.complete
    assert all(b.outcome is Outcome.FAILED for b in snapshot.blocks)
    assert len(snapshot.blocks) == len(blocks)
    assert len(new.calls) == 0, "nothing of the void pass was read from the new gateway"
    fresh = await client.poll()
    assert fresh.complete and len(new.calls) == len(blocks)


# ---- read retries (C7) ---------------------------------------------------------------------------

B3 = BlockDef(H, 0, 3)
GOOD = registers([1, 2, 3])


async def test_a_read_is_repeated_once_and_the_second_attempt_is_returned():
    """C7.1"""
    rig = make_rig(script=[no_reply(), GOOD], retries=2)
    result = await rig.client.read_block(B3)
    assert result.outcome is Outcome.OK and result.values == (1, 2, 3)
    assert len(rig.fake.calls) == 2


async def test_a_poll_pass_where_a_repeat_succeeds_is_complete():
    """C7.1"""
    script = full_poll_script()
    script.insert(3, no_reply())
    rig = make_rig(script=script, retries=2)
    snap = await rig.client.poll()
    assert snap.complete and len(rig.fake.calls) == len(M366.poll_blocks) + 1


async def test_three_misses_with_two_retries_fail_after_three_requests_and_the_pass_goes_on():
    """C7.2"""
    script = full_poll_script()
    script[3:4] = [no_reply(), no_reply(), no_reply()]
    rig = make_rig(script=script, retries=2)
    snap = await rig.client.poll()
    failed = snap.blocks[3]
    assert failed.outcome is Outcome.FAILED and failed.reason is FailReason.NO_REPLY
    assert len(rig.fake.calls) == len(M366.poll_blocks) + 2
    assert all(r.outcome is Outcome.OK for r in snap.blocks[4:])


async def test_retries_zero_sends_one_request():
    """C7.3"""
    rig = make_rig(script=[no_reply()], retries=0)
    result = await rig.client.read_block(B3)
    assert result.reason is FailReason.NO_REPLY and len(rig.fake.calls) == 1


@pytest.mark.parametrize("bad", [error(0x0A), error(0x0B), registers([1, 2])], ids=["0a", "0b", "wrong_length"])
async def test_a_gateway_exception_or_wrong_length_is_repeated(bad):
    """C7.4"""
    rig = make_rig(script=[bad, GOOD], retries=1)
    result = await rig.client.read_block(B3)
    assert result.outcome is Outcome.OK and len(rig.fake.calls) == 2


async def test_a_modbus_exception_is_not_repeated():
    """C7.5"""
    rig = make_rig(script=[error(2)], retries=2)
    result = await rig.client.read_block(B3)
    assert result.outcome is Outcome.REFUSED and len(rig.fake.calls) == 1


async def test_a_lost_connection_is_not_repeated():
    """C7.5"""
    rig = make_rig(script=[lost()], retries=2)
    result = await rig.client.read_block(B3)
    assert result.reason is FailReason.CONNECTION_LOST and len(rig.fake.calls) == 1
    assert not rig.client.connected


async def test_a_repeat_waits_the_gap_and_the_quiet_period_and_asks_for_the_same_block():
    """C7.6"""
    rig = make_rig(script=[no_reply(), no_reply(), GOOD], retries=2)
    await rig.client.read_block(B3)
    first, second, third = rig.fake.calls
    assert second.time - rig.fake.ends[0] >= max(QUIET_AFTER_FAILURE_S, GAP)  # the gap runs inside the quiet period
    assert third.time - rig.fake.ends[1] >= QUIET_AFTER_FAILURE_S
    assert {(c.method, c.address, c.count) for c in rig.fake.calls} == {("read_holding_registers", 0, 3)}


async def test_on_rtu_the_connection_is_reopened_before_a_repeat_and_the_repeat_is_confirmed():
    """C7.7"""
    clock = FakeClock()
    first = FakeWritableClient(clock, [no_reply()])
    second = FakeWritableClient(clock, [GOOD])
    rig = Rig(M366, first, second, clock=clock, framing=Framing.RTU, retries=2)
    result = await rig.client.read_block(B3)
    assert result.outcome is Outcome.OK and not result.unconfirmed
    assert first.closed == 1 and rig.connects == 2 and len(second.calls) == 1


async def test_on_tcp_the_connection_is_kept_for_a_repeat():
    """C7.7"""
    rig = make_rig(script=[no_reply(), GOOD], retries=2)
    result = await rig.client.read_block(B3)
    assert result.outcome is Outcome.OK and rig.connects == 1 and rig.fake.closed == 0


async def test_the_read_back_after_a_write_is_repeated_and_the_write_is_sent_once():
    """C7.8"""
    rig = make_rig(V366, script=[ack(), no_reply(), registers([0, 3, 0])], retries=2)
    result = await rig.client.write("power_mode", 3)
    assert result.status is WriteStatus.CONFIRMED
    assert [c.method for c in rig.fake.calls] == [
        "write_register",
        "read_holding_registers",
        "read_holding_registers",
    ]


async def test_a_write_that_gets_no_reply_is_never_sent_again_whatever_the_retries():
    """C7.8"""
    rig = make_rig(V366, script=[no_reply()], retries=5)
    result = await rig.client.write("power_mode", 3)
    assert result.status is WriteStatus.FAILED and len(rig.fake.calls) == 1


async def test_a_reconnect_requested_during_a_repeat_waits_for_the_whole_read(tcp_opens):
    """C7.9"""
    opened, clients = tcp_opens
    clock = FakeClock()
    started, release = asyncio.Event(), asyncio.Event()

    class GatedClient(FakeWritableClient):
        async def _call(self, *args, **kwargs):
            if len(self.calls) == 1:  # hold the repeat
                started.set()
                await release.wait()
            return await super()._call(*args, **kwargs)

    old = GatedClient(clock, [no_reply(), GOOD])
    new = FakeWritableClient(clock, [registers([4, 5, 6])])
    clients.extend([old, new])
    client = ModbusClient(M366, host="old-gw", retries=2, sleep=clock.sleep, monotonic=clock.monotonic)
    read = asyncio.create_task(client.read_block(B3))
    await started.wait()
    switch = asyncio.create_task(client.reconnect("new-gw", 4196))
    await asyncio.sleep(0)
    assert not switch.done() and old.closed == 0
    release.set()
    assert (await read).values == (1, 2, 3)
    await switch
    assert old.closed == 1 and len(old.calls) == 2 and not new.calls


# ---- timeout and retries of a running client (C8) ------------------------------------------------


@pytest.fixture
def timeout_opens(monkeypatch):
    """Replace the TCP helper; record the timeout of every open and hand out the queued clients."""
    timeouts, clients = [], []

    async def fake_open(host, port, timeout, framing):
        timeouts.append(timeout)
        item = clients.pop(0)
        if isinstance(item, Exception):
            raise item
        return item

    monkeypatch.setattr("app.modbus.client.open_client", fake_open)
    return timeouts, clients


async def test_set_retries_applies_to_the_next_read_and_keeps_the_link():
    """C8.1"""
    rig = make_rig(script=[no_reply(), no_reply(), no_reply(), no_reply(), GOOD], retries=0)
    await rig.client.read_block(B3)
    rig.client.set_retries(3)
    assert rig.client.retries == 3
    assert (await rig.client.read_block(B3)).outcome is Outcome.OK
    assert len(rig.fake.calls) == 5 and rig.connects == 1 and rig.fake.closed == 0 and rig.client.connected


async def test_set_timeout_waits_for_the_request_in_flight_then_closes_and_reconnects_with_it(timeout_opens):
    """C8.2"""
    timeouts, clients = timeout_opens
    clock = FakeClock()
    started, release = asyncio.Event(), asyncio.Event()

    class SlowClient(FakeWritableClient):
        async def read_holding_registers(self, address, *, count, device_id):
            started.set()
            await release.wait()
            return await super().read_holding_registers(address, count=count, device_id=device_id)

    old = SlowClient(clock, [GOOD])
    new = FakeWritableClient(clock, [registers([4, 5, 6])])
    clients.extend([old, new])
    client = ModbusClient(M366, host="gw", timeout=1.0, sleep=clock.sleep, monotonic=clock.monotonic)
    read = asyncio.create_task(client.read_block(B3))
    await started.wait()
    change = asyncio.create_task(client.set_timeout(2.5))
    await asyncio.sleep(0)
    assert not change.done() and old.closed == 0
    release.set()
    assert (await read).values == (1, 2, 3)
    await change
    assert old.closed == 1 and client.timeout == 2.5 and not client.connected
    before = clock.now
    assert (await client.read_block(B3)).values == (4, 5, 6)
    assert timeouts == [1.0, 2.5]
    assert clock.now - before < 1.0  # no backoff wait


async def test_set_timeout_skips_an_earlier_backoff(timeout_opens):
    """C8.2"""
    timeouts, clients = timeout_opens
    clock = FakeClock()
    clients.extend([OSError("down"), FakeWritableClient(clock, [GOOD])])
    client = ModbusClient(M366, host="gw", sleep=clock.sleep, monotonic=clock.monotonic)
    assert (await client.read_block(B3)).reason is FailReason.CONNECTION_LOST
    await client.set_timeout(1.0)
    assert (await client.read_block(B3)).outcome is Outcome.OK
    assert timeouts == [0.5, 1.0]


async def test_set_timeout_does_not_void_a_poll_pass(timeout_opens):
    """C8.2"""
    timeouts, clients = timeout_opens
    clock = FakeClock()
    started, release = asyncio.Event(), asyncio.Event()
    blocks = M366.poll_blocks

    class GatedClient(FakeWritableClient):
        async def _call(self, *args, **kwargs):
            if len(self.calls) == 1:
                started.set()
                await release.wait()
            return await super()._call(*args, **kwargs)

    old = GatedClient(clock, [reply_for(b) for b in blocks[:2]])
    new = FakeWritableClient(clock, [reply_for(b) for b in blocks[2:]])
    clients.extend([old, new])
    client = ModbusClient(M366, host="gw", sleep=clock.sleep, monotonic=clock.monotonic)
    poll = asyncio.create_task(client.poll())
    await started.wait()
    change = asyncio.create_task(client.set_timeout(2.0))
    release.set()
    snapshot = await poll
    await change
    assert snapshot.complete and len(old.calls) == 2 and len(new.calls) == len(blocks) - 2
    assert timeouts == [0.5, 2.0]


@pytest.mark.parametrize("value", [0.19, 30.1, 0, -1, float("nan"), float("inf"), True, "1", None])
async def test_a_bad_timeout_raises_and_changes_nothing(value):
    """C8.3"""
    rig = make_rig(script=[GOOD], timeout=1.0)
    await rig.client.read_block(B3)
    with pytest.raises(ValueError, match="timeout"):
        await rig.client.set_timeout(value)
    assert rig.client.timeout == 1.0 and rig.client.connected and rig.fake.closed == 0


@pytest.mark.parametrize("value", [-1, 6, 1.5, True, False, "2", None, float("nan")])
def test_bad_retries_raise_and_change_nothing(value):
    """C8.3"""
    client = ModbusClient(M366, retries=1)
    with pytest.raises(ValueError, match="retries"):
        client.set_retries(value)
    assert client.retries == 1


@pytest.mark.parametrize("value", [0.2, 30, 30.0, 1])
async def test_the_timeout_bounds_are_accepted(value):
    """C8.2"""
    client = ModbusClient(M366)
    await client.set_timeout(value)
    assert client.timeout == float(value)


@pytest.mark.parametrize("value", [0, 5])
def test_the_retries_bounds_are_accepted(value):
    """C8.1"""
    client = ModbusClient(M366)
    client.set_retries(value)
    assert client.retries == value


def test_a_client_built_with_no_arguments_has_the_new_defaults():
    """C8.4"""
    client = ModbusClient(M366)
    assert (client.timeout, client.retries) == (0.5, 2)


# ---- pausing a poll between blocks (C9) -----------------------------------------------------

POWER_BLOCK = 0  # coil 0..48 holds `power`
MODE_BLOCK = 3  # holding 0..3 holds `power_mode`
COIL_KEYS = [r.key for r in M366.registers if r.table is C and r.poll and r.address < 48]
OFF_PLAN_KEY = next(r.key for r in M366.registers if not M366.covered_by_poll(r))


def script_with(inserts: dict[int, list], profile=M366):
    """A full poll script with extra replies (a write's ack and read-back, a re-read) after given blocks."""
    out = []
    for i, block in enumerate(profile.poll_blocks):
        out.append(reply_for(block))
        out.extend(inserts.get(i, []))
    return out


def power_bits(on: bool):
    return bits([on] + [False] * 47)


def requests(rig):
    return [(c.method, c.address) for c in rig.fake.calls]


async def test_without_a_callback_the_poll_is_as_before():
    """C9.2"""
    plain = make_rig()
    with_none = make_rig()
    a = await plain.client.poll()
    b = await with_none.client.poll(None)
    assert requests(plain) == requests(with_none) and a.complete and b.complete and a.values == b.values


async def test_the_callback_is_awaited_after_every_block_but_the_last():
    """C9.1"""
    rig = make_rig()
    seen = []

    async def pause():
        seen.append(len(rig.fake.calls))
        return []

    snap = await rig.client.poll(pause)
    assert seen == list(range(1, len(M366.poll_blocks))) and snap.complete
    assert len(rig.fake.calls) == len(M366.poll_blocks)


async def test_a_write_from_the_callback_is_sent_between_two_blocks_with_the_gap():
    """C9.1"""
    rig = make_rig(script=script_with({0: [ack(), power_bits(False), power_bits(False)]}))
    done = []

    async def pause():
        if not done:
            done.append(await rig.client.write("power", False))
            return ["power"]
        return []

    await rig.client.poll(pause)
    methods = [c.method for c in rig.fake.calls[:5]]
    assert methods == ["read_coils", "write_coil", "read_coils", "read_coils", "read_discrete_inputs"]
    for i in range(1, 5):
        assert rig.fake.calls[i].time - rig.fake.ends[i - 1] == pytest.approx(GAP)


@pytest.mark.parametrize(
    "write_replies",
    [
        [ack(), power_bits(False)],  # confirmed
        [ack(), power_bits(True)],  # mismatch
        [no_reply()],  # failed
    ],
)
async def test_a_written_block_read_earlier_is_read_again_and_the_second_reading_wins(write_replies):
    """C9.3"""
    rig = make_rig(script=script_with({0: [*write_replies, power_bits(False)]}))
    done = []

    async def pause():
        if not done:
            done.append(await rig.client.write("power", False))
            return ["power"]
        return []

    snap = await rig.client.poll(pause)
    assert snap.values["power"] is False and snap.complete  # the first reading said True
    assert sum(1 for m, a in requests(rig) if m == "read_coils" and a == 0) == (3 if len(write_replies) == 2 else 2)


async def test_a_failed_reread_leaves_the_registers_of_the_block_out():
    """C9.3"""
    rig = make_rig(script=script_with({0: [no_reply()]}))
    done = []

    async def pause():
        if not done:
            done.append(1)
            return ["power"]
        return []

    snap = await rig.client.poll(pause)
    assert not snap.complete and "power" not in snap.values
    assert snap.blocks[POWER_BLOCK].outcome is Outcome.FAILED
    assert "inlet_temp" in snap.values  # the other blocks are kept


async def test_a_key_whose_block_comes_later_is_read_once_in_its_place():
    """C9.4"""
    rig = make_rig(script=script_with({0: [ack(), registers([0, 1, 2])]}))
    done = []

    async def pause():
        if not done:
            done.append(await rig.client.write("power_mode", 1))
            return ["power_mode"]
        return []

    snap = await rig.client.poll(pause)
    assert snap.complete and snap.values["power_mode"] == 1
    # one read-back inside the write, one in the block's place; no re-read on top
    assert sum(1 for m, a in requests(rig) if m == "read_holding_registers" and a == 0) == 2


async def test_several_keys_of_one_block_cause_one_reread_and_unknown_keys_are_ignored():
    """C9.5"""
    assert len(COIL_KEYS) >= 2
    rig = make_rig(script=script_with({0: [power_bits(False)]}))
    done = []

    async def pause():
        if not done:
            done.append(1)
            return [*COIL_KEYS[:2], "no_such_key", OFF_PLAN_KEY]
        return []

    snap = await rig.client.poll(pause)
    assert snap.complete
    assert sum(1 for m, a in requests(rig) if m == "read_coils" and a == 0) == 2
    assert len(rig.fake.calls) == len(M366.poll_blocks) + 1


async def test_after_a_lost_connection_the_callback_is_not_called_again():
    """C9.6"""
    script = full_poll_script()
    script[2] = lost()
    rig = make_rig(script=script)
    seen = []

    async def pause():
        seen.append(len(rig.fake.calls))
        return []

    snap = await rig.client.poll(pause)
    assert seen == [1, 2] and not snap.complete
    assert len(rig.fake.calls) == 3
    assert all(r.reason is FailReason.CONNECTION_LOST for r in snap.blocks[2:])


async def test_after_an_address_change_the_callback_is_not_called_again():
    """C9.6"""
    rig = make_rig()
    seen = []

    async def pause():
        seen.append(1)
        if len(seen) == 1:
            await rig.client.reconnect("other", 502)
        return []

    snap = await rig.client.poll(pause)
    assert seen == [1] and not snap.values and not snap.complete
    assert len(rig.fake.calls) == 1


async def test_an_exception_from_the_callback_propagates_and_no_block_is_read():
    """C9.7"""
    rig = make_rig()

    async def pause():
        raise RuntimeError("boom")

    with pytest.raises(RuntimeError, match="boom"):
        await rig.client.poll(pause)
    assert len(rig.fake.calls) == 1


async def test_a_lost_connection_during_a_re_read_leaves_no_older_reading_of_the_other_written_blocks():
    """C9.3, C9.6: two written blocks were read earlier; the first re-read loses the connection, so the
    second must not keep its reading from before the write."""
    rig = make_rig(script=script_with({4: [lost()]}))
    seen = []

    async def pause():
        seen.append(len(rig.fake.calls))
        return ["power", "operating_mode"] if len(seen) == 5 else []  # coil block 0 and holding block 3

    snap = await rig.client.poll(pause)
    assert not snap.complete
    assert snap.blocks[0].reason is FailReason.CONNECTION_LOST  # re-read, lost
    assert snap.blocks[3].reason is FailReason.CONNECTION_LOST  # not re-read, and not its older reading
    assert "power" not in snap.values and "operating_mode" not in snap.values
    assert len(rig.fake.calls) == 6  # five blocks and the one re-read that lost the connection; nothing more


async def test_a_re_read_is_not_sent_after_an_address_change_made_by_the_callback():
    """C9.3, C9.6"""
    rig = make_rig()
    seen = []

    async def pause():
        seen.append(1)
        if len(seen) == 1:
            await rig.client.reconnect("other", 502)
            return ["power"]
        return []

    snap = await rig.client.poll(pause)
    assert seen == [1] and not snap.values and not snap.complete
    assert len(rig.fake.calls) == 1  # the block read before the change; no re-read, no later block


async def test_a_re_read_after_a_write_is_repeated_like_any_read():
    """C9.3 with C7: the re-read of a written block goes through the retries."""
    rig = make_rig(script=script_with({0: [no_reply(), power_bits(False)]}), retries=2)
    done = []

    async def pause():
        if not done:
            done.append(1)
            return ["power"]  # the caller wrote it; the block is read again
        return []

    snap = await rig.client.poll(pause)
    coil_reads = [c for c in rig.fake.calls if c.method == "read_coils" and c.address == 0]
    assert len(coil_reads) == 3  # the first reading, the re-read that got no reply, its repeat
    assert snap.complete and snap.values["power"] is False
