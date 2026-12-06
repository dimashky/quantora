"""Regime labels, segments and summaries. Expected values are hand-built or plain loops."""

import math

import numpy as np
import pytest

from quantora_engine.analysis import regimes as rg
from quantora_engine.analysis.stats import StatBars

DAY = 86_400_000


def bars_from(close: list[float], wick: float = 0.01) -> StatBars:
    c = np.array(close, dtype=np.float64)
    n = len(c)
    return StatBars(
        ts=np.arange(n, dtype=np.int64) * DAY,
        high=c * (1.0 + wick),
        low=c * (1.0 - wick),
        close=c,
        volume=np.full(n, 1000.0),
        volume_missing=np.zeros(n, dtype=np.bool_),
    )


def wavy(n: int) -> list[float]:
    """A deterministic series with trends, swings and a crash, built from a closed formula."""
    out = []
    for i in range(n):
        v = 100.0 * math.exp(0.002 * i + 0.05 * math.sin(i / 7.0) + 0.03 * math.sin(i * 1.9))
        if 150 <= i < 190:
            v *= 0.78
        out.append(v)
    return out


# --- trend ----------------------------------------------------------------------------------


def test_regime_trend_hand_cases_and_boundaries() -> None:
    f = rg.classify_trend
    # exactly +-0.1 % is sideways; just beyond is not
    assert f(101.0, 100.0, 0.1) == "sideways"
    assert f(99.0, 100.0, -0.1) == "sideways"
    assert f(101.0, 100.0, 0.1001) == "up"
    assert f(99.0, 100.0, -0.1001) == "down"
    # the close must be on the same side of the average as the slope
    assert f(99.0, 100.0, 5.0) == "sideways"
    assert f(101.0, 100.0, -5.0) == "sideways"
    assert f(100.0, 100.0, 5.0) == "sideways"  # at the average is neither above nor below
    # the slope of 1001 over 1000 is 0.1 % up to rounding: still sideways
    assert rg.slope_pct(1001.0, 1000.0) == pytest.approx(0.1, abs=1e-9)
    assert f(1002.0, 1001.0, rg.slope_pct(1001.0, 1000.0)) == "sideways"
    assert f(1002.0, 1001.0, rg.slope_pct(1001.2, 1000.0)) == "up"

    up = rg.label_series(bars_from([100.0 + i for i in range(100)])).trend
    assert up[:59] == [None] * 59  # nothing before 60 bars exist
    assert set(up[59:]) == {"up"}
    down = rg.label_series(bars_from([300.0 - i for i in range(100)])).trend
    assert down[:59] == [None] * 59 and set(down[59:]) == {"down"}
    flat = rg.label_series(bars_from([100.0] * 80)).trend
    assert set(flat[59:]) == {"sideways"}
    # a ramp, then a close far below the still-rising average: sideways, not down
    ramp = [100.0 + i for i in range(60)] + [20.0]
    assert rg.label_series(bars_from(ramp)).trend[60] == "sideways"
    # the average reads bars 10..59 for bar 59 and bars 0..49 for the bar ten earlier
    labels = rg.label_series(bars_from([100.0 + i for i in range(100)]))
    sma59 = sum(100.0 + i for i in range(10, 60)) / 50
    sma49 = sum(100.0 + i for i in range(0, 50)) / 50
    assert labels.sma50[59] == pytest.approx(sma59, abs=1e-9)
    assert labels.slope_pct[59] == pytest.approx((sma59 / sma49 - 1) * 100, abs=1e-9)


# --- percentile bands -----------------------------------------------------------------------


def last_rank(values: list[float], window: int = 250) -> tuple[int, int]:
    score2, count = rg.trailing_rank(np.array(values, dtype=np.float64), window)
    return int(score2[-1]), int(count[-1])


def test_regime_volatility_percentile_boundaries() -> None:
    band = rg.volatility_band
    # ten values, the last one ties with one other and sits above seven: (7 + 0.5 * 2) / 10 = 0.8
    assert last_rank([1, 2, 3, 4, 5, 6, 7, 20, 8, 8]) == (16, 10)
    assert band(16, 10) == "high"  # exactly 0.8 is high
    assert last_rank([1, 2, 3, 4, 5, 6, 20, 30, 7, 7]) == (14, 10)  # 0.7
    assert band(14, 10) == "normal"
    assert band(15, 10) == "normal"  # 0.75
    # ten values, the last ties with one other above one: (1 + 0.5 * 2) / 10 = 0.2
    assert last_rank([5, 6, 7, 8, 9, 10, 11, 1, 3, 3]) == (4, 10)
    assert band(4, 10) == "low"  # exactly 0.2 is low
    assert band(5, 10) == "normal"  # 0.25
    assert band(3, 10) == "low"
    # the very top and bottom of a window
    assert band(*last_rank([1, 2, 3, 4, 5, 6, 7, 8, 9, 10])) == "high"
    assert band(*last_rank([10, 9, 8, 7, 6, 5, 4, 3, 2, 1])) == "low"
    # a window of identical values is the middle of itself, never high: constant ATR is normal
    assert last_rank([3.0] * 10) == (10, 10)
    assert band(10, 10) == "normal"
    assert band(1, 1) == "normal"  # a single value
    assert band(0, 0) is None  # no value at all
    # only the trailing 250 values count
    long = [100.0] * 100 + [1.0] * 250
    assert last_rank(long) == (250, 250)  # the 100 old values have left the window
    assert last_rank(long, 350) == (250, 350)  # the window size is a parameter

    # through the whole pipeline: constant ATR labels normal; a burst of wide bars is high
    calm = bars_from([100.0] * 100, wick=0.01)
    assert set(rg.label_series(calm).volatility[59:]) == {"normal"}
    c = np.array([100.0] * 120)
    wide = np.where(np.arange(120) >= 100, 0.15, 0.01)
    burst = StatBars(
        ts=np.arange(120, dtype=np.int64) * DAY, high=c * (1 + wide), low=c * (1 - wide), close=c,
        volume=np.full(120, 1000.0), volume_missing=np.zeros(120, dtype=np.bool_),
    )  # fmt: skip
    lab = rg.label_series(burst).volatility
    assert lab[99] == "normal" and lab[119] == "high"


def test_regime_momentum_percentile_boundaries() -> None:
    band = rg.momentum_band
    # (8 + 0.5 * 2) / 10 = 0.9 is strong_up; 0.85 is not
    assert last_rank([1, 2, 3, 4, 5, 6, 7, 8, 9, 9]) == (18, 10)
    assert band(18, 10) == "strong_up"
    assert band(17, 10) == "none"
    # (0 + 0.5 * 2) / 10 = 0.1 is strong_down; 0.15 is not
    assert last_rank([2, 3, 4, 5, 6, 7, 8, 9, 1, 1]) == (2, 10)
    assert band(2, 10) == "strong_down"
    assert band(3, 10) == "none"
    assert band(10, 10) == "none"  # constant ROC
    assert band(0, 0) is None
    # whole pipeline: a jump is the strongest 12-bar change so far, a later drop the weakest
    close = [100.0 + 2.0 * math.sin(i * 0.9) for i in range(150)]
    close[80:] = [v + 30.0 for v in close[80:]]
    close[120:] = [v - 45.0 for v in close[120:]]
    lab = rg.label_series(bars_from(close, wick=0.001)).momentum
    assert lab[:59] == [None] * 59
    assert lab[80] == "strong_up"
    assert lab[120] == "strong_down"


# --- drawdown -------------------------------------------------------------------------------


def test_regime_drawdown_correction_and_recovery_hand_case() -> None:
    close = [100.0] * 70 + [95.0] + [89.0] * 5 + [95.0] * 70 + [101.0]
    lab = rg.label_series(bars_from(close)).drawdown
    assert lab[:59] == [None] * 59
    assert set(lab[59:70]) == {"none"}  # at the high
    assert lab[70] == "none"  # 5 % below
    assert set(lab[71:76]) == {"correction"}  # 11 % below
    # the last correction bar is 75: recovery for the 60 bars after it, then none again
    assert set(lab[76:136]) == {"recovery"}
    assert lab[135] == "recovery" and lab[136] == "none"
    assert set(lab[136:146]) == {"none"}
    assert lab[146] == "none"  # a new 250-bar high
    # exactly 10 % below the high is a correction
    edge = rg.label_series(bars_from([100.0] * 70 + [90.0])).drawdown
    assert edge[70] == "correction"
    edge2 = rg.label_series(bars_from([100.0] * 70 + [90.01])).drawdown
    assert edge2[70] == "none"
    # climbing straight back to a new high ends the recovery at once
    jump = rg.label_series(bars_from([100.0] * 70 + [89.0] * 3 + [105.0, 104.0])).drawdown
    assert jump[72] == "correction" and jump[73] == "none"
    # 104 is below the new high and a correction ended within 60 bars: recovery by the rule
    assert jump[74] == "recovery"
    numbers = rg.label_series(bars_from(close))
    assert numbers.drawdown_pct[72] == pytest.approx(11.0, abs=1e-9)
    assert numbers.high250[72] == 100.0
    # the running high is the trailing 250 closes: an old peak ages out
    aged = [200.0] + [100.0] * 260
    lab_aged = rg.label_series(bars_from(aged))
    assert lab_aged.high250[100] == 200.0
    assert lab_aged.high250[250] == 100.0  # bar 0 is no longer in the window
    assert lab_aged.drawdown[100] == "correction" and lab_aged.drawdown[250] != "correction"


# --- causality ------------------------------------------------------------------------------


def test_regimes_are_causal_under_truncation() -> None:
    close = wavy(420)
    full = rg.label_series(bars_from(close))
    for m in list(range(1, 420, 13)) + [59, 60, 61, 249, 250, 251, 419]:
        part = rg.label_series(bars_from(close[:m]))
        for dim in ("trend", "volatility", "momentum", "drawdown"):
            assert getattr(part, dim) == getattr(full, dim)[:m], (dim, m)
        for num in ("sma50", "slope_pct", "atr_pct", "vol_pct", "roc", "mom_pct", "drawdown_pct"):
            a = np.array(getattr(part, num), dtype=np.float64)
            b = np.array(getattr(full, num)[:m], dtype=np.float64)
            assert np.array_equal(a, b, equal_nan=True), (num, m)
    # the full series really does use every label (so the test above is not vacuous)
    assert {"up", "down"} <= set(full.trend)
    assert "correction" in full.drawdown and "recovery" in full.drawdown
    assert len(set(full.volatility) - {None}) >= 2 and len(set(full.momentum) - {None}) >= 2


# --- segments and summary -------------------------------------------------------------------


def test_regime_summary_shares_and_segments_cover_labelled_bars() -> None:
    close = wavy(420)
    bars = bars_from(close)
    labels = rg.label_series(bars)
    core = rg.compute_regimes(bars, "1D")
    rets = [math.log(close[i] / close[i - 1]) for i in range(1, len(close))]
    for dim in ("trend", "volatility", "momentum", "drawdown"):
        lab = getattr(labels, dim)
        labelled = [i for i, v in enumerate(lab) if v is not None]
        assert labelled == list(range(59, 420))
        # independent run-length loop
        runs: list[tuple[int, int, str]] = []
        for i in labelled:
            if runs and runs[-1][1] == i - 1 and runs[-1][2] == lab[i]:
                runs[-1] = (runs[-1][0], i, lab[i])
            else:
                runs.append((i, i, lab[i]))
        segs = core.segments[dim]
        assert len(runs) <= rg.MAX_SEGMENTS  # nothing is trimmed in this series
        assert [(s.start_ts, s.end_ts, s.bars, s.label) for s in segs] == [
            (a * DAY, b * DAY, b - a + 1, label) for a, b, label in runs
        ]
        assert sum(s.bars for s in segs) == len(labelled)
        rows = [r for r in core.summary if r.dimension == dim]
        assert sum(r.share for r in rows) == pytest.approx(1.0, abs=1e-12)
        for r in rows:
            mine = [x for x in runs if x[2] == r.label]
            nbars = sum(b - a + 1 for a, b, _ in mine)
            assert r.share == pytest.approx(nbars / len(labelled), abs=1e-12)
            assert r.segments == len(mine)
            if not mine:
                assert r.mean_duration_bars is None and r.mean_return is None
                continue
            assert r.mean_duration_bars == pytest.approx(nbars / len(mine), abs=1e-12)
            vals = [rets[i - 1] for i in labelled if lab[i] == r.label]  # the labelled bar's own
            assert r.n == len(vals) == nbars
            assert r.mean_return == pytest.approx(sum(vals) / len(vals), abs=1e-12)
            if len(vals) > 1:
                m = sum(vals) / len(vals)
                sd = math.sqrt(sum((v - m) ** 2 for v in vals) / (len(vals) - 1))
                assert r.stdev_return == pytest.approx(sd, abs=1e-12)
            else:
                assert r.stdev_return is None
    assert core.min_history == 60 and core.bars == 420
    assert core.current.trend.label == labels.trend[-1]
    assert core.current.drawdown.label == labels.drawdown[-1]


def test_segments_are_capped_to_the_200_most_recent_but_summary_counts_all() -> None:
    n = 600
    ts = np.arange(n, dtype=np.int64) * DAY
    lab = ["up" if i % 2 == 0 else "down" for i in range(n)]
    rets = np.array([0.01 if i % 2 == 0 else -0.01 for i in range(n)])
    segs, rows = rg.dimension_result("trend", ts, lab, rets, ["up", "down", "sideways"])
    assert len(segs) == 200
    assert segs[-1].start_ts == (n - 1) * DAY and segs[0].start_ts == (n - 200) * DAY
    by = {r.label: r for r in rows}
    assert by["up"].segments == 300 and by["down"].segments == 300
    assert by["up"].share == pytest.approx(0.5) and by["sideways"].share == 0.0
    assert by["sideways"].n == 0 and by["sideways"].mean_return is None
    assert by["up"].mean_return == pytest.approx(0.01)
    assert by["down"].mean_return == pytest.approx(-0.01)
    assert by["up"].mean_duration_bars == 1.0
    # an unlabelled gap ends a run even when the label repeats across it
    gap = ["up", "up", None, "up"]
    segs2, _ = rg.dimension_result(
        "trend", np.arange(4, dtype=np.int64) * DAY, gap, np.zeros(4), ["up", "down", "sideways"]
    )
    assert [(s.start_ts // DAY, s.end_ts // DAY, s.bars) for s in segs2] == [(0, 1, 2), (3, 3, 1)]


def test_regimes_short_series_all_null_with_note() -> None:
    bars = bars_from([100.0 + math.sin(i) for i in range(40)])
    core = rg.compute_regimes(bars, "1D")
    cur = core.current
    assert cur.trend.label is None and cur.volatility.label is None
    assert cur.momentum.label is None and cur.drawdown.label is None
    assert core.segments == {"trend": [], "volatility": [], "momentum": [], "drawdown": []}
    assert core.summary == []
    assert core.min_history == 60 and core.bars == 40
    assert any("60" in n and "40" in n for n in core.notes)
    empty = rg.compute_regimes(bars_from([]), "1D")
    assert empty.current.trend.label is None and empty.summary == []


def test_current_numbers_behind_each_label() -> None:
    close = [100.0 + i for i in range(100)]
    core = rg.compute_regimes(bars_from(close), "1D")
    cur = core.current
    sma = sum(close[50:100]) / 50
    sma_lag = sum(close[40:90]) / 50
    assert cur.trend.label == "up"
    assert cur.trend.close == 199.0
    assert cur.trend.sma50 == pytest.approx(sma, abs=1e-9)
    assert cur.trend.close_vs_sma50_pct == pytest.approx((199.0 / sma - 1) * 100, abs=1e-9)
    assert cur.trend.sma50_slope_pct_10 == pytest.approx((sma / sma_lag - 1) * 100, abs=1e-9)
    assert cur.momentum.roc_pct == pytest.approx((199.0 / 187.0 - 1) * 100, abs=1e-9)
    assert cur.drawdown.high == 199.0 and cur.drawdown.drawdown_pct == 0.0
    assert cur.volatility.atr_pct is not None and cur.volatility.percentile is not None
    assert 0.0 <= cur.volatility.percentile <= 100.0
    assert cur.drawdown.label == "none"
