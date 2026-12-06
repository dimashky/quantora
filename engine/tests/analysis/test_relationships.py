"""Alignment and statistics of the relationships endpoint. Every expected value here is built by
hand or by a plain loop; nothing is taken from the code under test."""

import math
from datetime import UTC, date, datetime

import numpy as np
import pytest

from quantora_engine.analysis import relationships as rel
from quantora_engine.analysis.relationships import Frame

HOUR = 3_600_000
DAY = 86_400_000


def epoch_day(y: int, m: int, d: int) -> int:
    return date(y, m, d).toordinal() - date(1970, 1, 1).toordinal()


def utc_ms(y: int, m: int, d: int, hh: int = 0, mm: int = 0) -> int:
    return int(datetime(y, m, d, hh, mm, tzinfo=UTC).timestamp() * 1000)


def frame(iid: int, ts: list[int], close: list[float], symbol: str = "") -> Frame:
    return Frame(
        instrument_id=iid,
        symbol=symbol or f"S{iid}",
        ts=np.array(ts, dtype=np.int64),
        close=np.array(close, dtype=np.float64),
    )


def loop_pearson(x: list[float], y: list[float]) -> float:
    n = len(x)
    mx = sum(x) / n
    my = sum(y) / n
    sxy = sxx = syy = 0.0
    for a, b in zip(x, y, strict=True):
        sxy += (a - mx) * (b - my)
        sxx += (a - mx) ** 2
        syy += (b - my) ** 2
    return sxy / math.sqrt(sxx * syy)


def closes_from_returns(r: list[float], start: float = 100.0) -> list[float]:
    out = [start]
    for v in r:
        out.append(out[-1] * math.exp(v))
    return out


# --- alignment ------------------------------------------------------------------------------


def test_align_daily_equity_and_crypto_use_session_date() -> None:
    # Equity daily bars are keyed to 00:00 New York: 05:00 UTC before the March 10 2024 clock
    # change, 04:00 UTC after it. Crypto daily bars are keyed to 00:00 UTC.
    equity = frame(
        1,
        [utc_ms(2024, 3, 8, 5), utc_ms(2024, 3, 11, 4), utc_ms(2024, 3, 12, 4)],
        [100.0, 102.0, 101.0],
    )
    crypto = frame(
        2,
        [utc_ms(2024, 3, d) for d in (8, 9, 10, 11, 12)],
        [10.0, 11.0, 12.0, 13.0, 14.0],
    )
    out = rel.align([equity, crypto], "1D", ["equity", "crypto"])
    assert list(out.keys) == [epoch_day(2024, 3, d) for d in (8, 11, 12)]
    assert list(out.ts) == [utc_ms(2024, 3, 8, 5), utc_ms(2024, 3, 11, 4), utc_ms(2024, 3, 12, 4)]
    assert [len(c) for c in out.closes] == [3, 3]
    assert list(out.closes[1]) == [10.0, 13.0, 14.0]
    assert out.bars == [3, 5] and out.dropped == [0, 2]


def test_align_weekend_return_is_friday_to_monday_for_both() -> None:
    equity = frame(
        1,
        [utc_ms(2024, 3, 8, 5), utc_ms(2024, 3, 11, 4)],
        [100.0, 103.0],
    )
    crypto = frame(
        2,
        [utc_ms(2024, 3, d) for d in (8, 9, 10, 11)],
        [50.0, 70.0, 20.0, 55.0],  # the weekend moves must not enter the Monday return
    )
    out = rel.align([equity, crypto], "1D", ["equity", "crypto"])
    assert out.returns.shape == (2, 1)
    assert out.returns[0, 0] == pytest.approx(math.log(103.0 / 100.0), abs=1e-15)
    assert out.returns[1, 0] == pytest.approx(math.log(55.0 / 50.0), abs=1e-15)
    assert list(out.return_ts) == [utc_ms(2024, 3, 11, 4)]


def test_align_intraday_exact_ts_overlap_only() -> None:
    # An equity 30m session (09:30-11:00 ET, EDT) against a crypto series that trades all day.
    start = utc_ms(2024, 6, 3, 13, 30)
    eq_ts = [start + i * 30 * 60_000 for i in range(4)]
    cr_ts = [utc_ms(2024, 6, 3, 12, 0) + i * 30 * 60_000 for i in range(12)]
    equity = frame(1, eq_ts, [100.0, 101.0, 100.5, 102.0])
    crypto = frame(2, cr_ts, [float(10 + i) for i in range(12)])
    out = rel.align([equity, crypto], "30m", ["equity", "crypto"])
    assert list(out.keys) == eq_ts  # intraday keys are the exact open timestamps
    # crypto bars at 13:30, 14:00, 14:30, 15:00 are indexes 3..6 of its series
    assert list(out.closes[1]) == [13.0, 14.0, 15.0, 16.0]
    assert out.bars == [4, 12] and out.dropped == [0, 8]
    # an equity bar that has no crypto twin is dropped, and a return spans the gap
    odd = frame(1, [eq_ts[0], eq_ts[1] + 1, eq_ts[2], eq_ts[3]], [100.0, 101.0, 100.5, 102.0])
    out2 = rel.align([odd, crypto], "30m", ["equity", "crypto"])
    assert list(out2.keys) == [eq_ts[0], eq_ts[2], eq_ts[3]]
    assert out2.returns[0, 0] == pytest.approx(math.log(100.5 / 100.0), abs=1e-15)


def test_align_weekly_keys_the_week_not_the_bar_date() -> None:
    # Monday 2024-05-27 was a US holiday: an equity week may be stamped Tuesday 05-28 (00:00 New
    # York, EDT), while crypto's weekly bar opens Monday 00:00 UTC. They are the same week.
    equity = frame(
        1,
        [utc_ms(2024, 5, 21, 4), utc_ms(2024, 5, 28, 4), utc_ms(2024, 6, 4, 4)],
        [100.0, 104.0, 102.0],
    )
    crypto = frame(
        2,
        [utc_ms(2024, 5, d) for d in (20, 27)] + [utc_ms(2024, 6, 3), utc_ms(2024, 6, 10)],
        [10.0, 12.0, 11.0, 13.0],
    )
    out = rel.align([equity, crypto], "1W", ["equity", "crypto"])
    assert list(out.keys) == [epoch_day(2024, 5, 20), epoch_day(2024, 5, 27), epoch_day(2024, 6, 3)]
    assert out.bars == [3, 4] and out.dropped == [0, 1]
    assert list(out.closes[1]) == [10.0, 12.0, 11.0]
    assert out.returns[0, 0] == pytest.approx(math.log(104.0 / 100.0), abs=1e-15)
    assert out.returns[1, 0] == pytest.approx(math.log(12.0 / 10.0), abs=1e-15)


def test_align_monthly_keys_year_and_month() -> None:
    # 2024-06-01 was a Saturday: the equity month may be stamped Monday 06-03 (00:00 New York)
    # while crypto's monthly bar opens on the 1st at 00:00 UTC.
    equity = frame(
        1,
        [
            utc_ms(2024, 4, 1, 4),
            utc_ms(2024, 5, 1, 4),
            utc_ms(2024, 6, 3, 4),
            utc_ms(2025, 1, 2, 5),
        ],
        [100.0, 101.0, 103.0, 99.0],
    )
    crypto = frame(
        2,
        [utc_ms(2024, 4, 1), utc_ms(2024, 5, 1), utc_ms(2024, 6, 1), utc_ms(2025, 1, 1)],
        [10.0, 11.0, 12.0, 13.0],
    )
    out = rel.align([equity, crypto], "1M", ["equity", "crypto"])
    months = [(2024 - 1970) * 12 + m - 1 for m in (4, 5, 6)] + [(2025 - 1970) * 12]
    assert list(out.keys) == months
    assert out.bars == [4, 4] and out.dropped == [0, 0]
    assert out.returns[1, 1] == pytest.approx(math.log(12.0 / 11.0), abs=1e-15)
    # two bars in one month collapse to the last; a month never repeats
    dup = frame(2, [utc_ms(2024, 4, 1), utc_ms(2024, 4, 15)], [1.0, 2.0])
    out2 = rel.align([equity, dup], "1M", ["equity", "crypto"])
    assert list(out2.keys) == [(2024 - 1970) * 12 + 3] and list(out2.closes[1]) == [2.0]


def test_align_one_instrument_shorter_and_gaps_dropped_counts() -> None:
    days = list(range(100))
    a = frame(1, [d * HOUR for d in days], [100.0 + d for d in days])
    b_days = [d for d in range(40, 100) if d not in (70, 71)]
    b = frame(2, [d * HOUR for d in b_days], [200.0 + d for d in b_days])
    c_days = [d for d in range(100) if d != 80]
    c = frame(3, [d * HOUR for d in c_days], [300.0 + d for d in c_days])
    out = rel.align([a, b, c], "1h", ["crypto"] * 3)
    common = [d for d in range(40, 100) if d not in (70, 71, 80)]
    assert list(out.keys) == [d * HOUR for d in common]
    assert out.bars == [100, 58, 99]
    assert out.dropped == [100 - len(common), 58 - len(common), 99 - len(common)]
    assert out.returns.shape == (3, len(common) - 1)
    # the return across the 70/71 gap is 69 -> 72 for every instrument
    k = common.index(72) - 1
    assert out.returns[0, k] == pytest.approx(math.log(172.0 / 169.0), abs=1e-15)
    assert out.returns[2, k] == pytest.approx(math.log(372.0 / 369.0), abs=1e-15)


def test_align_never_produces_duplicate_keys() -> None:
    # two daily crypto bars on one date (a bad dataset) collapse to one key, the later one wins
    a = frame(1, [utc_ms(2024, 3, 8), utc_ms(2024, 3, 8, 12), utc_ms(2024, 3, 9)], [1.0, 2.0, 3.0])
    b = frame(2, [utc_ms(2024, 3, 8), utc_ms(2024, 3, 9)], [5.0, 6.0])
    out = rel.align([a, b], "1D", ["crypto", "crypto"])
    assert len(out.keys) == len(set(out.keys.tolist())) == 2
    assert list(out.closes[0]) == [2.0, 3.0]
    assert out.dropped == [1, 0]


def test_align_drops_returns_that_are_not_finite() -> None:
    a = frame(1, [i * HOUR for i in range(5)], [1.0, 2.0, 0.0, 4.0, 5.0])
    b = frame(2, [i * HOUR for i in range(5)], [1.0, 2.0, 3.0, 4.0, 5.0])
    out = rel.align([a, b], "1h", ["crypto", "crypto"])
    # returns 1->2 ok, 2->0 and 0->4 not finite, 4->5 ok
    assert out.returns.shape == (2, 2)
    assert out.dropped_returns == 2
    assert np.isfinite(out.returns).all()


# --- statistics -----------------------------------------------------------------------------


def test_pearson_matches_independent_loop() -> None:
    x = [math.sin(i * 0.7) + 0.01 * i for i in range(57)]
    y = [math.cos(i * 0.31) - 0.5 * math.sin(i * 0.7) for i in range(57)]
    got = rel.pearson(np.array(x), np.array(y))
    assert got is not None and got == pytest.approx(loop_pearson(x, y), abs=1e-12)
    assert rel.pearson(np.array(x), np.array(x)) == pytest.approx(1.0, abs=1e-12)
    assert rel.pearson(np.array(x), -np.array(x)) == pytest.approx(-1.0, abs=1e-12)
    assert rel.pearson(np.array([1.0]), np.array([2.0])) is None


def test_spearman_ties_average_ranks() -> None:
    assert list(rel.average_ranks(np.array([10.0, 20.0, 20.0, 30.0, 40.0]))) == [
        1.0, 2.5, 2.5, 4.0, 5.0,
    ]  # fmt: skip
    assert list(rel.average_ranks(np.array([5.0, 5.0, 5.0, 1.0]))) == [3.0, 3.0, 3.0, 1.0]
    x = [10.0, 20.0, 20.0, 30.0, 40.0]
    y = [1.0, 2.0, 3.0, 4.0, 5.0]
    # Pearson of the hand-ranked series
    expected = loop_pearson([1.0, 2.5, 2.5, 4.0, 5.0], [1.0, 2.0, 3.0, 4.0, 5.0])
    got = rel.spearman(np.array(x), np.array(y))
    assert got is not None and got == pytest.approx(expected, abs=1e-12)
    # a monotone but nonlinear relation is exactly 1 for Spearman, below 1 for Pearson
    xs = [1.0, 2.0, 3.0, 4.0, 5.0, 6.0]
    ys = [v**5 for v in xs]
    assert rel.spearman(np.array(xs), np.array(ys)) == pytest.approx(1.0, abs=1e-12)
    pe = rel.pearson(np.array(xs), np.array(ys))
    assert pe is not None and pe < 0.99
    assert rel.spearman(np.array([1.0, 1.0, 1.0]), np.array([1.0, 2.0, 3.0])) is None


def test_beta_alpha_r2_hand_case() -> None:
    # classic textbook case: slope 0.6, intercept 2.2, r = 0.6 ** 0.5 -> r2 = 0.6,
    # residuals -0.8, 0.6, 1.0, -0.6, -0.2 -> sum of squares 2.4 -> stdev sqrt(2.4 / 3)
    x = np.array([1.0, 2.0, 3.0, 4.0, 5.0])
    y = np.array([2.0, 4.0, 5.0, 4.0, 5.0])
    reg = rel.regression(y, x)
    assert reg.beta == pytest.approx(0.6, abs=1e-12)
    assert reg.alpha == pytest.approx(2.2, abs=1e-12)
    assert reg.r2 == pytest.approx(0.6, abs=1e-12)
    assert reg.corr == pytest.approx(math.sqrt(0.6), abs=1e-12)
    assert reg.residual_stdev == pytest.approx(math.sqrt(0.8), abs=1e-12)
    # a constant benchmark has no slope; a constant base has slope 0 but no correlation
    flat_x = rel.regression(y, np.full(5, 3.0))
    assert flat_x.beta is None and flat_x.alpha is None and flat_x.r2 is None
    flat_y = rel.regression(np.full(5, 3.0), x)
    assert flat_y.beta == 0.0 and flat_y.corr is None and flat_y.r2 is None
    assert flat_y.alpha == 3.0 and flat_y.residual_stdev == 0.0
    # two points leave no residual degrees of freedom
    two = rel.regression(np.array([1.0, 2.0]), np.array([1.0, 3.0]))
    assert two.beta == pytest.approx(0.5) and two.residual_stdev is None


def test_fisher_interval_hand_case_and_edges() -> None:
    r, n = 0.5, 103
    z = 0.5 * math.log((1 + r) / (1 - r))
    half = 1.959964 / math.sqrt(n - 3)
    lo, hi = rel.fisher_interval(r, n)
    assert lo == pytest.approx(math.tanh(z - half), abs=1e-6)
    assert hi == pytest.approx(math.tanh(z + half), abs=1e-6)
    assert lo is not None and hi is not None and lo < r < hi
    assert rel.fisher_interval(1.0, 50) == (None, None)
    assert rel.fisher_interval(-1.0, 50) == (None, None)
    assert rel.fisher_interval(0.3, 3) == (None, None)
    assert rel.fisher_interval(0.3, 2) == (None, None)
    assert rel.fisher_interval(None, 50) == (None, None)
    four = rel.fisher_interval(0.3, 4)  # n - 3 = 1 is the smallest usable sample
    assert four[0] is not None and four[1] is not None
    # symmetric about zero
    a, b = rel.fisher_interval(0.0, 103)
    assert a is not None and b is not None and a == pytest.approx(-b, abs=1e-12)


def two_series(n: int, flat_second: bool = False) -> tuple[Frame, Frame]:
    r1 = [0.01 * math.sin(i * 0.9) + 0.002 * math.cos(i * 2.3) for i in range(n - 1)]
    r2 = [0.7 * a + 0.004 * math.sin(i * 1.7 + 1) for i, a in enumerate(r1)]
    c2 = [50.0] * n if flat_second else closes_from_returns(r2, 50.0)
    ts = [i * DAY for i in range(n)]
    return frame(1, ts, closes_from_returns(r1)), frame(2, ts, c2)


def test_correlation_constant_series_is_null() -> None:
    a, b = two_series(80, flat_second=True)
    core = rel.compute_correlation([a, b], ["crypto", "crypto"], tf="1h", window=20, benchmark=1)
    assert core.n == 79
    assert core.matrix[0][1] is None and core.matrix[1][0] is None
    assert core.matrix[1][1] is None  # a constant series has no self-correlation either
    assert core.matrix[0][0] == 1.0
    assert core.spearman[0][1] is None
    pair = core.pair
    assert pair.corr is None and pair.beta is None and pair.r2 is None
    assert pair.rolling and all(p.corr is None for p in pair.rolling)
    assert pair.recent.corr is None and pair.full.corr is None and pair.change is None


def test_fewer_than_30_aligned_returns_gives_nulls_and_note() -> None:
    a, b = two_series(30)  # 29 aligned returns
    core = rel.compute_correlation([a, b], ["crypto", "crypto"], tf="1h", window=10, benchmark=1)
    assert core.n == 29 and core.aligned_bars == 30
    assert all(v is None for row in core.matrix for v in row)
    assert all(v is None for row in core.spearman for v in row)
    assert core.pair.beta is None and core.pair.corr is None and core.pair.rolling == []
    assert core.pair.full.n == 29 and core.pair.full.corr is None
    assert any("30" in note and "29" in note for note in core.notes)
    # one more bar gives 30 returns: numbers appear
    a2, b2 = two_series(31)
    ok = rel.compute_correlation([a2, b2], ["crypto", "crypto"], tf="1h", window=10, benchmark=1)
    assert ok.n == 30 and ok.matrix[0][1] is not None and ok.pair.beta is not None


def test_matrix_values_are_symmetric_and_match_loops() -> None:
    a, b = two_series(120)
    c = frame(3, a.ts.tolist(), [100.0 + 5 * math.sin(i * 0.4) for i in range(120)])
    core = rel.compute_correlation([a, b, c], ["crypto"] * 3, tf="1h", window=30, benchmark=1)
    rets = [[math.log(f.close[i + 1] / f.close[i]) for i in range(119)] for f in (a, b, c)]
    for i in range(3):
        for j in range(3):
            want = 1.0 if i == j else loop_pearson(rets[i], rets[j])
            got = core.matrix[i][j]
            assert got is not None and got == pytest.approx(want, abs=1e-12)
            assert core.matrix[j][i] == core.matrix[i][j]
            assert core.spearman[i][j] == core.spearman[j][i]
    assert core.pair.base_id == 1 and core.pair.benchmark_id == 2
    assert [p.instrument_id for p in core.per_instrument] == [1, 2, 3]


def test_rolling_series_thinned_to_400_including_last() -> None:
    n = 2000
    a, b = two_series(n)
    core = rel.compute_correlation([a, b], ["crypto", "crypto"], tf="1h", window=60, benchmark=1)
    pts = core.pair.rolling
    assert len(pts) == 400
    ts = [p.ts for p in pts]
    assert ts == sorted(ts) and len(set(ts)) == 400
    assert ts[-1] == int(a.ts[-1])  # the last point is the last aligned bar
    r1 = [math.log(a.close[i + 1] / a.close[i]) for i in range(n - 1)]
    r2 = [math.log(b.close[i + 1] / b.close[i]) for i in range(n - 1)]
    last = pts[-1].corr
    assert last is not None and last == pytest.approx(loop_pearson(r1[-60:], r2[-60:]), abs=1e-9)
    # the first point is the first full window: returns 0..59, stamped with the bar that ends it
    assert ts[0] == int(a.ts[60])
    assert pts[0].corr == pytest.approx(loop_pearson(r1[:60], r2[:60]), abs=1e-9)
    # every kept point is a true rolling value
    for p in pts[::57]:
        end = int(p.ts // DAY)  # bar index of the return that closes the window
        want = loop_pearson(r1[end - 60 : end], r2[end - 60 : end])
        assert p.corr == pytest.approx(want, abs=1e-9)
    # a short series is not thinned
    c, d = two_series(100)
    small = rel.compute_correlation([c, d], ["crypto", "crypto"], tf="1h", window=20, benchmark=1)
    assert len(small.pair.rolling) == 99 - 20 + 1


def test_recent_prior_windows_are_disjoint_and_consecutive() -> None:
    assert rel.window_bounds(100, 30) == ((40, 70), (70, 100))
    assert rel.window_bounds(100, 50) == ((0, 50), (50, 100))
    assert rel.window_bounds(70, 30) == ((10, 40), (40, 70))
    # fewer returns than two windows: the prior slice is the short remainder
    assert rel.window_bounds(45, 30) == ((0, 15), (15, 45))
    assert rel.window_bounds(20, 30) == ((0, 0), (0, 20))
    # values: first 40 returns unrelated, then a prior block that moves against the benchmark and
    # a recent block that moves with it
    n_ret = 100
    x = [0.01 * math.sin(i * 1.3) for i in range(n_ret)]
    y = [0.01 * math.cos(i * 0.77) for i in range(n_ret)]
    for i in range(40, 70):
        y[i] = -x[i] + 0.002 * math.sin(i * 5.1)
    for i in range(70, 100):
        y[i] = x[i] + 0.002 * math.sin(i * 4.3)
    ts = [i * DAY for i in range(n_ret + 1)]
    bench = frame(2, ts, closes_from_returns(x))
    base = frame(1, ts, closes_from_returns(y))
    core = rel.compute_correlation(
        [base, bench], ["crypto", "crypto"], tf="1h", window=30, benchmark=1
    )
    p = core.pair
    assert p.recent.n == 30 and p.prior.n == 30 and p.full.n == 100
    assert p.recent.corr == pytest.approx(loop_pearson(y[70:], x[70:]), abs=1e-9)
    assert p.prior.corr == pytest.approx(loop_pearson(y[40:70], x[40:70]), abs=1e-9)
    assert p.full.corr == pytest.approx(loop_pearson(y, x), abs=1e-9)
    assert p.recent.corr is not None and p.prior.corr is not None
    assert p.recent.corr > 0.9 and p.prior.corr < -0.9
    assert p.change == pytest.approx(p.recent.corr - p.prior.corr, abs=1e-12)
    for w in (p.recent, p.prior, p.full):
        assert w.lo is not None and w.hi is not None and w.lo < (w.corr or 0) < w.hi


def test_incomplete_windows_are_null_with_their_size() -> None:
    a, b = two_series(60)  # 59 returns
    core = rel.compute_correlation([a, b], ["crypto", "crypto"], tf="1h", window=40, benchmark=1)
    p = core.pair
    assert p.recent.n == 40 and p.recent.corr is not None
    assert p.prior.n == 19 and p.prior.corr is None and p.prior.lo is None
    assert p.change is None
    assert any("prior" in note and "19" in note for note in core.notes)


def test_intraday_equity_against_crypto_with_no_overlap_explains_why() -> None:
    # equity 1h bars open at :30 New York time (13:30 UTC in summer), crypto's on the hour
    eq = frame(
        1, [utc_ms(2024, 6, 3, 13, 30) + i * HOUR for i in range(6)], [100.0 + i for i in range(6)]
    )
    cr = frame(
        2, [utc_ms(2024, 6, 3, 12) + i * HOUR for i in range(12)], [10.0 + i for i in range(12)]
    )
    core = rel.compute_correlation([eq, cr], ["equity", "crypto"], tf="1h", window=10, benchmark=1)
    assert core.aligned_bars == 0 and core.n == 0
    assert any("09:30" in n and "30m" in n for n in core.notes)
    # same instruments on a daily timeframe, or two crypto series, get no such note
    same = rel.compute_correlation([cr, cr], ["crypto", "crypto"], tf="1h", window=10, benchmark=1)
    assert not any("09:30" in n for n in same.notes)
