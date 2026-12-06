"""Windowed read: assembly from cached chunks, evidence, data-quality semantics."""

from typing import Any

import numpy as np
import pyarrow as pa
import pytest

from quantora_engine.analysis import chunks, service
from quantora_engine.analysis import fingerprint as fp
from quantora_engine.analysis.cache import AnalysisCache
from quantora_engine.analysis.errors import WindowTooLarge
from quantora_engine.analysis.evidence import (
    PROVISIONAL_MESSAGE,
    EvidenceMeta,
    from_schema_metadata,
)
from quantora_engine.analysis.registry import column_names
from quantora_engine.analysis.service import AnalysisService, PlanOutdated
from quantora_engine.context import EngineContext
from quantora_engine.store.duckdb import CACHE_SCHEMA_VERSION
from tests.analysis.test_service_core import (
    CHUNK,
    FAR,
    aligned_t0,
    one_shot,
    req,
    revise,
    run_all,
    specs,
)
from tests.api.seed import HOUR, add_instrument, seed_bars


@pytest.fixture(autouse=True)
def _small_chunks(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(chunks, "CHUNK_BARS", CHUNK)


@pytest.fixture
def cache(ctx: EngineContext) -> AnalysisCache:
    return AnalysisCache(ctx.market_db, lambda: 512)


@pytest.fixture
def svc(ctx: EngineContext, cache: AnalysisCache) -> AnalysisService:
    return AnalysisService(ctx.market_db, cache, ctx.instruments, ctx.coverage)


def sql(ctx: EngineContext, q: str, args: list[object]) -> None:
    def work(conn: Any) -> None:
        conn.execute(q, args)

    ctx.market_db.write(work)


def issue(
    ctx: EngineContext, iid: int, kind: str, t_start: int, t_end: int, tf: str = "1h"
) -> None:
    sql(
        ctx,
        "INSERT INTO data_issues (instrument_id, timeframe, source, ts_start, ts_end, kind) "
        "VALUES (?, ?, 'alpaca', make_timestamp(?::BIGINT * 1000)::TIMESTAMPTZ, "
        "make_timestamp(?::BIGINT * 1000)::TIMESTAMPTZ, ?)",
        [iid, tf, t_start, t_end, kind],
    )


def evidence(table: pa.Table) -> EvidenceMeta:
    return from_schema_metadata(table.schema.metadata)


def read(svc: AnalysisService, plan: service.Plan, **kw: Any) -> tuple[pa.Table, EvidenceMeta]:
    table, ev = svc.read(plan, provisional=kw.get("provisional", False), notes=kw.get("notes", []))
    return table, ev


SMA_EMA = specs(("sma", {"n": 3}), ("ema", {"n": 3}))
ALL = specs(("sma", {"n": 3}), ("obv", {}), ("relvol", {"n": 3}), ("vwap", {}))


def test_read_assembles_window_equal_to_kernel(ctx: EngineContext, svc: AnalysisService) -> None:
    iid = add_instrument(ctx, "AAA")
    t0 = aligned_t0()
    ts = seed_bars(ctx, iid, "1h", "alpaca", 3 * CHUNK + 5, t0=t0)
    sp = specs(("sma", {"n": 3}), ("ema", {"n": 4}), ("obv", {}))
    r = req(iid, sp)
    lo, hi = ts[CHUNK - 2], ts[2 * CHUNK + 1]
    r = service.SeriesRequest(iid, "1h", "alpaca", "split", "all", lo, hi, sp)
    plan = run_all(svc, r)
    table, ev = read(svc, plan)
    n = 2 * CHUNK + 1 - (CHUNK - 2) + 1
    assert table.num_rows == n
    assert table.column("ts").to_pylist() == ts[CHUNK - 2 : 2 * CHUNK + 2]
    assert table.schema.field("ts").type == pa.int64()
    assert table.schema.field("flags").type == pa.uint8()
    for rs in sp:
        want = one_shot(ctx, r, rs)
        for name in want:
            col = f"{rs.prefix}.{name}"
            got = table.column(col)
            if name == "restart":
                assert got.type == pa.uint8()
                continue
            assert got.type == pa.float64()
            w = want[name][CHUNK - 2 : 2 * CHUNK + 2]
            g = got.to_numpy(zero_copy_only=False).astype(np.float64)
            assert np.array_equal(g, w, equal_nan=True), col
    assert ev.range_start == lo and ev.range_end == hi
    assert ev.kind == "calculated"


def test_empty_and_short_series(ctx: EngineContext, svc: AnalysisService) -> None:
    sp = specs(("sma", {"n": 5}), ("macd", {"fast": 2, "slow": 4, "signal": 3}), ("obv", {}))
    cols = ["ts"] + [c for rs in sp for c in column_names(rs)] + ["flags"]
    for n in (0, 1, 3):
        iid = add_instrument(ctx, f"S{n}")
        if n:
            seed_bars(ctx, iid, "1h", "alpaca", n)
        plan = run_all(svc, req(iid, sp))
        table, ev = read(svc, plan)
        assert table.column_names == cols
        assert table.num_rows == n
        for rs in sp:
            for c in column_names(rs):
                if c.endswith(".restart"):
                    assert table.column(c).type == pa.uint8()
                else:
                    assert table.column(c).type == pa.float64()
                    if c.startswith("sma"):
                        assert table.column(c).null_count == n
        assert ev.first_valid["sma_5.value"] is None
        if n == 0:
            assert ev.input_fingerprint == ""
        else:
            assert ev.input_fingerprint == f"{plan.specs[0].keys[-1]:016x}"
        if n == 0:
            assert ev.series_start is None
        assert [i.id for i in ev.indicators] == ["sma", "macd", "obv"]
    # A window past all bars gives an empty, typed table too.
    iid = add_instrument(ctx, "LATE")
    ts = seed_bars(ctx, iid, "1h", "alpaca", 10)
    r = service.SeriesRequest(iid, "1h", "alpaca", "split", "all", ts[-1] + 1, FAR, sp)
    table, _ = read(svc, run_all(svc, r))
    assert table.num_rows == 0 and table.column_names == cols


def test_missing_volume_range_gives_null_volume_indicators_and_note(
    ctx: EngineContext, svc: AnalysisService
) -> None:
    iid = add_instrument(ctx, "AAA")
    ts = seed_bars(ctx, iid, "1h", "alpaca", 40)
    sql(ctx, "UPDATE bars SET volume = 0 WHERE instrument_id = ?", [iid])
    issue(ctx, iid, "missing_volume", ts[0], ts[-1])
    sp = specs(("sma", {"n": 3}), ("obv", {}), ("vwap", {}), ("relvol", {"n": 3}))
    table, ev = read(svc, run_all(svc, req(iid, sp)))
    for rs in sp[1:]:
        for c in column_names(rs):
            if c.endswith(".restart"):
                continue
            assert table.column(c).null_count == 40, c
            assert ev.first_valid[c] is None
            assert ev.null_counts[c]["missing_volume"] == 40
    assert table.column("sma_3.value").null_count == 2
    assert "no volume for this range" in ev.notes
    assert not any(n.startswith("volume missing for") for n in ev.notes)
    assert ev.flagged_counts["missing_volume"] == 40


def test_partial_missing_volume_note(ctx: EngineContext, svc: AnalysisService) -> None:
    iid = add_instrument(ctx, "AAA")
    ts = seed_bars(ctx, iid, "1h", "alpaca", 20)
    sql(
        ctx,
        "UPDATE bars SET volume = 0 WHERE instrument_id = ? "
        "AND ts >= make_timestamp(?::BIGINT*1000)::TIMESTAMPTZ "
        "AND ts <= make_timestamp(?::BIGINT*1000)::TIMESTAMPTZ",
        [iid, ts[5], ts[7]],
    )
    issue(ctx, iid, "missing_volume", ts[5], ts[7])
    _, ev = read(svc, run_all(svc, req(iid, specs(("relvol", {"n": 3})))))
    assert "volume missing for 3 bars in this range" in ev.notes


def test_flagged_bars_computed_as_stored_and_flagged(
    ctx: EngineContext, svc: AnalysisService
) -> None:
    iid = add_instrument(ctx, "AAA")
    ts = seed_bars(ctx, iid, "1h", "alpaca", 30, skip={10})
    issue(ctx, iid, "gap", ts[9] + HOUR, ts[9] + HOUR)  # the missing open; bit lands on ts[10]
    issue(ctx, iid, "outlier", ts[15], ts[15])
    issue(ctx, iid, "ohlc_invalid", ts[20], ts[20])
    sp = specs(("sma", {"n": 3}), ("ema", {"n": 3}), ("rsi", {"n": 3}))
    r = req(iid, sp)
    table, ev = read(svc, run_all(svc, r))
    assert table.num_rows == 29  # nothing dropped
    flags = dict(
        zip(table.column("ts").to_pylist(), table.column("flags").to_pylist(), strict=True)
    )
    assert flags[ts[10]] == 1 and flags[ts[15]] == 16 and flags[ts[20]] == 8
    assert sum(1 for v in flags.values() if v) == 3
    assert ev.flagged_counts == {"gap": 1, "outlier": 1, "ohlc_invalid": 1}
    for rs in sp:
        want = one_shot(ctx, r, rs)
        for o, arr in want.items():
            g = table.column(f"{rs.prefix}.{o}").to_numpy(zero_copy_only=False)
            assert np.array_equal(g.astype(np.float64), arr, equal_nan=True)


def test_zero_volume_used_as_zero_and_flagged(ctx: EngineContext, svc: AnalysisService) -> None:
    iid = add_instrument(ctx, "AAA")
    ts = seed_bars(ctx, iid, "1h", "alpaca", 12)
    sql(
        ctx,
        "UPDATE bars SET volume = 0 WHERE instrument_id = ? AND ts = make_timestamp(?::BIGINT*1000)"
        "::TIMESTAMPTZ",
        [iid, ts[6]],
    )
    issue(ctx, iid, "zero_volume", ts[6], ts[6])
    sp = specs(("relvol", {"n": 3}), ("obv", {}))
    r = req(iid, sp)
    table, ev = read(svc, run_all(svc, r))
    rv = table.column("relvol_3.value").to_pylist()
    assert rv[6] == 0.0  # used as zero, not null
    assert table.column("flags").to_pylist()[6] == 4
    assert ev.flagged_counts == {"zero_volume": 1}
    assert table.column("obv.value").null_count == 0
    assert "no volume for this range" not in ev.notes


def test_evidence_fields(ctx: EngineContext, svc: AnalysisService) -> None:
    iid = add_instrument(ctx, "AAA")
    ts = seed_bars(ctx, iid, "1h", "alpaca", 2 * CHUNK + 4, scope="single_venue")
    sp = specs(("sma", {"n": 3}), ("bbands", {"n": 4, "k": 2.5}), ("obv", {}))
    r = req(iid, sp, adjust="raw", sessions="regular")
    plan = run_all(svc, r)
    table, ev = read(svc, plan, notes=["held for pressure"])
    assert ev.kind == "calculated"
    assert ev.engine_version == fp.ENGINE_VERSION
    assert ev.schema_version == CACHE_SCHEMA_VERSION
    assert (ev.instrument_id, ev.timeframe, ev.source) == (iid, "1h", "alpaca")
    assert (ev.adjust, ev.sessions) == ("raw", "regular")
    assert ev.volume_scope == "single_venue" and ev.derived_from is None
    assert ev.series_start == ts[0]
    assert ev.input_fingerprint == f"{plan.specs[0].keys[-1]:016x}"
    assert ev.first_valid["sma_3.value"] == ts[2]
    assert ev.first_valid["bbands_4_2p5.upper"] == ts[3]
    assert ev.first_valid["obv.value"] == ts[0]
    assert ev.null_counts["sma_3.value"] == {"warmup": 2}
    assert ev.null_counts["bbands_4_2p5.mid"] == {"warmup": 3}
    assert "obv.restart" not in ev.null_counts
    assert ev.flagged_counts == {}
    assert [i.params for i in ev.indicators] == [{"n": 3}, {"n": 4, "k": 2.5}, {}]
    assert ev.indicators[0].family == "trend" and ev.indicators[0].inputs == ["close"]
    assert "volume is from a single venue" in ev.notes
    assert ev.notes[-1] == "held for pressure"
    assert not ev.provisional.active
    again = evidence(table)
    assert again == ev
    assert isinstance(again.indicators[0].params["n"], int)


def test_derived_dataset_evidence(ctx: EngineContext, svc: AnalysisService) -> None:
    iid = add_instrument(ctx, "AAA")
    seed_bars(ctx, iid, "1h", "derived:alpaca-30m", 10)
    sql(
        ctx,
        "UPDATE coverage SET derived_from = 'alpaca' WHERE instrument_id = ?",
        [iid],
    )
    r = req(iid, specs(("relvol", {"n": 3})), source="derived:alpaca-30m")
    _, ev = read(svc, run_all(svc, r))
    assert ev.derived_from == "alpaca"
    assert "regular-session volume only" in ev.notes


def test_provisional_note_copy(ctx: EngineContext, svc: AnalysisService) -> None:
    iid = add_instrument(ctx, "AAA")
    seed_bars(ctx, iid, "1h", "alpaca", 10)
    plan = run_all(svc, req(iid))
    table, ev = read(svc, plan, provisional=True)
    msg = (
        "Older history is still syncing; values of trend and momentum indicators may shift "
        "slightly."
    )
    assert PROVISIONAL_MESSAGE == msg
    assert ev.provisional.active and ev.provisional.message == msg
    assert msg in ev.notes
    _, plain = read(svc, plan)
    assert not plain.provisional.active and msg not in plain.notes


def test_data_changes_between_plan_and_read(ctx: EngineContext, svc: AnalysisService) -> None:
    iid = add_instrument(ctx, "AAA")
    ts = seed_bars(ctx, iid, "1h", "alpaca", CHUNK + 5, t0=aligned_t0())
    r = service.SeriesRequest(iid, "1h", "alpaca", "split", "all", 0, ts[CHUNK - 1], SMA_EMA)
    plan = run_all(svc, r)
    before, ev_before = read(svc, plan)
    # A pure append after the window's last chunk (a sync landing later in the series).
    seed_bars(ctx, iid, "1h", "alpaca", 4, t0=ts[-1] + HOUR, base=7.0)
    after, ev_after = read(svc, plan)
    assert after.equals(before)
    assert ev_after.input_fingerprint == ev_before.input_fingerprint
    assert after.num_rows == CHUNK
    assert svc.plan(req(iid)).stale_chunks > 0


def _planned(ctx: EngineContext, svc: AnalysisService) -> tuple[int, list[int], service.Plan]:
    iid = add_instrument(ctx, "AAA")
    ts = seed_bars(ctx, iid, "1h", "alpaca", CHUNK - 3, t0=aligned_t0() + 3 * HOUR)
    return iid, ts, run_all(svc, req(iid))


def test_backfill_into_planned_chunk_is_outdated(ctx: EngineContext, svc: AnalysisService) -> None:
    iid, ts, plan = _planned(ctx, svc)
    seed_bars(ctx, iid, "1h", "alpaca", 3, t0=ts[0] - 3 * HOUR, base=5.0)
    with pytest.raises(PlanOutdated):
        read(svc, plan)
    assert svc.plan(req(iid)).stale_chunks > 0


def test_insert_inside_planned_chunk_is_outdated(ctx: EngineContext, svc: AnalysisService) -> None:
    iid = add_instrument(ctx, "AAA")
    ts = seed_bars(ctx, iid, "1h", "alpaca", CHUNK - 3, t0=aligned_t0(), skip={5})
    plan = run_all(svc, req(iid))
    seed_bars(ctx, iid, "1h", "alpaca", 1, t0=ts[4] + HOUR, base=50.0)
    with pytest.raises(PlanOutdated):
        read(svc, plan)


@pytest.mark.parametrize("kind", ["missing_volume", "outlier"])
def test_issue_added_after_execute_is_outdated(
    ctx: EngineContext, svc: AnalysisService, kind: str
) -> None:
    iid, ts, plan = _planned(ctx, svc)
    issue(ctx, iid, kind, ts[4], ts[4])
    with pytest.raises(PlanOutdated):
        read(svc, plan)


def test_revised_bar_is_outdated(ctx: EngineContext, svc: AnalysisService) -> None:
    iid, ts, plan = _planned(ctx, svc)
    revise(ctx, iid, ts[4], 999.0)
    with pytest.raises(PlanOutdated):
        read(svc, plan)


def test_first_valid_and_warmup_are_series_wide(ctx: EngineContext, svc: AnalysisService) -> None:
    iid = add_instrument(ctx, "AAA")
    ts = seed_bars(ctx, iid, "1h", "alpaca", 4 * CHUNK, t0=aligned_t0())
    sp = specs(("sma", {"n": 5}), ("obv", {}))
    deep = service.SeriesRequest(iid, "1h", "alpaca", "split", "all", ts[2 * CHUNK], ts[-1], sp)
    _, ev = read(svc, run_all(svc, deep))
    assert ev.first_valid["sma_5.value"] == ts[4]  # before the window
    assert ev.first_valid["obv.value"] == ts[0]
    assert "sma_5.value" not in ev.null_counts  # no window null is warm-up
    assert ev.series_start == ts[0]
    early = service.SeriesRequest(iid, "1h", "alpaca", "split", "all", ts[2], ts[9], sp)
    _, ev = read(svc, run_all(svc, early))
    assert ev.first_valid["sma_5.value"] == ts[4]
    assert ev.null_counts["sma_5.value"] == {"warmup": 2}


def test_chunk_removed_between_plan_and_read_needs_a_new_plan(
    ctx: EngineContext, svc: AnalysisService, cache: AnalysisCache
) -> None:
    iid = add_instrument(ctx, "AAA")
    seed_bars(ctx, iid, "1h", "alpaca", 2 * CHUNK)
    run_all(svc, req(iid))
    plan = svc.plan(req(iid))  # all valid: nothing computed by this plan
    assert plan.stale_chunks == 0
    cache.clear()
    with pytest.raises(PlanOutdated):
        read(svc, plan)


def test_evicted_chunk_falls_back_to_computed_values(
    ctx: EngineContext, svc: AnalysisService, cache: AnalysisCache
) -> None:
    iid = add_instrument(ctx, "AAA")
    seed_bars(ctx, iid, "1h", "alpaca", 2 * CHUNK)
    plan = svc.plan(req(iid))
    svc.execute(plan, max_chunks=100)
    cache.clear()  # evicted after execute computed them in this call
    table, _ = read(svc, plan)
    assert table.num_rows == 2 * CHUNK
    assert table.column("sma_3.value").null_count == 2


def test_unexecuted_plan_is_refused(ctx: EngineContext, svc: AnalysisService) -> None:
    iid = add_instrument(ctx, "AAA")
    seed_bars(ctx, iid, "1h", "alpaca", 20)
    with pytest.raises(ValueError):
        read(svc, svc.plan(req(iid)))


def test_window_too_large(
    ctx: EngineContext, svc: AnalysisService, monkeypatch: pytest.MonkeyPatch
) -> None:
    iid = add_instrument(ctx, "AAA")
    seed_bars(ctx, iid, "1h", "alpaca", 3 * CHUNK)
    monkeypatch.setattr(service, "MAX_WINDOW_BARS", 20)
    plan = run_all(svc, req(iid))
    with pytest.raises(WindowTooLarge) as e:
        read(svc, plan)
    assert e.value.code == "analysis.window_too_large"
    assert e.value.hint and "shorter" in e.value.hint


def test_first_valid_scan_fetches_each_chunk_once_per_spec(
    ctx: EngineContext, svc: AnalysisService, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The series-wide scan covers every output of a spec in one pass over its chunks."""
    iid = add_instrument(ctx, "AAA")
    ts = seed_bars(ctx, iid, "1h", "alpaca", 4 * CHUNK, t0=aligned_t0())
    sp = specs(("bbands", {"n": 5, "k": 2.0}))
    plan = run_all(
        svc, service.SeriesRequest(iid, "1h", "alpaca", "split", "all", ts[3 * CHUNK], ts[-1], sp)
    )
    calls: list[int] = []
    original = svc._chunk_values
    monkeypatch.setattr(
        svc, "_chunk_values", lambda p, s, i: (calls.append(i), original(p, s, i))[1]
    )
    _, ev = read(svc, plan)
    assert ev.first_valid["bbands_5_2p0.upper"] == ts[4]
    window_chunks = [i for i in range(len(plan.chunks)) if svc._in_window(plan, i)]
    assert len(calls) == len(set(calls)) and calls.count(0) == 1
    assert len(calls) == len(window_chunks) + 1  # the scan stops at chunk 0, where all are found


def test_hv_uses_service_periods_per_year(ctx: EngineContext, svc: AnalysisService) -> None:
    crypto = add_instrument(ctx, "BTC", "crypto")
    equity = add_instrument(ctx, "AAA")
    seed_bars(ctx, crypto, "1m", "alpaca", 40, step=60_000)
    seed_bars(ctx, equity, "30m", "alpaca", 40, step=1_800_000)
    got = {}
    for name, iid, tf in (("crypto", crypto, "1m"), ("equity", equity, "30m")):
        sp = specs(("hv", {"n": 10}), tf=tf)
        table, _ = read(svc, run_all(svc, req(iid, sp, tf=tf)))
        got[name] = table.column("hv_10.value").to_numpy(zero_copy_only=False)[-1]
    assert got["equity"] > 0
    assert got["crypto"] / got["equity"] == pytest.approx(np.sqrt(525_600 / 3_276))


def test_volume_window_null_reasons(ctx: EngineContext, svc: AnalysisService) -> None:
    iid = add_instrument(ctx, "AAA")
    ts = seed_bars(ctx, iid, "1h", "alpaca", 40)
    sql(
        ctx,
        "UPDATE bars SET volume = 0 WHERE instrument_id = ? "
        "AND ts = make_timestamp(?::BIGINT*1000)::TIMESTAMPTZ",
        [iid, ts[20]],
    )
    issue(ctx, iid, "missing_volume", ts[20], ts[20])
    sp = specs(("cmf", {"n": 5}), ("mfi", {"n": 5}), ("hv", {"n": 5}))
    table, ev = read(svc, run_all(svc, req(iid, sp)))
    assert ev.null_counts["cmf_5.value"] == {"warmup": 4, "missing_volume": 5}
    assert ev.null_counts["mfi_5.value"] == {"warmup": 5, "missing_volume": 6}
    assert ev.null_counts["hv_5.value"] == {"warmup": 5}
    assert table.column("cmf_5.value").null_count == 9


def test_zero_volume_sum_window_is_undefined(ctx: EngineContext, svc: AnalysisService) -> None:
    iid = add_instrument(ctx, "AAA")
    ts = seed_bars(ctx, iid, "1h", "alpaca", 20)
    sql(
        ctx,
        "UPDATE bars SET volume = 0 WHERE instrument_id = ? "
        "AND ts >= make_timestamp(?::BIGINT*1000)::TIMESTAMPTZ "
        "AND ts <= make_timestamp(?::BIGINT*1000)::TIMESTAMPTZ",
        [iid, ts[8], ts[13]],
    )  # genuine zeros, no missing-volume issue
    _, ev = read(svc, run_all(svc, req(iid, specs(("cmf", {"n": 3})))))
    assert ev.null_counts["cmf_3.value"] == {"warmup": 2, "undefined": 4}


def _window_req(iid: int, sp: tuple, start: int, tf: str = "1h") -> service.SeriesRequest:  # type: ignore[type-arg]
    return service.SeriesRequest(iid, tf, "alpaca", "split", "all", start, FAR, sp)


def test_missing_volume_reason_independent_of_range_start(
    ctx: EngineContext, svc: AnalysisService
) -> None:
    iid = add_instrument(ctx, "AAA")
    ts = seed_bars(ctx, iid, "1h", "alpaca", 40)
    sql(
        ctx,
        "UPDATE bars SET volume = 0 WHERE instrument_id = ? "
        "AND ts = make_timestamp(?::BIGINT*1000)::TIMESTAMPTZ",
        [iid, ts[20]],
    )
    issue(ctx, iid, "missing_volume", ts[20], ts[20])
    sp = specs(("cmf", {"n": 5}), ("mfi", {"n": 5}))
    # The missing bar sits before the range start, across the small test chunks too.
    for start_idx in (22, 21, 30):
        _, ev = read(svc, run_all(svc, _window_req(iid, sp, ts[start_idx])))
        cmf_want = max(0, 24 - start_idx + 1)  # cmf nulls: bars 20..24
        mfi_want = max(0, 25 - start_idx + 1)  # mfi nulls: bars 20..25 (n+1 window)
        assert ev.null_counts.get("cmf_5.value", {}) == (
            {"missing_volume": cmf_want} if cmf_want else {}
        )
        assert ev.null_counts.get("mfi_5.value", {}) == (
            {"missing_volume": mfi_want} if mfi_want else {}
        )


def test_hv_evidence_note_states_periods_per_year(ctx: EngineContext, svc: AnalysisService) -> None:
    crypto = add_instrument(ctx, "BTC", "crypto")
    equity = add_instrument(ctx, "AAA")
    seed_bars(ctx, crypto, "1m", "alpaca", 30, step=60_000)
    seed_bars(ctx, equity, "30m", "alpaca", 30, step=1_800_000)
    sp_c = specs(("hv", {"n": 5}), tf="1m")
    _, ev = read(svc, run_all(svc, req(crypto, sp_c, tf="1m")))
    note = next(n for n in ev.notes if n.startswith("Historical volatility"))
    assert "525600 bars per year" in note and "crypto, 1m" in note
    assert "overnight gaps are included in intraday returns" in note
    assert "same constants" not in note
    sp_e = specs(("hv", {"n": 5}), tf="30m")
    _, ev = read(svc, run_all(svc, req(equity, sp_e, tf="30m")))
    note = next(n for n in ev.notes if n.startswith("Historical volatility"))
    assert "3276 bars per year" in note and "equity, 30m" in note
    assert "same constants are used for all sessions" in note
    _, ev = read(svc, run_all(svc, req(equity, specs(("sma", {"n": 3}), tf="30m"), tf="30m")))
    assert not any(n.startswith("Historical volatility") for n in ev.notes)
