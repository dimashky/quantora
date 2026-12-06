"""The compute core: plan stale chunks from the hash chain, compute them incrementally."""

from collections.abc import Callable
from datetime import UTC, date, datetime
from typing import Any

import numpy as np
import pyarrow as pa
import pytest
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from quantora_engine.analysis import chunks, service
from quantora_engine.analysis import fingerprint as fp
from quantora_engine.analysis.annualise import periods_per_year
from quantora_engine.analysis.cache import AnalysisCache, ChunkKey
from quantora_engine.analysis.chunks import chunk_span_ms
from quantora_engine.analysis.kernels import KernelInput, State, anchor_keys, run_kernel
from quantora_engine.analysis.kernels.state import slot_keys
from quantora_engine.analysis.registry import REGISTRY, ResolvedSpec, Spec, validate_specs
from quantora_engine.analysis.service import AnalysisService, Plan, PlanOutdated, SeriesRequest
from quantora_engine.context import EngineContext
from quantora_engine.data.bars import merge_bars, read_bars
from quantora_engine.data.flags import MISSING_VOLUME_BIT, flag_page
from quantora_engine.data.providers.base import TF_MS
from quantora_engine.store.duckdb import CACHE_SCHEMA_VERSION
from tests.api.seed import HOUR, T0, add_instrument, seed_bars

CHUNK = 16
SPAN_1H = CHUNK * HOUR
FAR = 4_102_444_800_000  # 2100-01-01: an end past every bar


@pytest.fixture(autouse=True)
def _small_chunks(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(chunks, "CHUNK_BARS", CHUNK)


@pytest.fixture
def cache(ctx: EngineContext) -> AnalysisCache:
    return AnalysisCache(ctx.market_db, lambda: 512)


@pytest.fixture
def svc(ctx: EngineContext, cache: AnalysisCache) -> AnalysisService:
    return AnalysisService(ctx.market_db, cache, ctx.instruments, ctx.coverage)


class Spy:
    """Records (indicator id, first ts) for every kernel run."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, int]] = []

    def __call__(
        self, rs: ResolvedSpec, x: KernelInput, state: State | None
    ) -> tuple[dict[str, Any], State]:
        self.calls.append((rs.id, int(x.ts[0])))
        return run_kernel(rs, x, state)

    def count(self, id_: str) -> int:
        return sum(1 for i, _ in self.calls if i == id_)

    def starts(self, id_: str, tf: str = "1h") -> list[int]:
        span = chunk_span_ms(tf)
        return [t - t % span for i, t in self.calls if i == id_]


@pytest.fixture
def spy(monkeypatch: pytest.MonkeyPatch) -> Spy:
    s = Spy()
    monkeypatch.setattr(service, "run_kernel", s)
    return s


def specs(*items: tuple[str, dict[str, float]], tf: str = "1h") -> tuple[ResolvedSpec, ...]:
    return tuple(validate_specs([Spec(id=i, params=p) for i, p in items], tf=tf))


SMA_EMA = specs(("sma", {"n": 3}), ("ema", {"n": 3}))


def req(
    iid: int,
    sp: tuple[ResolvedSpec, ...] = SMA_EMA,
    *,
    tf: str = "1h",
    source: str = "alpaca",
    adjust: str = "split",
    sessions: str = "all",
    end: int = FAR,
) -> SeriesRequest:
    return SeriesRequest(iid, tf, source, adjust, sessions, 0, end, sp)


def run_all(svc: AnalysisService, r: SeriesRequest) -> Plan:
    plan = svc.plan(r)
    while svc.execute(plan, max_chunks=1000):
        pass
    assert plan.stale_chunks == 0
    return plan


def aligned_t0(tf: str = "1h") -> int:
    span = chunk_span_ms(tf)
    return (T0 // span + 1) * span


def stored(cache: AnalysisCache, plan: Plan, r: SeriesRequest, rs: ResolvedSpec) -> pa.Table:
    tables = []
    for ch in plan.chunks:
        got = cache.get(
            ChunkKey(r.instrument_id, r.tf, r.source, r.adjust, r.sessions, rs.key, ch.start)
        )
        assert got is not None
        assert got.n_rows == ch.n_bars == got.values.num_rows > 0
        tables.append(got.values)
    return pa.concat_tables(tables)


def one_shot(ctx: EngineContext, r: SeriesRequest, rs: ResolvedSpec) -> dict[str, np.ndarray]:
    page = read_bars(
        ctx.market_db, r.instrument_id, r.tf, r.source, start=0, end=FAR,
        sessions=r.sessions, adjust=r.adjust,  # type: ignore[arg-type]
    )  # fmt: skip
    page = flag_page(ctx.market_db, page, r.instrument_id, r.tf, r.source, sessions=r.sessions)  # type: ignore[arg-type]
    ts = page.column("ts").cast(pa.int64()).to_numpy()
    flags = page.column("flags").to_numpy()
    asset = ctx.instruments.get(r.instrument_id).asset_class
    x = KernelInput(
        ts=ts,
        high=page.column("high").to_numpy(),
        low=page.column("low").to_numpy(),
        close=page.column("close").to_numpy(),
        volume=page.column("volume").to_numpy(),
        volume_missing=(flags & MISSING_VOLUME_BIT) != 0,
        anchor=anchor_keys(ts, asset),
        slot=slot_keys(ts, asset),
        periods_per_year=periods_per_year(r.tf, asset),
    )
    out, _ = run_kernel(rs, x, None)
    return out


def assert_matches_one_shot(
    ctx: EngineContext, cache: AnalysisCache, plan: Plan, r: SeriesRequest
) -> None:
    for rs in r.specs:
        got = stored(cache, plan, r, rs)
        want = one_shot(ctx, r, rs)
        assert got.column_names == [o.name for o in REGISTRY[rs.id].outputs]
        for name, arr in want.items():
            col = got.column(name).to_numpy()
            assert col.dtype == np.float64
            assert col.tobytes() == arr.tobytes(), f"{rs.key}.{name}"


def revise(ctx: EngineContext, iid: int, ts: int, close: float, tf: str = "1h") -> None:
    page = pa.table(
        {
            "ts": pa.array([ts], pa.int64()).cast(pa.timestamp("ms", tz="UTC")),
            "open": [close],
            "high": [close + 1],
            "low": [close - 1],
            "close": [close],
            "volume": [1000.0],
            "session": ["regular"],
        }
    )
    merge_bars(ctx.market_db, iid, tf, "alpaca", page)


def sql(ctx: EngineContext, q: str, args: list[object]) -> None:
    def work(conn: Any) -> None:
        conn.execute(q, args)

    ctx.market_db.write(work)


# --- plan shape -----------------------------------------------------------------------------


def test_empty_dataset_gives_empty_plan(ctx: EngineContext, svc: AnalysisService) -> None:
    iid = add_instrument(ctx, "AAA")
    plan = svc.plan(req(iid))
    assert plan.chunks == [] and plan.stale_chunks == 0
    assert svc.execute(plan, max_chunks=10) == 0


def test_end_before_first_bar_gives_empty_plan(ctx: EngineContext, svc: AnalysisService) -> None:
    iid = add_instrument(ctx, "AAA")
    ts = seed_bars(ctx, iid, "1h", "alpaca", 40)
    assert svc.plan(req(iid, end=ts[0] - 1)).chunks == []


def test_plan_runs_from_first_bar_to_chunk_of_end(ctx: EngineContext, svc: AnalysisService) -> None:
    iid = add_instrument(ctx, "AAA")
    t0 = aligned_t0()
    ts = seed_bars(ctx, iid, "1h", "alpaca", 5 * CHUNK, t0=t0)
    plan = svc.plan(req(iid, end=ts[2 * CHUNK + 3]))
    assert [c.start for c in plan.chunks] == [t0, t0 + SPAN_1H, t0 + 2 * SPAN_1H]
    assert [c.n_bars for c in plan.chunks] == [CHUNK] * 3
    assert plan.stale_chunks == 3 and plan.cursor == 0
    for sp in plan.specs:
        assert all(sp.stale) and len(sp.keys) == 3
    ema = next(sp for sp in plan.specs if sp.spec.id == "ema")
    assert ema.keys[0] == fp.chain_key(
        fp.FIRST_LINK,
        plan.chunks[0].input_hash,
        ema.spec.key,
        fp.ENGINE_VERSION,
        CACHE_SCHEMA_VERSION,
    )
    assert ema.keys[1] == fp.chain_key(
        ema.keys[0],
        plan.chunks[1].input_hash,
        ema.spec.key,
        fp.ENGINE_VERSION,
        CACHE_SCHEMA_VERSION,
    )


def test_sessions_bound_the_first_bar(ctx: EngineContext, svc: AnalysisService) -> None:
    iid = add_instrument(ctx, "AAA")
    t0 = aligned_t0()
    seed_bars(ctx, iid, "1h", "alpaca", CHUNK, t0=t0, session="pre")
    seed_bars(ctx, iid, "1h", "alpaca", CHUNK, t0=t0 + SPAN_1H)
    assert len(svc.plan(req(iid, sessions="all")).chunks) == 2
    plan = svc.plan(req(iid, sessions="regular"))
    assert [c.start for c in plan.chunks] == [t0 + SPAN_1H]


# --- incremental compute --------------------------------------------------------------------


@settings(
    max_examples=15,
    deadline=None,
    suppress_health_check=[HealthCheck.function_scoped_fixture],
)
@given(
    n=st.integers(1, 70),
    extra=st.integers(1, 40),
    gap=st.integers(0, 3),
    step=st.integers(1, 5),
)
def test_chunked_incremental_equals_one_shot(
    ctx: EngineContext, svc: AnalysisService, cache: AnalysisCache,
    n: int, extra: int, gap: int, step: int,
) -> None:  # fmt: skip
    iid = add_instrument(ctx, f"H{n}_{extra}_{gap}_{step}_{len(ctx.instruments.list())}")
    all_specs = specs(  # all nine (two validated groups: a request takes at most eight)
        ("sma", {"n": 3}), ("ema", {"n": 4}), ("bbands", {"n": 5}), ("rsi", {"n": 3}),
        ("macd", {"fast": 2, "slow": 4, "signal": 3}),
    ) + specs(("atr", {"n": 3}), ("obv", {}), ("vwap", {}), ("relvol", {"n": 3}))  # fmt: skip
    r = req(iid, all_specs)
    ts = seed_bars(ctx, iid, "1h", "alpaca", n, step=step * HOUR)
    plan = svc.plan(r)
    while svc.execute(plan, max_chunks=step):  # in small batches, carrying state in memory
        pass
    assert_matches_one_shot(ctx, cache, plan, r)
    # Append (after a possible gap) and continue from the cache.
    seed_bars(ctx, iid, "1h", "alpaca", extra, step=step * HOUR, t0=ts[-1] + (gap + 1) * HOUR,
              base=50.0)  # fmt: skip
    plan = run_all(svc, r)
    assert_matches_one_shot(ctx, cache, plan, r)


def test_new_bar_recomputes_only_last_chunk(
    ctx: EngineContext, svc: AnalysisService, cache: AnalysisCache, spy: Spy
) -> None:
    iid = add_instrument(ctx, "AAA")
    ts = seed_bars(ctx, iid, "1h", "alpaca", 70)
    r = req(iid)
    first = run_all(svc, r)
    assert spy.count("sma") == spy.count("ema") == len(first.chunks) >= 5
    spy.calls.clear()
    seed_bars(ctx, iid, "1h", "alpaca", 1, t0=ts[-1] + HOUR, base=7.0)
    plan = svc.plan(r)
    assert plan.stale_chunks == 1
    assert svc.execute(plan, max_chunks=100) == 1
    assert spy.count("sma") == spy.count("ema") == 1
    assert plan.stale_chunks == 0
    assert_matches_one_shot(ctx, cache, plan, r)


def test_recursive_break_recomputes_to_the_end(
    ctx: EngineContext, svc: AnalysisService, cache: AnalysisCache, spy: Spy
) -> None:
    iid = add_instrument(ctx, "AAA")
    t0 = aligned_t0()
    ts = seed_bars(ctx, iid, "1h", "alpaca", 5 * CHUNK, t0=t0)
    r = req(iid)
    run_all(svc, r)
    spy.calls.clear()
    revise(ctx, iid, ts[CHUNK + 5], 999.0)  # chunk 2 of 5, far from its end
    plan = svc.plan(r)
    ema = next(sp for sp in plan.specs if sp.spec.id == "ema")
    assert ema.stale == [False, True, True, True, True]
    assert plan.stale_chunks == 4  # sma's later chunks wait on chunk 2's new state
    svc.execute(plan, max_chunks=100)
    assert spy.starts("ema") == [t0 + k * SPAN_1H for k in range(1, 5)]
    assert spy.starts("sma") == [t0 + SPAN_1H]
    assert plan.stale_chunks == 0
    assert_matches_one_shot(ctx, cache, plan, r)


def test_rolling_change_near_chunk_end_spills_into_next(
    ctx: EngineContext, svc: AnalysisService, cache: AnalysisCache, spy: Spy
) -> None:
    iid = add_instrument(ctx, "AAA")
    t0 = aligned_t0()
    ts = seed_bars(ctx, iid, "1h", "alpaca", 5 * CHUNK, t0=t0)
    r = req(iid)
    run_all(svc, r)
    spy.calls.clear()
    revise(ctx, iid, ts[2 * CHUNK - 1], 999.0)  # last bar of chunk 2: in sma's carried tail
    plan = svc.plan(r)
    svc.execute(plan, max_chunks=100)
    assert spy.starts("sma") == [t0 + SPAN_1H, t0 + 2 * SPAN_1H]
    assert_matches_one_shot(ctx, cache, plan, r)


def test_prepend_invalidates_recursive_but_not_rolling_tail_chunks(
    ctx: EngineContext, svc: AnalysisService, cache: AnalysisCache, spy: Spy
) -> None:
    iid = add_instrument(ctx, "AAA")
    t0 = aligned_t0()
    seed_bars(ctx, iid, "1h", "alpaca", 4 * CHUNK, t0=t0)
    r = req(iid)
    run_all(svc, r)
    spy.calls.clear()
    seed_bars(ctx, iid, "1h", "alpaca", CHUNK, t0=t0 - SPAN_1H, base=10.0)  # one chunk earlier
    plan = svc.plan(r)
    assert len(plan.chunks) == 5 and plan.chunks[0].start == t0 - SPAN_1H
    svc.execute(plan, max_chunks=100)
    assert spy.count("ema") == 5
    # sma: the new chunk, and the old first chunk (it now starts from carried state); the old
    # first chunk's tail is unchanged, so the later chunks stay valid.
    assert spy.starts("sma") == [t0 - SPAN_1H, t0]
    assert_matches_one_shot(ctx, cache, plan, r)


def test_params_change_misses(ctx: EngineContext, svc: AnalysisService) -> None:
    iid = add_instrument(ctx, "AAA")
    seed_bars(ctx, iid, "1h", "alpaca", 40)
    run_all(svc, req(iid))
    assert svc.plan(req(iid)).stale_chunks == 0
    plan = svc.plan(req(iid, specs(("sma", {"n": 4}), ("ema", {"n": 3}))))
    assert plan.stale_chunks == len(plan.chunks)
    sma = next(sp for sp in plan.specs if sp.spec.id == "sma")
    assert all(sma.stale)


def test_engine_version_bump_misses(
    ctx: EngineContext, svc: AnalysisService, monkeypatch: pytest.MonkeyPatch
) -> None:
    iid = add_instrument(ctx, "AAA")
    seed_bars(ctx, iid, "1h", "alpaca", 40)
    run_all(svc, req(iid))
    monkeypatch.setattr(fp, "ENGINE_VERSION", "5")
    plan = svc.plan(req(iid))
    assert plan.stale_chunks == len(plan.chunks)
    assert all(all(sp.stale) for sp in plan.specs)


def _split(ctx: EngineContext, iid: int, ts: list[int]) -> SeriesRequest:
    ex = datetime.fromtimestamp(ts[40] / 1000, UTC).date() + (date(2000, 1, 2) - date(2000, 1, 1))
    sql(ctx, "INSERT INTO corporate_actions VALUES (?, ?, 'split', 2.0, NULL, 'alpaca')", [iid, ex])
    return req(iid)


def _revision(ctx: EngineContext, iid: int, ts: list[int]) -> SeriesRequest:
    revise(ctx, iid, ts[20], 3.0)
    return req(iid)


def _prepend(ctx: EngineContext, iid: int, ts: list[int]) -> SeriesRequest:
    seed_bars(ctx, iid, "1h", "alpaca", 3, t0=ts[0] - 3 * HOUR, base=5.0)
    return req(iid)


def _issue(ctx: EngineContext, iid: int, ts: list[int]) -> SeriesRequest:
    sql(
        ctx,
        "INSERT INTO data_issues (instrument_id, timeframe, source, ts_start, ts_end, kind) "
        "VALUES (?, '1h', 'alpaca', make_timestamp(?::BIGINT * 1000)::TIMESTAMPTZ, "
        "make_timestamp(?::BIGINT * 1000)::TIMESTAMPTZ, 'missing_volume')",
        [iid, ts[30], ts[33]],
    )
    return req(iid)


def _source(ctx: EngineContext, iid: int, ts: list[int]) -> SeriesRequest:
    seed_bars(ctx, iid, "1h", "import:a.csv", len(ts))
    return req(iid, source="import:a.csv")


def _sessions(ctx: EngineContext, iid: int, ts: list[int]) -> SeriesRequest:
    return req(iid, sessions="regular")


def _adjust(ctx: EngineContext, iid: int, ts: list[int]) -> SeriesRequest:
    return req(iid, adjust="raw")


CHANGES: dict[str, Callable[[EngineContext, int, list[int]], SeriesRequest]] = {
    "split": _split,
    "revision": _revision,
    "prepend": _prepend,
    "issue": _issue,
    "source": _source,
    "sessions": _sessions,
    "adjust": _adjust,
}


@pytest.mark.parametrize("change", list(CHANGES))
def test_nothing_stale_is_served(
    ctx: EngineContext, svc: AnalysisService, cache: AnalysisCache, change: str
) -> None:
    iid = add_instrument(ctx, "AAA")
    sp = specs(("sma", {"n": 3}), ("ema", {"n": 3}), ("relvol", {"n": 3}), ("obv", {}))
    ts = seed_bars(ctx, iid, "1h", "alpaca", 70)
    run_all(svc, req(iid, sp))
    assert svc.plan(req(iid, sp)).stale_chunks == 0
    r = CHANGES[change](ctx, iid, ts)
    r = SeriesRequest(r.instrument_id, r.tf, r.source, r.adjust, r.sessions, 0, FAR, sp)
    plan = svc.plan(r)
    assert plan.stale_chunks > 0
    for s in plan.specs:
        assert any(s.stale), s.spec.key
    run_all(svc, r)
    plan = svc.plan(r)
    assert plan.stale_chunks == 0
    assert_matches_one_shot(ctx, cache, plan, r)


# --- execute control ------------------------------------------------------------------------


def test_max_chunks_and_should_stop(
    ctx: EngineContext, svc: AnalysisService, cache: AnalysisCache, spy: Spy
) -> None:
    iid = add_instrument(ctx, "AAA")
    seed_bars(ctx, iid, "1h", "alpaca", 5 * CHUNK, t0=aligned_t0())
    r = req(iid)
    plan = svc.plan(r)
    assert svc.execute(plan, max_chunks=5, should_stop=lambda: True) == 0
    assert spy.calls == []
    assert svc.execute(plan, max_chunks=2) == 2
    assert plan.stale_chunks == 3 and plan.cursor == 2
    polls: list[int] = []

    def stop() -> bool:
        polls.append(1)
        return len(polls) > 2  # polled before each chunk: two run, the third is refused

    assert svc.execute(plan, max_chunks=100, should_stop=stop) == 2
    assert svc.execute(plan, max_chunks=100) == 1
    assert svc.execute(plan, max_chunks=100) == 0
    assert spy.count("ema") == 5
    assert_matches_one_shot(ctx, cache, plan, r)


def test_carried_state_is_used_between_calls(
    ctx: EngineContext, svc: AnalysisService, cache: AnalysisCache,
    monkeypatch: pytest.MonkeyPatch,
) -> None:  # fmt: skip
    iid = add_instrument(ctx, "AAA")
    seed_bars(ctx, iid, "1h", "alpaca", 5 * CHUNK, t0=aligned_t0())
    plan = svc.plan(req(iid))
    gets: list[ChunkKey] = []
    real_get = cache.get

    def counting_get(key: ChunkKey) -> Any:
        gets.append(key)
        return real_get(key)

    monkeypatch.setattr(cache, "get", counting_get)
    while svc.execute(plan, max_chunks=1):
        pass
    assert gets == []  # every chunk took its state from memory


def test_evicted_previous_chunk_is_recomputed(
    ctx: EngineContext, svc: AnalysisService, cache: AnalysisCache, spy: Spy
) -> None:
    iid = add_instrument(ctx, "AAA")
    t0 = aligned_t0()
    ts = seed_bars(ctx, iid, "1h", "alpaca", 5 * CHUNK, t0=t0)
    r = req(iid)
    run_all(svc, r)
    revise(ctx, iid, ts[3 * CHUNK + 2], 999.0)  # chunk 4
    plan = svc.plan(r)
    spy.calls.clear()
    # Chunk 3 is evicted after planning: its state is gone, so it is recomputed first.
    for rs in r.specs:

        def drop(conn: Any, key: str = rs.key) -> None:
            conn.execute(
                "DELETE FROM ac.chunks WHERE spec_key = ? AND chunk_start = ?",
                [key, t0 + 2 * SPAN_1H],
            )

        ctx.market_db.cache_write(drop)
    svc.execute(plan, max_chunks=100)
    assert spy.starts("ema") == [t0 + 2 * SPAN_1H, t0 + 3 * SPAN_1H, t0 + 4 * SPAN_1H]
    assert spy.starts("sma") == [t0 + 2 * SPAN_1H, t0 + 3 * SPAN_1H]
    assert plan.stale_chunks == 0
    assert_matches_one_shot(ctx, cache, plan, r)


def test_execute_refines_rolling_keys_before_budget_stop(
    ctx: EngineContext, svc: AnalysisService, cache: AnalysisCache
) -> None:
    iid = add_instrument(ctx, "AAA")
    t0 = aligned_t0()
    seed_bars(ctx, iid, "1h", "alpaca", 6 * CHUNK, t0=t0)
    r = req(iid, specs(("sma", {"n": 3})))
    run_all(svc, r)
    for k in (2, 3):  # evict two middle chunks: every later chunk is planned stale

        def drop(conn: Any, key: str = r.specs[0].key, k: int = k) -> None:
            conn.execute(
                "DELETE FROM ac.chunks WHERE spec_key = ? AND chunk_start = ?",
                [key, t0 + k * SPAN_1H],
            )

        ctx.market_db.cache_write(drop)
    plan = svc.plan(r)
    assert plan.stale_chunks == 4  # an upper bound: chunks 4 and 5 are still valid
    assert svc.execute(plan, max_chunks=2) == 2
    assert plan.stale_chunks == 0  # the valid later chunks were refined, not left stale


def test_data_changed_after_planning_is_refused(
    ctx: EngineContext, svc: AnalysisService, cache: AnalysisCache
) -> None:
    iid = add_instrument(ctx, "AAA")
    t0 = aligned_t0()
    ts = seed_bars(ctx, iid, "1h", "alpaca", 3 * CHUNK, t0=t0)
    r = req(iid)
    plan = svc.plan(r)
    assert svc.execute(plan, max_chunks=1) == 1
    revise(ctx, iid, ts[CHUNK + 1], 999.0)  # a sync lands in chunk 2 before it is read
    with pytest.raises(PlanOutdated):
        svc.execute(plan, max_chunks=10)
    stored_starts = cache.get_keys(
        ChunkKey(iid, "1h", "alpaca", "split", "all", SMA_EMA[0].key, 0),
        [c.start for c in plan.chunks],
    )
    assert list(stored_starts) == [t0]  # nothing written under the old fingerprint
    plan = run_all(svc, r)
    assert_matches_one_shot(ctx, cache, plan, r)


# --- sparse data and every timeframe ---------------------------------------------------------


@pytest.mark.parametrize("tf", list(TF_MS))
def test_every_timeframe_sparse_is_finite_and_never_empty(
    ctx: EngineContext, cache: AnalysisCache, tf: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(chunks, "CHUNK_BARS", 4)
    svc = AnalysisService(ctx.market_db, cache, ctx.instruments, ctx.coverage)
    iid = add_instrument(ctx, "AAA")
    step = TF_MS[tf]
    # 30 slots with a hole of 13 (several whole empty chunks) and scattered gaps.
    skip = set(range(5, 18)) | {20, 23, 27}
    ts = seed_bars(ctx, iid, tf, "alpaca", 30, step=step, t0=T0 - T0 % step, skip=skip)
    r = req(iid, specs(("sma", {"n": 2}), ("ema", {"n": 2}), tf=tf), tf=tf)
    plan = svc.plan(r)
    assert sum(c.n_bars for c in plan.chunks) == len(ts)
    assert all(c.n_bars > 0 for c in plan.chunks)
    starts = [c.start for c in plan.chunks]
    assert starts == sorted(set(starts))
    calls = 0
    while svc.execute(plan, max_chunks=1):
        calls += 1
        assert calls <= len(plan.chunks)
    assert calls == len(plan.chunks)
    assert svc.plan(r).stale_chunks == 0
    assert_matches_one_shot(ctx, cache, plan, r)


def test_missing_volume_everywhere_gives_null_volume_indicators(
    ctx: EngineContext, svc: AnalysisService, cache: AnalysisCache
) -> None:
    iid = add_instrument(ctx, "AAA")
    ts = seed_bars(ctx, iid, "1h", "alpaca", 50)
    sql(
        ctx,
        "INSERT INTO data_issues (instrument_id, timeframe, source, ts_start, ts_end, kind) "
        "VALUES (?, '1h', 'alpaca', make_timestamp(?::BIGINT * 1000)::TIMESTAMPTZ, "
        "make_timestamp(?::BIGINT * 1000)::TIMESTAMPTZ, 'missing_volume')",
        [iid, ts[0], ts[-1]],
    )
    r = req(iid, specs(("obv", {}), ("vwap", {}), ("relvol", {"n": 3})))
    plan = run_all(svc, r)
    for rs in r.specs:
        values = stored(cache, plan, r, rs).column("value").to_numpy()
        assert np.isnan(values).all(), rs.key


def test_kernel_input_carries_periods_per_year(
    ctx: EngineContext, svc: AnalysisService, monkeypatch: pytest.MonkeyPatch
) -> None:
    iid = add_instrument(ctx, "AAA")
    seed_bars(ctx, iid, "1h", "alpaca", 40)
    seen: list[float] = []
    real = service.run_kernel

    def spy(rs: ResolvedSpec, x: KernelInput, state: State | None):  # type: ignore[no-untyped-def]
        seen.append(x.periods_per_year)
        return real(rs, x, state)

    monkeypatch.setattr(service, "run_kernel", spy)
    run_all(svc, req(iid))
    asset = ctx.instruments.get(iid).asset_class
    assert seen and set(seen) == {periods_per_year("1h", asset)}


# --- the thirteen Phase 2B.1 indicators, through the service ----------------------------------

NEW_IDS = (
    "stoch", "willr", "roc", "cci", "cmf", "mfi", "hv",
    "adx", "supertrend", "keltner", "ad", "stochrsi", "ichimoku",
)  # fmt: skip
SMALL: dict[str, dict[str, float]] = {
    "stoch": {"n": 5, "k": 3, "d": 3},
    "willr": {"n": 5},
    "roc": {"n": 4},
    "cci": {"n": 6},
    "cmf": {"n": 5},
    "mfi": {"n": 5},
    "hv": {"n": 5},
    "adx": {"n": 4},
    "supertrend": {"n": 3, "mult": 2.0},
    "keltner": {"ema": 5, "atr": 3, "mult": 1.5},
    "ad": {},
    "stochrsi": {"rsi": 4, "stoch": 4, "k": 2, "d": 2},
    "ichimoku": {"tenkan": 3, "kijun": 6, "senkou_b": 12},
}
NEW_RECURSIVE = frozenset(i for i in NEW_IDS if REGISTRY[i].recursive)


def new_specs(params: dict[str, dict[str, float]]) -> list[tuple[ResolvedSpec, ...]]:
    """The thirteen ids as two requests (a request takes at most eight specs)."""
    resolved = [specs((i, params.get(i, {})))[0] for i in NEW_IDS]
    return [tuple(resolved[:8]), tuple(resolved[8:])]


def seed_walk(
    ctx: EngineContext, iid: int, n: int, *, t0: int = T0, seed: int = 5, tf: str = "1h"
) -> list[int]:
    """A random walk with real ranges, varied volume and a few flat (high == low) bars."""
    rng = np.random.default_rng(seed)
    close = 100.0 * np.exp(np.cumsum(rng.normal(0.0, 0.01, n)))
    open_ = np.concatenate([[100.0], close[:-1]])
    high = np.maximum(open_, close) + np.abs(rng.normal(0.0, 0.3, n))
    low = np.minimum(open_, close) - np.abs(rng.normal(0.0, 0.3, n))
    for i in range(7, n, 23):  # flat bars: CLV, %R, stoch and CCI degenerate paths
        high[i] = low[i] = open_[i] = close[i]
    ts = [t0 + i * TF_MS[tf] for i in range(n)]
    page = pa.table(
        {
            "ts": pa.array(ts, pa.int64()).cast(pa.timestamp("ms", tz="UTC")),
            "open": open_, "high": high, "low": low, "close": close,
            "volume": rng.lognormal(6.0, 0.5, n),
            "session": ["regular"] * n,
        }
    )  # fmt: skip
    merge_bars(ctx.market_db, iid, tf, "alpaca", page)
    ctx.coverage.upsert_from_bars(
        iid, tf, "alpaca", volume_scope="consolidated", turnover_kind="none"
    )
    return ts


def missing_volume(ctx: EngineContext, iid: int, first: int, last: int) -> None:
    sql(
        ctx,
        "INSERT INTO data_issues (instrument_id, timeframe, source, ts_start, ts_end, kind) "
        "VALUES (?, '1h', 'alpaca', make_timestamp(?::BIGINT * 1000)::TIMESTAMPTZ, "
        "make_timestamp(?::BIGINT * 1000)::TIMESTAMPTZ, 'missing_volume')",
        [iid, first, last],
    )


@pytest.mark.parametrize("params", [SMALL, {}], ids=["small", "defaults"])
def test_all_new_indicators_serve_chunked_equals_one_shot_through_the_service(
    ctx: EngineContext, svc: AnalysisService, cache: AnalysisCache,
    params: dict[str, dict[str, float]],
) -> None:  # fmt: skip
    iid = add_instrument(ctx, "AAA")
    ts = seed_walk(ctx, iid, 9 * CHUNK + 5)  # ten chunks, the last one partial
    missing_volume(ctx, iid, ts[30], ts[32])  # a missing-volume stretch inside the series
    groups = [req(iid, g) for g in new_specs(params)]
    assert [len(r.specs) for r in groups] == [8, 5]
    for r in groups:
        plan = svc.plan(r)
        assert len(plan.chunks) >= 3
        while svc.execute(plan, max_chunks=2):  # small batches: state carried in memory
            pass
        assert_matches_one_shot(ctx, cache, plan, r)
    seed_walk(ctx, iid, 20, t0=ts[-1] + HOUR, seed=9)  # append, then continue from the cache
    for r in groups:
        plan = svc.plan(r)
        while svc.execute(plan, max_chunks=1):
            pass
        assert plan.stale_chunks == 0
        assert_matches_one_shot(ctx, cache, plan, r)


@pytest.mark.parametrize("change", list(CHANGES))
def test_invalidation_matrix_rows_for_new_ids(
    ctx: EngineContext, svc: AnalysisService, cache: AnalysisCache, change: str
) -> None:
    iid = add_instrument(ctx, "AAA")
    sp = tuple(
        specs(*[(i, SMALL[i]) for i in ("stoch", "cmf", "ichimoku", "adx", "supertrend", "ad")])
    )
    ts = seed_walk(ctx, iid, 70)
    run_all(svc, req(iid, sp))
    assert svc.plan(req(iid, sp)).stale_chunks == 0
    r = CHANGES[change](ctx, iid, ts)
    r = SeriesRequest(r.instrument_id, r.tf, r.source, r.adjust, r.sessions, 0, FAR, sp)
    plan = svc.plan(r)
    assert plan.stale_chunks > 0
    for s in plan.specs:
        assert any(s.stale), s.spec.key
    run_all(svc, r)
    plan = svc.plan(r)
    assert plan.stale_chunks == 0
    assert_matches_one_shot(ctx, cache, plan, r)


def test_new_ids_recompute_only_what_changed(
    ctx: EngineContext, svc: AnalysisService, cache: AnalysisCache, spy: Spy
) -> None:
    iid = add_instrument(ctx, "AAA")
    t0 = aligned_t0()
    ts = seed_walk(ctx, iid, 5 * CHUNK - 3, t0=t0)  # the last chunk has room for a new bar
    reqs = [req(iid, g) for g in new_specs(SMALL)]
    chunk = [t0 + k * SPAN_1H for k in range(5)]

    def refresh() -> None:
        for r in reqs:
            assert_matches_one_shot(ctx, cache, run_all(svc, r), r)

    refresh()
    spy.calls.clear()  # one new bar: only the last chunk, for every id
    seed_walk(ctx, iid, 1, t0=ts[-1] + HOUR, seed=3)
    refresh()
    for i in NEW_IDS:
        assert spy.starts(i) == [chunk[4]], i

    spy.calls.clear()  # revise early in chunk 1: recursive ids redo the rest, rolling ids only it
    revise(ctx, iid, ts[CHUNK + 1], 999.0)
    refresh()
    for i in NEW_IDS:
        assert sorted(set(spy.starts(i))) == (chunk[1:] if i in NEW_RECURSIVE else [chunk[1]]), i

    spy.calls.clear()  # a chunk of earlier history: recursive ids redo everything
    seed_walk(ctx, iid, CHUNK, t0=t0 - SPAN_1H, seed=4)
    refresh()
    for i in NEW_IDS:
        want = [t0 - SPAN_1H, t0] if i not in NEW_RECURSIVE else [t0 - SPAN_1H, *chunk]
        assert sorted(set(spy.starts(i))) == want, i


def test_vwap_style_intraday_rules_unchanged(
    ctx: EngineContext, svc: AnalysisService, cache: AnalysisCache
) -> None:
    assert {i for i, d in REGISTRY.items() if d.intraday_only} == {"vwap", "relvol_tod"}
    for tf in ("1D", "1W", "1M"):  # none of the thirteen is refused above 4h
        assert len(validate_specs([Spec(id=i) for i in NEW_IDS[:8]], tf=tf)) == 8
        assert len(validate_specs([Spec(id=i) for i in NEW_IDS[8:]], tf=tf)) == 5
    iid = add_instrument(ctx, "AAA")
    ts = seed_walk(ctx, iid, 3 * 24)
    r = req(iid, specs(("vwap", {}), ("ad", {}), ("obv", {})))
    plan = run_all(svc, r)
    vwap = stored(cache, plan, r, r.specs[0]).column("value").to_numpy()
    page = read_bars(ctx.market_db, iid, "1h", "alpaca", start=0, end=FAR, adjust="split")
    tp = (
        page.column("high").to_numpy() + page.column("low").to_numpy()
        + page.column("close").to_numpy()
    ) / 3  # fmt: skip
    anchor = anchor_keys(np.array(ts, dtype=np.int64), "equity")
    firsts = np.flatnonzero(np.diff(anchor, prepend=anchor[0] - 1) != 0)
    assert len(firsts) >= 3
    np.testing.assert_allclose(vwap[firsts], tp[firsts], rtol=1e-12)  # restarts each session
    assert_matches_one_shot(ctx, cache, plan, r)


def test_relvol_tod_chunked_service_matches_one_shot(
    ctx: EngineContext, svc: AnalysisService, cache: AnalysisCache
) -> None:
    iid = add_instrument(ctx, "AAA")
    seed_walk(ctx, iid, 5 * 24)
    r = req(iid, specs(("relvol_tod", {"n": 2})))
    plan = run_all(svc, r)
    assert len(plan.chunks) > 1
    assert_matches_one_shot(ctx, cache, plan, r)


def test_pv_flow_and_breakout_service_match_one_shot(
    ctx: EngineContext, svc: AnalysisService, cache: AnalysisCache
) -> None:
    iid = add_instrument(ctx, "AAA")
    seed_walk(ctx, iid, 5 * 24)
    r = req(iid, specs(("pv_flow", {"n": 4}), ("breakout", {"n": 5, "rv": 3})))
    plan = run_all(svc, r)
    assert len(plan.chunks) > 1
    assert_matches_one_shot(ctx, cache, plan, r)


def test_phase2c_indicators_chunked_equals_one_shot_via_service(
    ctx: EngineContext, svc: AnalysisService, cache: AnalysisCache
) -> None:
    iid = add_instrument(ctx, "AAA")
    ts = seed_walk(ctx, iid, 9 * CHUNK + 5)  # ten chunks, the last one partial
    missing_volume(ctx, iid, ts[30], ts[32])  # a missing-volume stretch inside the series
    r = req(
        iid,
        specs(
            ("relvol_tod", {"n": 2}),
            ("pv_flow", {"n": 4}),
            ("breakout", {"n": 5, "rv": 3}),
        ),
    )
    plan = svc.plan(r)
    assert len(plan.chunks) >= 3
    while svc.execute(plan, max_chunks=2):  # small batches: state carried in memory
        pass
    assert_matches_one_shot(ctx, cache, plan, r)
    seed_walk(ctx, iid, 20, t0=ts[-1] + HOUR, seed=9)  # append, then continue from the cache
    plan = svc.plan(r)
    while svc.execute(plan, max_chunks=1):
        pass
    assert plan.stale_chunks == 0
    assert_matches_one_shot(ctx, cache, plan, r)


def test_swing_chunked_equals_one_shot_via_service(
    ctx: EngineContext, svc: AnalysisService, cache: AnalysisCache
) -> None:
    iid = add_instrument(ctx, "AAA")
    ts = seed_walk(ctx, iid, 5 * CHUNK + 7)
    r = req(iid, specs(("swing", {"k": 4})))
    plan = svc.plan(r)
    assert len(plan.chunks) >= 3
    while svc.execute(plan, max_chunks=2):
        pass
    assert_matches_one_shot(ctx, cache, plan, r)
    seed_walk(ctx, iid, 20, t0=ts[-1] + HOUR, seed=9)  # append, then continue from the cache
    plan = svc.plan(r)
    while svc.execute(plan, max_chunks=1):
        pass
    assert plan.stale_chunks == 0
    assert_matches_one_shot(ctx, cache, plan, r)
