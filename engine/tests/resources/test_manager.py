import asyncio
import json
from dataclasses import replace

import pytest

from quantora_engine.core.errors import OverBudget
from quantora_engine.resources.manager import ResourceEstimate, ResourceManager
from quantora_engine.resources.pressure import PressureState
from quantora_engine.resources.profiles import PROFILES


def est(mb: int, priority: str = "background", kind: str = "io") -> ResourceEstimate:
    return ResourceEstimate(mb, kind, priority)  # type: ignore[arg-type]


async def settle() -> None:
    for _ in range(5):
        await asyncio.sleep(0)


async def test_over_budget_fails_fast() -> None:
    rm = ResourceManager(PROFILES["economy"])
    with pytest.raises(OverBudget) as ei:
        async with rm.lease(est(3000)):
            pass
    assert ei.value.message == "This job needs about 2.9 GB; Economy allows 2.5 GB."
    assert ei.value.hint == "Choose a shorter date range or switch to a larger profile."
    assert ei.value.code == "resources.over_budget"


async def test_bg_concurrency() -> None:
    rm = ResourceManager(PROFILES["economy"])
    second_in = asyncio.Event()

    async def second() -> None:
        async with rm.lease(est(100)):
            second_in.set()

    async with rm.lease(est(100)):
        t = asyncio.create_task(second())
        await settle()
        assert not second_in.is_set()
        assert rm.snapshot()["waiting"] == 1
    await asyncio.wait_for(t, 1)
    assert second_in.is_set()


async def test_elevated_halves_batches() -> None:
    rm = ResourceManager(PROFILES["economy"])
    rm.on_pressure(PressureState.ELEVATED)
    async with rm.lease(est(100)) as lease:
        assert lease.batch_rows == 25_000
        assert any("halved" in n for n in lease.notes)


async def test_halving_applies_to_active_lease_once() -> None:
    rm = ResourceManager(PROFILES["economy"])
    async with rm.lease(est(100)) as lease:
        assert lease.batch_rows == 50_000
        assert lease.notes == []
        rm.on_pressure(PressureState.ELEVATED)
        rm.on_pressure(PressureState.CRITICAL)
        assert lease.batch_rows == 25_000
        assert lease.notes == ["batches halved due to memory pressure"]
        rm.on_pressure(PressureState.NORMAL)
        assert lease.batch_rows == 50_000


async def test_interactive_batches_never_halved() -> None:
    rm = ResourceManager(PROFILES["economy"])
    rm.on_pressure(PressureState.CRITICAL)
    async with rm.lease(est(100, "interactive")) as lease:
        assert lease.batch_rows == 50_000
        assert lease.notes == []
        assert not lease.should_yield()
        await lease.wait_resume()


async def test_critical_holds_new_bg() -> None:
    rm = ResourceManager(PROFILES["economy"])
    rm.on_pressure(PressureState.CRITICAL)
    granted = asyncio.Event()

    async def job() -> None:
        async with rm.lease(est(100)):
            granted.set()

    t = asyncio.create_task(job())
    with pytest.raises(TimeoutError):
        await asyncio.wait_for(granted.wait(), 0.1)
    rm.on_pressure(PressureState.NORMAL)
    await asyncio.wait_for(t, 1)
    assert granted.is_set()


async def test_interactive_not_blocked_by_critical() -> None:
    rm = ResourceManager(PROFILES["economy"])
    rm.on_pressure(PressureState.CRITICAL)
    async with asyncio.timeout(1):
        async with rm.lease(est(100, "interactive")):
            assert rm.snapshot()["used_mb"] == 100


async def test_interactive_ignores_concurrency_but_not_budget() -> None:
    rm = ResourceManager(PROFILES["economy"])
    async with rm.lease(est(100)), rm.lease(est(100, "interactive")):
        assert len(rm.snapshot()["active"]) == 2
        blocked = asyncio.create_task(_enter(rm, est(2400, "interactive")))
        await settle()
        assert not blocked.done()
    await asyncio.wait_for(blocked, 1)


async def _enter(rm: ResourceManager, e: ResourceEstimate) -> None:
    async with rm.lease(e):
        pass


async def test_should_yield_and_wait_resume() -> None:
    rm = ResourceManager(PROFILES["economy"])
    async with rm.lease(est(100)) as lease:
        assert not lease.should_yield()
        await lease.wait_resume()  # returns at once when not critical
        assert lease.notes == []
        rm.on_pressure(PressureState.CRITICAL)
        assert lease.should_yield()
        resumed = asyncio.create_task(lease.wait_resume())
        await settle()
        assert not resumed.done()
        assert rm.snapshot()["active"][0]["held"] is True
        assert rm.snapshot()["used_mb"] == 100  # still reserved while held
        rm.on_pressure(PressureState.ELEVATED)
        await asyncio.wait_for(resumed, 1)
        assert "held for 1s due to memory pressure" in lease.notes
        assert rm.snapshot()["active"][0]["held"] is False


async def test_no_starvation_of_big_waiter() -> None:
    rm = ResourceManager(PROFILES["economy"])
    order: list[str] = []
    release_a = asyncio.Event()

    async def hold_a() -> None:
        async with rm.lease(est(2000, "interactive")):
            await release_a.wait()

    async def job(name: str, mb: int) -> None:
        async with rm.lease(est(mb, "interactive")):
            order.append(name)

    a = asyncio.create_task(hold_a())
    await settle()
    b = asyncio.create_task(job("B", 1000))
    await settle()
    c = asyncio.create_task(job("C", 100))  # would fit in the 560 MB left
    await settle()
    assert order == []
    release_a.set()
    await asyncio.wait_for(asyncio.gather(a, b, c), 1)
    assert order == ["B", "C"]


async def test_priority_order_then_fifo() -> None:
    profile = replace(PROFILES["economy"], bg_concurrency=10)
    rm = ResourceManager(profile)
    order: list[str] = []
    release = asyncio.Event()

    async def hold() -> None:
        async with rm.lease(est(2500, "interactive")):
            await release.wait()

    async def job(name: str, priority: str) -> None:
        async with rm.lease(est(1000, priority)):
            order.append(name)

    h = asyncio.create_task(hold())
    await settle()
    tasks = [
        asyncio.create_task(job("m1", "maintenance")),
        asyncio.create_task(job("b1", "background")),
        asyncio.create_task(job("i1", "interactive")),
        asyncio.create_task(job("b2", "background")),
    ]
    await settle()
    release.set()
    await asyncio.wait_for(asyncio.gather(h, *tasks), 1)
    assert order == ["i1", "b1", "b2", "m1"]


async def test_cancelled_waiter_leaks_nothing() -> None:
    rm = ResourceManager(PROFILES["economy"])
    async with rm.lease(est(100)):
        t = asyncio.create_task(_enter(rm, est(100)))
        await settle()
        assert rm.snapshot()["waiting"] == 1
        t.cancel()
        with pytest.raises(asyncio.CancelledError):
            await t
        assert rm.snapshot()["waiting"] == 0
        assert rm.snapshot()["used_mb"] == 100
    async with rm.lease(est(100)):  # not blocked by the dead waiter
        pass


async def test_exception_releases_lease() -> None:
    rm = ResourceManager(PROFILES["economy"])
    with pytest.raises(RuntimeError):
        async with rm.lease(est(500)):
            raise RuntimeError("boom")
    assert rm.snapshot()["used_mb"] == 0
    assert rm.snapshot()["active"] == []


async def test_no_leak() -> None:
    rm = ResourceManager(PROFILES["balanced"])
    async with rm.lease(est(300)), rm.lease(est(400, "interactive", "cpu")):
        assert rm.snapshot()["used_mb"] == 700
    assert rm.snapshot()["used_mb"] == 0


async def test_set_profile_rechecks_waiters() -> None:
    rm = ResourceManager(PROFILES["performance"])
    async with rm.lease(est(500, "interactive")):
        t = asyncio.create_task(_enter(rm, est(3900, "interactive")))
        await settle()
        assert not t.done()
        rm.set_profile(PROFILES["economy"])  # 3900 now exceeds the whole budget
        with pytest.raises(OverBudget):
            await asyncio.wait_for(t, 1)


async def test_set_profile_wakes_waiter_and_keeps_lease_batch_rows() -> None:
    rm = ResourceManager(PROFILES["economy"])
    async with rm.lease(est(100)) as first:
        t = asyncio.create_task(_enter(rm, est(100)))
        await settle()
        assert not t.done()
        rm.set_profile(PROFILES["balanced"])  # bg_concurrency 2
        await asyncio.wait_for(t, 1)
        assert first.batch_rows == 50_000  # captured at grant


async def test_snapshot_shape_and_on_change() -> None:
    calls: list[int] = []
    rm = ResourceManager(PROFILES["economy"], on_change=lambda: calls.append(1))
    async with rm.lease(est(256, "background", "model")):
        snap = rm.snapshot()
        json.dumps(snap)
        assert snap["state"] == "normal"
        assert snap["profile"] == "economy"
        assert snap["budget_mb"] == 2560
        assert snap["model_budget_mb"] == 3072
        assert snap["model_used_mb"] == 256
        assert snap["waiting"] == 0
        (a,) = snap["active"]
        assert (a["memory_mb"], a["kind"], a["priority"], a["held"]) == (
            256,
            "model",
            "background",
            False,
        )
        assert len(a["id"]) == 32
    n = len(calls)
    assert n >= 2  # grant + release
    rm.on_pressure(PressureState.ELEVATED)
    rm.set_profile(PROFILES["balanced"])
    assert len(calls) == n + 2


async def test_on_change_exception_is_swallowed(caplog: pytest.LogCaptureFixture) -> None:
    def boom() -> None:
        raise RuntimeError("listener broke")

    rm = ResourceManager(PROFILES["economy"], on_change=boom)
    async with rm.lease(est(100)):
        pass
    assert rm.snapshot()["used_mb"] == 0
    assert "on_change" in caplog.text


async def _cancel_all(*tasks: "asyncio.Task[None]") -> None:
    for t in tasks:
        t.cancel()
    await asyncio.gather(*tasks, return_exceptions=True)


def _assert_clean(rm: ResourceManager) -> None:
    snap = rm.snapshot()
    assert snap["used_mb"] == 0
    assert snap["model_used_mb"] == 0
    assert snap["active"] == []
    assert snap["waiting"] == 0


async def test_cancel_waiter_then_holder_exits_same_iteration() -> None:
    rm = ResourceManager(PROFILES["economy"])
    async with rm.lease(est(100)):
        t = asyncio.create_task(_enter(rm, est(100)))
        await settle()
        t.cancel()  # future cancelled, waiter still queued
    await _cancel_all(t)
    _assert_clean(rm)


async def test_holder_and_waiter_cancelled_together() -> None:
    rm = ResourceManager(PROFILES["economy"])
    release = asyncio.Event()

    async def hold() -> None:
        async with rm.lease(est(100)):
            await release.wait()

    holder = asyncio.create_task(hold())
    await settle()
    waiter = asyncio.create_task(_enter(rm, est(100)))
    await settle()
    await _cancel_all(holder, waiter)
    _assert_clean(rm)


async def test_cancelled_waiter_then_pressure_normal() -> None:
    rm = ResourceManager(PROFILES["economy"])
    rm.on_pressure(PressureState.CRITICAL)
    t = asyncio.create_task(_enter(rm, est(100)))
    await settle()
    t.cancel()
    rm.on_pressure(PressureState.NORMAL)
    await _cancel_all(t)
    _assert_clean(rm)


async def test_cancelled_overbudget_waiter_is_skipped() -> None:
    rm = ResourceManager(PROFILES["performance"])
    async with rm.lease(est(500, "interactive")):
        t = asyncio.create_task(_enter(rm, est(3900, "interactive")))
        await settle()
        t.cancel()
        rm.set_profile(PROFILES["economy"])  # would reject; future already cancelled
        await _cancel_all(t)
    _assert_clean(rm)


async def test_on_change_reentrant_set_profile_during_grant() -> None:
    """on_change fired by the first grant inside the dispatch loop re-enters dispatch."""
    rm: ResourceManager
    calls = 0
    armed = False

    def reenter() -> None:
        nonlocal calls
        if armed:
            calls += 1
            if calls == 2:  # 1 = the release, 2 = first grant inside the loop
                rm.set_profile(PROFILES["economy"])  # nested dispatch grants the rest

    rm = ResourceManager(PROFILES["economy"], on_change=reenter)
    release = asyncio.Event()

    async def hold() -> None:
        async with rm.lease(est(2500, "interactive")):
            await release.wait()

    holder = asyncio.create_task(hold())
    await settle()
    waiters = [asyncio.create_task(_enter(rm, est(100, "interactive"))) for _ in range(3)]
    await settle()
    armed = True
    release.set()
    await asyncio.wait_for(asyncio.gather(holder, *waiters), 1)
    assert calls >= 2
    _assert_clean(rm)


async def test_granted_then_cancelled_before_resume_releases() -> None:
    rm = ResourceManager(PROFILES["economy"])
    async with rm.lease(est(100)):
        t = asyncio.create_task(_enter(rm, est(100)))
        await settle()
    # holder exit granted the waiter; it has not resumed yet
    assert rm.snapshot()["used_mb"] == 100
    t.cancel()
    await _cancel_all(t)
    _assert_clean(rm)


async def test_all_held_leases_resume_when_critical_ends() -> None:
    profile = replace(PROFILES["economy"], bg_concurrency=3)
    rm = ResourceManager(profile)
    resumed: list[int] = []

    async def job(i: int) -> None:
        async with rm.lease(est(100)) as lease:
            await started[i].wait()
            await lease.wait_resume()
            resumed.append(i)

    started = [asyncio.Event() for _ in range(3)]
    tasks = [asyncio.create_task(job(i)) for i in range(3)]
    await settle()
    rm.on_pressure(PressureState.CRITICAL)
    for e in started:
        e.set()
    await settle()
    assert resumed == []
    assert all(a["held"] for a in rm.snapshot()["active"])
    rm.on_pressure(PressureState.NORMAL)
    await asyncio.wait_for(asyncio.gather(*tasks), 1)
    assert sorted(resumed) == [0, 1, 2]
    _assert_clean(rm)


async def test_set_profile_during_critical_keeps_holds() -> None:
    rm = ResourceManager(PROFILES["economy"])
    async with rm.lease(est(100)) as lease:
        rm.on_pressure(PressureState.CRITICAL)
        resumed = asyncio.create_task(lease.wait_resume())
        blocked = asyncio.create_task(_enter(rm, est(100)))
        await settle()
        rm.set_profile(PROFILES["performance"])
        await settle()
        assert not resumed.done()
        assert not blocked.done()
        assert lease.should_yield()
        rm.on_pressure(PressureState.NORMAL)
        await asyncio.wait_for(asyncio.gather(resumed, blocked), 1)


async def test_hold_is_disclosed_when_wait_is_cancelled() -> None:
    rm = ResourceManager(PROFILES["economy"])
    async with rm.lease(est(100)) as lease:
        rm.on_pressure(PressureState.CRITICAL)
        waiting = asyncio.create_task(lease.wait_resume())
        await settle()
        waiting.cancel()
        with pytest.raises(asyncio.CancelledError):
            await waiting
        held = [n for n in lease.notes if n.startswith("held for")]
        assert held == ["held for 1s due to memory pressure"]  # one note per hold
        assert rm.snapshot()["active"][0]["held"] is False
        rm.on_pressure(PressureState.NORMAL)
