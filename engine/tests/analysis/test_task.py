"""The `compute_analysis` task: resource policy, paging, pressure, cancel, shutdown."""

import asyncio
import dataclasses
import json
import threading
import time
from collections.abc import AsyncIterator
from typing import Any

import pyarrow as pa
import pytest

from quantora_engine.analysis import chunks, service, task
from quantora_engine.analysis.kernels import KernelInput, State, run_kernel
from quantora_engine.analysis.registry import ResolvedSpec, Spec, validate_specs
from quantora_engine.analysis.service import CacheEvicted, Plan, PlanOutdated, SeriesRequest
from quantora_engine.api.events import Event
from quantora_engine.context import EngineContext
from quantora_engine.core.paths import DataPaths
from quantora_engine.core.secrets import SecretStore
from quantora_engine.resources.manager import HALVED_NOTE
from quantora_engine.resources.pressure import PressureState
from quantora_engine.resources.profiles import PROFILES, Profile
from quantora_engine.tasks.model import TaskRecord, TaskState
from tests.api.seed import HOUR, T0, add_instrument, seed_bars

CHUNK = 16
FAR = 4_102_444_800_000  # 2100-01-01: an end past every bar
_DONE = ("completed", "failed", "cancelled", "interrupted")


@pytest.fixture(autouse=True)
def _small_chunks(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(chunks, "CHUNK_BARS", CHUNK)


def specs(*items: tuple[str, dict[str, float]], tf: str = "1h") -> tuple[ResolvedSpec, ...]:
    return tuple(validate_specs([Spec(id=i, params=p) for i, p in items], tf=tf))


SMA_EMA = specs(("sma", {"n": 3}), ("ema", {"n": 3}))


def req(iid: int, sp: tuple[ResolvedSpec, ...] = SMA_EMA) -> SeriesRequest:
    return SeriesRequest(iid, "1h", "alpaca", "split", "all", 0, FAR, sp)


def small_batches(ctx: EngineContext, batch_rows: int) -> None:
    """A profile whose leases page `batch_rows // CHUNK` chunks per execute call."""
    ctx.rm.set_profile(dataclasses.replace(PROFILES["economy"], batch_rows=batch_rows))


class Kernels:
    """Wraps `run_kernel`: counts calls, can sleep, and can block (in the worker thread) at
    the `block_at`-th call until `go` is set."""

    def __init__(self) -> None:
        self.calls = 0
        self.sleep_s = 0.0
        self.block_at: int | None = None
        self.reached = threading.Event()
        self.go = threading.Event()

    def __call__(
        self, rs: ResolvedSpec, x: KernelInput, state: State | None
    ) -> tuple[dict[str, Any], State]:
        self.calls += 1
        if self.calls == self.block_at:
            self.reached.set()
            self.go.wait(10)
        if self.sleep_s:
            time.sleep(self.sleep_s)
        return run_kernel(rs, x, state)


@pytest.fixture
def kernels(monkeypatch: pytest.MonkeyPatch) -> Kernels:
    k = Kernels()
    monkeypatch.setattr(service, "run_kernel", k)
    return k


@pytest.fixture
async def eng(ctx: EngineContext, kernels: Kernels) -> AsyncIterator[EngineContext]:
    yield ctx
    kernels.go.set()  # never leave a worker thread blocked
    ctx.rm.on_pressure(PressureState.NORMAL)
    await ctx.queue.shutdown(timeout_s=2)
    await ctx.gateway.aclose()
    ctx.bus.close()


async def finished(ctx: EngineContext, task_id: str) -> TaskRecord:
    async with asyncio.timeout(20):
        while (rec := ctx.queue.get(task_id)).state not in _DONE:
            await asyncio.sleep(0.01)
    return rec


async def wait_state(ctx: EngineContext, task_id: str, state: TaskState) -> TaskRecord:
    async with asyncio.timeout(10):
        while (rec := ctx.queue.get(task_id)).state is not state:
            await asyncio.sleep(0.005)
    return rec


def drain(q: "asyncio.Queue[Event | None]", type_: str) -> list[dict[str, Any]]:
    out = []
    while not q.empty():
        event = q.get_nowait()
        if event is not None and event["type"] == type_:
            out.append(event["data"])
    return out


def seeded(ctx: EngineContext, n_chunks: int) -> int:
    iid = add_instrument(ctx, "AAPL")
    span = CHUNK * HOUR
    t0 = (T0 // span + 1) * span  # chunk-aligned, so n_chunks * CHUNK bars fill n_chunks
    seed_bars(ctx, iid, "1h", "alpaca", n_chunks * CHUNK, t0=t0)
    return iid


def plan_of(ctx: EngineContext, r: SeriesRequest) -> Plan:
    return ctx.analysis.plan(r)


def read_all(ctx: EngineContext, r: SeriesRequest) -> pa.Table:
    plan = ctx.analysis.plan(r)
    while ctx.analysis.execute(plan, max_chunks=1000):
        pass
    table, _ = ctx.analysis.read(plan, provisional=False, notes=[])
    return table


# -- the resource policy ------------------------------------------------------------


def test_interactive_ceiling_values() -> None:
    assert task.interactive_ceiling_rows(PROFILES["economy"]) == 50_000
    assert task.interactive_ceiling_rows(PROFILES["balanced"]) == 100_000
    assert task.interactive_ceiling_rows(PROFILES["performance"]) == 250_000


def test_estimate_formula() -> None:
    small = req(1, specs(("sma", {"n": 3})))  # 1 output
    est = task.estimate(small, 1_000, "interactive")
    assert (est.memory_mb, est.kind, est.priority) == (32, "io", "interactive")  # the floor
    wide = req(1, specs(("sma", {"n": 3}), ("bbands", {}), ("macd", {})))  # 1 + 3 + 3 outputs
    est = task.estimate(wide, 250_000, "background")
    assert est.memory_mb == 104  # ceil(250_000 * (6 + 7) * 8 * 4 / 1e6)
    assert (est.kind, est.priority) == ("io", "background")


def test_params_survive_persistence() -> None:
    r = req(7, specs(("sma", {"n": 3}), ("bbands", {"n": 20, "k": 2.5})))
    params = json.loads(json.dumps(task.request_params(r)))
    assert task.request_from_params(params) == r


# -- the task -------------------------------------------------------------------------


async def test_submit_reuses_identical_active_task(eng: EngineContext) -> None:
    iid = seeded(eng, 2)
    eng.rm.on_pressure(PressureState.CRITICAL)  # background work waits: the task stays active
    a = task.submit_compute(eng, req(iid))
    assert task.submit_compute(eng, req(iid)) == a
    other = task.submit_compute(eng, req(iid, specs(("sma", {"n": 4}))))
    assert other != a
    eng.rm.on_pressure(PressureState.NORMAL)
    assert (await finished(eng, a)).state == "completed"
    assert (await finished(eng, other)).state == "completed"
    again = task.submit_compute(eng, req(iid))
    assert again != a  # finished: a new task
    await finished(eng, again)


async def test_submit_resumes_a_paused_task(eng: EngineContext) -> None:
    """The route answers 202 with this id, so the task must be one that will make progress."""
    iid = seeded(eng, 2)
    eng.rm.on_pressure(PressureState.CRITICAL)  # keep it queued while we pause it
    a = task.submit_compute(eng, req(iid))
    eng.queue.pause(a)
    assert eng.queue.get(a).state is TaskState.PAUSED
    eng.rm.on_pressure(PressureState.NORMAL)
    assert task.submit_compute(eng, req(iid)) == a
    assert eng.queue.get(a).state is not TaskState.PAUSED
    assert (await finished(eng, a)).state == "completed"


async def test_handler_computes_all_stale_chunks_and_publishes_event(
    eng: EngineContext, kernels: Kernels
) -> None:
    iid = seeded(eng, 5)
    r = req(iid)
    assert plan_of(eng, r).stale_chunks == 5
    events = eng.bus.subscribe()
    rec = await finished(eng, task.submit_compute(eng, r))
    assert rec.state == "completed", rec.error
    assert rec.result == {"chunks": 5}
    assert kernels.calls == 10  # 5 chunks x 2 specs
    assert plan_of(eng, r).stale_chunks == 0
    assert drain(events, "analysis.updated") == [
        {"instrument_id": iid, "tf": "1h", "source": "alpaca", "start_ts": 0, "end_ts": FAR}
    ]
    rec = await finished(eng, task.submit_compute(eng, r))  # all cached: nothing to do
    assert rec.result == {"chunks": 0}
    assert kernels.calls == 10
    assert drain(events, "analysis.updated") == []


async def test_background_task_holds_under_critical_pressure_and_resumes(
    eng: EngineContext, kernels: Kernels
) -> None:
    small_batches(eng, 2 * CHUNK)  # 2 chunks per execute call
    iid = seeded(eng, 6)
    kernels.block_at = 3  # the first chunk of the 2nd batch
    tid = task.submit_compute(eng, req(iid, specs(("sma", {"n": 3}))))
    await asyncio.to_thread(kernels.reached.wait, 10)
    eng.rm.on_pressure(PressureState.CRITICAL)
    kernels.go.set()
    await wait_state(eng, tid, TaskState.WAITING_RESOURCES)  # held at the checkpoint
    held_at = kernels.calls
    await asyncio.sleep(0.3)
    assert kernels.calls == held_at  # not advancing
    assert eng.queue.get(tid).state is TaskState.WAITING_RESOURCES
    eng.rm.on_pressure(PressureState.NORMAL)
    rec = await finished(eng, tid)
    assert rec.state == "completed", rec.error
    assert rec.result == {"chunks": 6}
    assert any(n.startswith("held for") for n in rec.notes)


async def test_batches_halved_note_under_elevated(
    eng: EngineContext, monkeypatch: pytest.MonkeyPatch
) -> None:
    small_batches(eng, 4 * CHUNK)
    iid = seeded(eng, 6)
    sizes: list[int] = []
    execute = eng.analysis.execute

    def spy(plan: Plan, *, max_chunks: int, **kw: Any) -> int:
        sizes.append(max_chunks)
        return execute(plan, max_chunks=max_chunks, **kw)

    monkeypatch.setattr(eng.analysis, "execute", spy)
    eng.rm.on_pressure(PressureState.ELEVATED)
    rec = await finished(eng, task.submit_compute(eng, req(iid)))
    assert rec.state == "completed", rec.error
    assert HALVED_NOTE in rec.notes
    assert sizes and set(sizes) == {2}  # 4 chunks halved
    assert rec.result == {"chunks": 6}


async def test_cancel_stops_between_chunks_and_cache_stays_consistent(
    eng: EngineContext, kernels: Kernels
) -> None:
    iid = seeded(eng, 8)
    r = req(iid)
    kernels.block_at = 5  # the 3rd chunk's first spec (2 specs per chunk)
    tid = task.submit_compute(eng, r)
    await asyncio.to_thread(kernels.reached.wait, 10)
    eng.queue.cancel(tid)
    kernels.go.set()
    rec = await finished(eng, tid)
    assert rec.state == "cancelled"
    assert kernels.calls == 6  # the chunk in hand finished; no further chunk started
    left = await asyncio.to_thread(lambda: plan_of(eng, r).stale_chunks)
    assert left == 5  # 3 chunks stored, whole

    rec = await finished(eng, task.submit_compute(eng, r))
    assert rec.state == "completed" and rec.result == {"chunks": 5}
    resumed = await asyncio.to_thread(read_all, eng, r)
    await asyncio.to_thread(eng.analysis_cache.clear)
    fresh = await asyncio.to_thread(read_all, eng, r)
    assert resumed.equals(fresh)


async def test_planoutdated_retries_then_fails_plainly(
    eng: EngineContext, monkeypatch: pytest.MonkeyPatch
) -> None:
    iid = seeded(eng, 2)
    plans: list[int] = []
    plan = eng.analysis.plan

    def counting_plan(r: SeriesRequest) -> Plan:
        plans.append(1)
        return plan(r)

    def outdated(*_: Any, **__: Any) -> int:
        raise PlanOutdated("a sync landed")

    monkeypatch.setattr(eng.analysis, "plan", counting_plan)
    monkeypatch.setattr(eng.analysis, "execute", outdated)
    rec = await finished(eng, task.submit_compute(eng, req(iid)))
    assert rec.state == "failed"
    assert len(plans) == task.MAX_PLAN_ATTEMPTS == 3
    assert rec.error is not None
    assert rec.error.code == "analysis.data_changed"
    assert rec.error.hint == "The data changed while calculating; try again"
    assert "PlanOutdated" not in rec.error.message and "chunk" not in rec.error.message


async def test_planoutdated_once_replans_and_completes(
    eng: EngineContext, monkeypatch: pytest.MonkeyPatch
) -> None:
    iid = seeded(eng, 3)
    execute = eng.analysis.execute
    raised: list[int] = []

    def once(plan: Plan, **kw: Any) -> int:
        if not raised:
            raised.append(1)
            raise PlanOutdated("a sync landed")
        return execute(plan, **kw)

    monkeypatch.setattr(eng.analysis, "execute", once)
    rec = await finished(eng, task.submit_compute(eng, req(iid)))
    assert rec.state == "completed", rec.error
    assert rec.result == {"chunks": 3}


async def test_over_budget_estimate_fails_fast_with_plain_message(eng: EngineContext) -> None:
    eng.rm.set_profile(Profile("tiny", 64, 1, 16, 50_000, 1, 0, 8))  # 16 MB engine budget
    iid = seeded(eng, 1)
    started = time.monotonic()
    rec = await finished(eng, task.submit_compute(eng, req(iid)))
    assert time.monotonic() - started < 2
    assert rec.state == "failed"
    assert rec.error is not None and rec.error.code == "resources.over_budget"
    assert "Tiny allows" in rec.error.message
    assert rec.error.hint == "Choose a shorter date range or switch to a larger profile."


async def test_shutdown_while_computing_within_budget(
    paths: DataPaths, monkeypatch: pytest.MonkeyPatch
) -> None:
    k = Kernels()
    k.sleep_s = 0.05
    monkeypatch.setattr(service, "run_kernel", k)
    ctx = EngineContext.create(paths, SecretStore())
    try:
        await ctx.start()
        iid = seeded(ctx, 200)  # 400 kernel runs: about 20 s if left alone
        tid = task.submit_compute(ctx, req(iid))
        async with asyncio.timeout(10):
            while k.calls < 4:
                await asyncio.sleep(0.01)
        started = time.monotonic()
        await ctx.stop()
        state = ctx.queue.get(tid).state
        ctx.close()
        elapsed = time.monotonic() - started
    finally:
        ctx.close()
    assert elapsed <= 4.0 - 1.0  # 1 s is the HTTP drain, not here
    assert state is TaskState.INTERRUPTED
    assert k.calls < 400


def test_flush_touches_called_on_close(ctx: EngineContext, monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[bool] = []

    def flush(**_kw: Any) -> None:
        calls.append(ctx.market_db._closing)

    monkeypatch.setattr(ctx.analysis_cache, "flush_touches", flush)
    ctx.close()
    assert calls == [False]  # flushed while the database was still open


async def test_flush_touches_called_on_stop(
    paths: DataPaths, monkeypatch: pytest.MonkeyPatch
) -> None:
    ctx = EngineContext.create(paths, SecretStore())
    calls: list[bool] = []

    def flush(**_kw: Any) -> None:
        calls.append(ctx.market_db._closing)

    monkeypatch.setattr(ctx.analysis_cache, "flush_touches", flush)
    try:
        await ctx.start()
        await ctx.stop()
    finally:
        ctx.close()
    assert calls and calls[0] is False  # stop flushes before refusing new queries


def test_close_survives_a_failing_flush(
    ctx: EngineContext, monkeypatch: pytest.MonkeyPatch
) -> None:
    def broken(**_kw: Any) -> None:
        raise RuntimeError("boom")

    monkeypatch.setattr(ctx.analysis_cache, "flush_touches", broken)
    ctx.close()  # logs, does not raise
    assert ctx.market_db._closing


async def test_completed_task_flushes_touches(
    eng: EngineContext, monkeypatch: pytest.MonkeyPatch
) -> None:
    iid = seeded(eng, 2)
    calls: list[int] = []
    flush = eng.analysis_cache.flush_touches

    def counting(**kw: Any) -> None:
        calls.append(1)
        flush(**kw)

    monkeypatch.setattr(eng.analysis_cache, "flush_touches", counting)
    before = len(calls)
    rec = await finished(eng, task.submit_compute(eng, req(iid)))
    assert rec.state == "completed"
    assert len(calls) > before


async def test_analysis_updated_is_coalesced_per_dataset(eng: EngineContext) -> None:
    events = eng.bus.subscribe()
    data = {"instrument_id": 1, "tf": "1h", "source": "alpaca", "start_ts": 0, "end_ts": 1}
    eng.bus.publish("analysis.updated", data)
    eng.bus.publish("analysis.updated", {**data, "end_ts": 2})  # same dataset: held back
    eng.bus.publish("analysis.updated", {**data, "tf": "1D"})  # another dataset: sent
    assert [d["tf"] for d in drain(events, "analysis.updated")] == ["1h", "1D"]
    await asyncio.sleep(0.35)
    assert drain(events, "analysis.updated") == [{**data, "end_ts": 2}]


def _touch_something(ctx: EngineContext) -> None:
    from quantora_engine.analysis.cache import ChunkKey

    key = ChunkKey(1, "1h", "alpaca", "split", "all", "sma", 0)
    ctx.analysis_cache._touched[key] = 1  # a recency batch waiting to be saved


def test_busy_cache_lane_cannot_hold_shutdown(ctx: EngineContext) -> None:
    """Both flushes (stop and close) wait at most CACHE_FLUSH_TIMEOUT_S for the cache lane."""
    from quantora_engine.context import CACHE_FLUSH_TIMEOUT_S

    assert ctx.market_db._cache_lock.acquire(timeout=1)  # a long cache write is running
    try:
        _touch_something(ctx)
        started = time.monotonic()
        ctx.analysis_cache.flush_touches(lock_timeout=CACHE_FLUSH_TIMEOUT_S)
        flush_s = time.monotonic() - started
        _touch_something(ctx)
        started = time.monotonic()
        ctx.close()
        close_s = time.monotonic() - started
    finally:
        ctx.market_db._cache_lock.release()
    assert CACHE_FLUSH_TIMEOUT_S <= flush_s < CACHE_FLUSH_TIMEOUT_S + 0.2
    # flush + checkpoint (0.25) + close (0.5) is the budget; nothing waits unbounded.
    assert close_s < CACHE_FLUSH_TIMEOUT_S + 0.25 + 0.5 + 0.3


async def test_stop_skips_the_recency_flush_when_a_task_overran(
    paths: DataPaths, monkeypatch: pytest.MonkeyPatch
) -> None:
    ctx = EngineContext.create(paths, SecretStore())
    calls: list[int] = []
    monkeypatch.setattr(ctx.analysis_cache, "flush_touches", lambda **_kw: calls.append(1))

    async def overran(**_kw: Any) -> bool:
        return False

    monkeypatch.setattr(ctx.queue, "shutdown", overran)
    try:
        await ctx.start()
        await ctx.stop()
    finally:
        ctx.close()
    assert calls == [1]  # close() only; stop() skipped its flush


async def test_cache_eviction_retries_then_fails_without_claiming_data_changed(
    eng: EngineContext, monkeypatch: pytest.MonkeyPatch
) -> None:
    iid = seeded(eng, 2)

    def evicted(*_: Any, **__: Any) -> int:
        raise CacheEvicted("gone from the cache")

    monkeypatch.setattr(eng.analysis, "execute", evicted)
    rec = await finished(eng, task.submit_compute(eng, req(iid)))
    assert rec.state == "failed" and rec.error is not None
    assert rec.error.code == "analysis.data_changed"
    assert "cache is too small" in rec.error.message and "did not change" in rec.error.message
