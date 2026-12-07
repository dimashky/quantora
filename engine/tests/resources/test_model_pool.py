"""The model memory pool is separate from the engine pool."""

import asyncio

import pytest

from quantora_engine.core.errors import OverBudget
from quantora_engine.resources.manager import ResourceEstimate, ResourceManager
from quantora_engine.resources.pressure import PressureState
from quantora_engine.resources.profiles import PROFILES


def est(mb: int, priority: str = "background", kind: str = "model") -> ResourceEstimate:
    return ResourceEstimate(mb, kind, priority)  # type: ignore[arg-type]


async def settle() -> None:
    for _ in range(5):
        await asyncio.sleep(0)


def test_profile_model_fields() -> None:
    economy = PROFILES["economy"]
    balanced = PROFILES["balanced"]
    performance = PROFILES["performance"]
    assert (economy.model_budget_mb, economy.model_slots, economy.model_idle_unload_s) == (
        3072,
        1,
        0,
    )
    assert economy.default_samples == 10 and economy.sample_batch == 5
    assert (balanced.model_budget_mb, balanced.model_slots, balanced.model_idle_unload_s) == (
        4096,
        2,
        120,
    )
    assert balanced.default_samples == 20 and balanced.sample_batch == 10
    assert (
        performance.model_budget_mb,
        performance.model_slots,
        performance.model_idle_unload_s,
    ) == (6144, 3, 600)
    assert performance.default_samples == 50 and performance.sample_batch == 25


async def test_model_pool_is_separate_from_engine_pool() -> None:
    rm = ResourceManager(PROFILES["economy"])
    async with rm.lease(est(1000)):
        snap = rm.snapshot()
        assert snap["model_used_mb"] == 1000
        assert snap["used_mb"] == 0
        async with rm.lease(est(100, kind="io")):
            snap = rm.snapshot()
            assert snap["model_used_mb"] == 1000
            assert snap["used_mb"] == 100
    assert rm.snapshot()["model_used_mb"] == 0
    assert rm.snapshot()["used_mb"] == 0


async def test_model_lease_does_not_consume_bg_concurrency() -> None:
    rm = ResourceManager(PROFILES["economy"])

    async def both() -> None:
        async with rm.lease(est(100, kind="io")):
            async with rm.lease(est(100)):
                assert len(rm.snapshot()["active"]) == 2
                assert rm.snapshot()["waiting"] == 0

    await asyncio.wait_for(both(), 1)


async def test_model_over_budget_fails_fast_with_model_message() -> None:
    rm = ResourceManager(PROFILES["economy"])
    with pytest.raises(OverBudget) as ei:
        async with rm.lease(est(4096)):
            pass
    assert ei.value.code == "resources.over_budget"
    assert ei.value.message == "This model needs about 4.0 GB; Economy allows 3.0 GB for models."
    assert rm.snapshot()["model_used_mb"] == 0


async def test_elevated_model_slots_one_critical_zero() -> None:
    rm = ResourceManager(PROFILES["performance"])
    rm.on_pressure(PressureState.ELEVATED)
    entered = asyncio.Event()
    second_entered = asyncio.Event()

    async def first_model() -> None:
        async with rm.lease(est(100)):
            entered.set()
            await asyncio.sleep(10)

    async def second_model() -> None:
        async with rm.lease(est(100)):
            second_entered.set()

    # The elevated engine cap is already full. A model lease uses its own slot.
    async with rm.lease(est(100, kind="io")):
        first = asyncio.create_task(first_model())
        await asyncio.wait_for(entered.wait(), 1)
        second = asyncio.create_task(second_model())
        await settle()
        assert not second_entered.is_set()
        assert rm.snapshot()["waiting"] == 1
        first.cancel()
        second.cancel()
        for task in (first, second):
            with pytest.raises(asyncio.CancelledError):
                await task

    rm.on_pressure(PressureState.CRITICAL)
    blocked = asyncio.Event()

    async def critical_lease() -> None:
        async with rm.lease(est(100)):
            blocked.set()

    task = asyncio.create_task(critical_lease())
    await settle()
    assert not blocked.is_set()
    assert rm.snapshot()["waiting"] == 1
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task


async def test_blocked_model_waiter_does_not_stall_engine_pool() -> None:
    rm = ResourceManager(PROFILES["economy"])
    engine_in = asyncio.Event()

    async def engine_job() -> None:
        async with rm.lease(est(100, kind="io")):
            engine_in.set()

    async def blocked_model() -> None:
        async with rm.lease(est(2000)):
            pass

    async with rm.lease(est(2000)):
        waiting = asyncio.create_task(blocked_model())
        await settle()
        assert rm.snapshot()["waiting"] == 1
        running = asyncio.create_task(engine_job())
        await asyncio.wait_for(engine_in.wait(), 1)
        await running
    await asyncio.wait_for(waiting, 1)


async def test_interactive_model_lease_is_refused() -> None:
    rm = ResourceManager(PROFILES["economy"])
    with pytest.raises(OverBudget):
        async with rm.lease(est(100, "interactive")):
            pass


async def test_snapshot_reports_model_pool() -> None:
    rm = ResourceManager(PROFILES["economy"])
    snap = rm.snapshot()
    assert snap["model_used_mb"] == 0
    assert snap["model_budget_mb"] == 3072
    assert snap["model_slots"] == 1
    assert snap["used_mb"] == 0
    assert snap["budget_mb"] == 2560


async def test_leak_fixture_sees_model_pool() -> None:
    rm = ResourceManager(PROFILES["economy"])
    async with rm.lease(est(100)):
        assert rm.snapshot()["model_used_mb"] == 100
    snap = rm.snapshot()
    assert snap["model_used_mb"] == 0
    assert snap["active"] == []
