import numpy as np
import pytest

from quantora_engine.analysis.stats import StatBars, compute_stats, log_returns, return_stats

MIN = 60_000


def bars(
    close: list[float],
    *,
    high: list[float] | None = None,
    low: list[float] | None = None,
    volume: list[float] | None = None,
    missing: list[bool] | None = None,
    step: int = MIN,
    t0: int = 1_700_000_000_000,
) -> StatBars:
    n = len(close)
    c = np.array(close, dtype=np.float64)
    return StatBars(
        ts=t0 + np.arange(n, dtype=np.int64) * step,
        high=np.array(high, dtype=np.float64) if high else c + 0.5,
        low=np.array(low, dtype=np.float64) if low else c - 0.5,
        close=c,
        volume=np.array(volume, dtype=np.float64) if volume else np.full(n, 100.0),
        volume_missing=np.array(missing, dtype=np.bool_) if missing else np.zeros(n, np.bool_),
    )


def test_stats_moments_match_independent_computation() -> None:
    rng = np.random.default_rng(7)
    close = list(100 * np.exp(np.cumsum(rng.normal(0, 0.01, 300))))
    got = compute_stats(bars(close), asset_class="equity", tf="1m", n=20).returns
    r = [float(np.log(close[i] / close[i - 1])) for i in range(1, len(close))]
    k = len(r)
    mean = sum(r) / k
    var1 = sum((v - mean) ** 2 for v in r) / (k - 1)
    m2 = sum((v - mean) ** 2 for v in r) / k
    m3 = sum((v - mean) ** 3 for v in r) / k
    m4 = sum((v - mean) ** 4 for v in r) / k
    s = sorted(r)

    def q(p: float) -> float:
        pos = p * (k - 1)
        lo = int(pos)
        hi = min(lo + 1, k - 1)
        return s[lo] + (s[hi] - s[lo]) * (pos - lo)

    assert got.count == k
    assert got.mean == pytest.approx(mean, rel=1e-12)
    assert got.stdev == pytest.approx(var1**0.5, rel=1e-12)
    assert got.skew == pytest.approx(m3 / m2**1.5, rel=1e-9)
    assert got.excess_kurtosis == pytest.approx(m4 / m2**2 - 3, rel=1e-9)
    for p in (0.01, 0.05, 0.25, 0.5, 0.75, 0.95, 0.99):
        assert got.quantiles[str(p)] == pytest.approx(q(p), rel=1e-12)
    tail = [v for v in r if v <= q(0.05)]
    assert got.var95 == pytest.approx(-q(0.05), rel=1e-12)
    assert got.es95 == pytest.approx(-sum(tail) / len(tail), rel=1e-12)
    assert got.es95 is not None and got.var95 is not None and got.es95 >= got.var95


def test_stats_histogram_edges_and_counts_sum() -> None:
    rng = np.random.default_rng(3)
    r = rng.normal(0, 0.01, 500)
    h = return_stats(r).histogram
    assert h is not None
    assert len(h.edges) == 21 and len(h.counts) == 20
    assert sum(h.counts) == 500  # values outside the 0.5/99.5 percentiles sit in the end bins
    assert h.edges[0] == pytest.approx(float(np.quantile(r, 0.005)))
    assert h.edges[-1] == pytest.approx(float(np.quantile(r, 0.995)))
    assert np.allclose(np.diff(h.edges), np.diff(h.edges)[0])
    assert h.counts[0] >= 3 and h.counts[-1] >= 3


def test_stats_constant_series_has_null_skew_and_kurtosis() -> None:
    got = compute_stats(bars([50.0] * 30), asset_class="equity", tf="1m", n=5).returns
    assert got.count == 29
    assert got.mean == 0.0 and got.stdev == 0.0
    assert got.skew is None and got.excess_kurtosis is None
    assert got.histogram is None  # no spread to bin


def test_stats_too_few_returns_all_null() -> None:
    got = compute_stats(bars([10.0, 11.0, 12.0]), asset_class="equity", tf="1m", n=5).returns
    assert got.count == 2
    assert got.mean is None and got.stdev is None and got.skew is None
    assert got.var95 is None and got.es95 is None and got.histogram is None
    assert set(got.quantiles.values()) == {None}
    empty = compute_stats(bars([]), asset_class="equity", tf="1m", n=5)
    assert empty.returns.count == 0 and empty.breakouts.count_up == 0


def test_log_returns_drop_undefined_values() -> None:
    r = log_returns(np.array([10.0, 0.0, 5.0, 10.0]))
    assert len(r) == 1 and r[0] == pytest.approx(np.log(2))


def test_stats_breakout_reversal_classification() -> None:
    # n=3. Bar 3 closes 12 above the prior high of 11: an up breakout whose next 3 closes stay
    # above 11 (held). Bar 7 closes 20: an up breakout whose next closes (12) are back inside
    # the prior range (reversed). Bar 11 breaks down but has no 3 bars after it: neither.
    close = [10.0, 10, 10, 12, 12.5, 12.5, 12.5, 20, 12, 12, 12, 1]
    b = compute_stats(
        bars(close, high=[c + 1 for c in close], low=[c - 1 for c in close]),
        asset_class="equity", tf="1m", n=3,
    ).breakouts  # fmt: skip
    assert (b.count_up, b.reversed_up) == (2, 1)
    assert (b.count_down, b.reversed_down) == (1, 0)
    # fewer than 20 earlier volumes exist, so no relative volume to take a median of
    assert b.median_rel_volume_held is None and b.median_rel_volume_reversed is None


def test_stats_breakout_relative_volume_medians() -> None:
    close = [10.0] * 30 + [12.0] * 8 + [20.0] + [12.0] * 5
    vol = [10.0] * 30 + [30.0] + [10.0] * 7 + [50.0] + [10.0] * 5
    got = compute_stats(
        bars(close, high=[c + 1 for c in close], low=[c - 1 for c in close], volume=vol),
        asset_class="equity", tf="1m", n=3,
    ).breakouts  # fmt: skip
    # bar 30 (close 12 above 11) held, on 30 / 10; bar 38 (close 20) reversed, on 50 / 11
    assert (got.count_up, got.reversed_up, got.count_down) == (2, 1, 0)
    assert got.median_rel_volume_held == pytest.approx(3.0)
    assert got.median_rel_volume_reversed == pytest.approx(50 / 11)


def test_stats_volume_by_time_null_on_daily() -> None:
    got = compute_stats(bars([1.0 + i for i in range(10)]), asset_class="equity", tf="1d", n=3)
    assert got.volume_by_time is None
    intraday = compute_stats(bars([1.0 + i for i in range(10)]), asset_class="equity", tf="1h", n=3)
    assert intraday.volume_by_time is not None


def test_stats_volume_by_time_means_relative_to_slot_mean() -> None:
    # Crypto (UTC slots), 1-day steps so every bar shares one slot, then a second slot.
    day = 86_400_000
    t0 = 1_700_000_000_000 - (1_700_000_000_000 % day)
    b = bars([1.0, 2.0, 3.0, 4.0], volume=[10.0, 30.0, 5.0, 5.0], step=day // 2, t0=t0)
    out = compute_stats(b, asset_class="crypto", tf="1h", n=3).volume_by_time
    assert out is not None
    by = {s.slot: s for s in out}
    assert set(by) == {0, 720}
    assert by[0].bars == 2 and by[0].mean_rel_volume == pytest.approx(1.0)
    # slot 0 holds volumes 10 and 5 here: bars 0 and 2 (mean 7.5) -> (10/7.5 + 5/7.5)/2 = 1
    assert by[720].bars == 2


def test_stats_missing_volume_excluded() -> None:
    day = 86_400_000
    t0 = 1_700_000_000_000 - (1_700_000_000_000 % day)
    b = bars([1.0, 2.0, 3.0], volume=[10.0, 0.0, 30.0], missing=[False, True, False],
             step=day, t0=t0)  # fmt: skip
    out = compute_stats(b, asset_class="crypto", tf="1h", n=3).volume_by_time
    assert out is not None and len(out) == 1
    assert out[0].bars == 2  # the missing-volume bar is not counted
    assert out[0].mean_rel_volume == pytest.approx((10 / 20 + 30 / 20) / 2)


def test_stats_zero_volume_slot_is_skipped() -> None:
    out = compute_stats(bars([1.0, 2.0], volume=[0.0, 0.0]), asset_class="crypto", tf="1h", n=3)
    assert out.volume_by_time == []
