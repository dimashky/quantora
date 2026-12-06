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
    # 201 returns: -1.0 (outlier), 0.0 .. 0.99 in steps of 0.01 twice-ish, +9.0 (outlier).
    r = np.concatenate([[-1.0], np.arange(199) * 0.01, [9.0]])
    h = return_stats(r).histogram
    assert h is not None
    # Percentiles worked out by hand (linear interpolation over 201 sorted values):
    # q0.005 sits at index 1.0 -> 0.0 ; q0.995 sits at index 199.0 -> 1.98.
    assert h.edges[0] == pytest.approx(0.0) and h.edges[-1] == pytest.approx(1.98)
    assert h.edges[1] == pytest.approx(0.099)
    # bins are 0.099 wide: values 0.00..0.09 (10) plus the -1.0 outlier land in bin 0; the
    # last bin takes 1.88..1.98 (the top edge itself included) plus the 9.0 outlier.
    assert h.counts[0] == 10 + 1
    expected = [0] * 20
    for v in r:
        expected[min(19, max(0, int((v - 0.0) / 0.099)))] += 1
    assert h.counts == expected
    assert sum(h.counts) == 201
    assert h.counts[19] >= 2  # 9.0 and the value exactly on the top edge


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


def test_stats_volume_by_time_is_slot_mean_over_overall_mean() -> None:
    # Crypto (UTC slots): bars alternate between slot 0 and slot 720 over four days.
    day = 86_400_000
    t0 = 1_700_000_000_000 - (1_700_000_000_000 % day)
    b = bars([1.0] * 8, volume=[30.0, 10.0, 50.0, 10.0, 10.0, 10.0, 30.0, 10.0],
             step=day // 2, t0=t0)  # fmt: skip
    out = compute_stats(b, asset_class="crypto", tf="1h", n=3).volume_by_time
    assert out is not None
    by = {s.slot: s for s in out}
    assert set(by) == {0, 720}
    # overall mean 20; slot 0 holds 30, 50, 10, 30 (mean 30); slot 720 holds four 10s
    assert by[0].bars == 4 and by[0].mean_rel_volume == pytest.approx(1.5)
    assert by[720].bars == 4 and by[720].mean_rel_volume == pytest.approx(0.5)


def test_stats_missing_volume_excluded() -> None:
    day = 86_400_000
    t0 = 1_700_000_000_000 - (1_700_000_000_000 % day)
    # 3 bars on day boundaries (slot 0); the middle one has no volume and must not count.
    b = bars([1.0, 2.0, 3.0], volume=[10.0, 999.0, 30.0], missing=[False, True, False],
             step=day, t0=t0)  # fmt: skip
    out = compute_stats(b, asset_class="crypto", tf="1h", n=3).volume_by_time
    assert out is not None and len(out) == 1
    assert out[0].bars == 2 and out[0].mean_rel_volume == pytest.approx(1.0)
    # a second slot proves the baseline ignores the missing bar too: overall mean = 20
    b2 = bars([1.0] * 4, volume=[10.0, 999.0, 30.0, 40.0],
              missing=[False, True, False, False], step=day // 2, t0=t0)  # fmt: skip
    got = {
        s.slot: s
        for s in compute_stats(b2, asset_class="crypto", tf="1h", n=3).volume_by_time or []
    }
    assert got[0].mean_rel_volume == pytest.approx(20 / (80 / 3))  # slot 0: bars 10 and 30
    assert got[720].bars == 1 and got[720].mean_rel_volume == pytest.approx(40 / (80 / 3))


def test_stats_all_zero_volume_gives_empty_profile() -> None:
    out = compute_stats(bars([1.0, 2.0], volume=[0.0, 0.0]), asset_class="crypto", tf="1h", n=3)
    assert out.volume_by_time == []


def test_stats_breakout_down_reversal() -> None:
    # n=3. Bar 3 closes 8 below the prior low of 9 (down breakout); bar 5 closes 9.5, back at
    # or above that low (reversed). Bar 8 closes 5 below the prior lows; bars 9-11 stay below.
    close = [10.0, 10, 10, 8, 8, 9.5, 9.5, 9.5, 5, 5, 5, 5]
    b = compute_stats(
        bars(close, high=[c + 1 for c in close], low=[c - 1 for c in close]),
        asset_class="equity", tf="1m", n=3,
    ).breakouts  # fmt: skip
    assert (b.count_down, b.reversed_down) == (2, 1)
    assert b.count_up == 0 and b.reversed_up == 0


def test_stats_breakout_classed_only_with_n_bars_after() -> None:
    # Up breakout at bar 3 (close 12 above 11). Series ends exactly n=3 bars later (classed:
    # all stay above, so held) versus n-1=2 bars later (not classed at all).
    base = [10.0, 10, 10, 12]

    def run(tail: list[float]) -> tuple[int, int]:
        close = base + tail
        b = compute_stats(
            bars(close, high=[c + 1 for c in close], low=[c - 1 for c in close],
                 volume=[10.0] * len(close)),
            asset_class="equity", tf="1m", n=3,
        ).breakouts  # fmt: skip
        assert b.count_up == 1
        return b.reversed_up, int(b.median_rel_volume_held is not None)

    # relative volume needs 20 earlier volumes, so check classification through reversal:
    reversed_exact, _ = run([12.5, 12.5, 11.0])  # 3 bars after, last is back inside: reversed
    reversed_short, _ = run([12.5, 11.0])  # only 2 bars after: not classed, so not reversed
    assert reversed_exact == 1 and reversed_short == 0
