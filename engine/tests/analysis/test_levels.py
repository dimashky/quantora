import numpy as np
import pytest

from quantora_engine.analysis import levels as lv
from quantora_engine.analysis.levels import Cluster, Pivot, cluster_pivots, level_history
from quantora_engine.analysis.stats import StatBars

DAY = 86_400_000


def piv(price: float, conf: int) -> Pivot:
    return Pivot(price=price, bar=conf - 2, conf=conf)


def zigzag(legs: list[float], leg_len: int = 4, wick: float = 0.5) -> StatBars:
    """Closes moving linearly between the given turning prices; high/low = close +/- wick."""
    close: list[float] = [legs[0]]
    for a, b in zip(legs, legs[1:], strict=False):
        close += [a + (b - a) * j / leg_len for j in range(1, leg_len + 1)]
    c = np.array(close)
    m = len(c)
    return StatBars(
        ts=np.arange(m, dtype=np.int64) * DAY,
        high=c + wick,
        low=c - wick,
        close=c,
        volume=np.full(m, 1000.0),
        volume_missing=np.zeros(m, dtype=np.bool_),
    )


def run(bars: StatBars, **kw: float) -> lv.LevelsCore:
    args = {"k": 2, "tolerance_atr": 0.5, "min_touches": 2} | kw
    return lv.compute_levels(bars, tf="1D", **args)  # type: ignore[arg-type]


def test_levels_cluster_hand_case() -> None:
    # sorted 99.9, 100.0, 100.2: each gap to the running mean (99.9, 99.95, ...) is <= 0.5
    atr = np.ones(50)
    pivots = [piv(100.0, 10), piv(100.2, 20), piv(99.9, 30), piv(120.0, 40)]
    clusters = cluster_pivots(pivots, atr, 0.5)
    assert [len(c.pivots) for c in clusters] == [3, 1]
    c = clusters[0]
    assert c.price == pytest.approx((100.0 + 100.2 + 99.9) / 3)
    assert c.band == (99.9, 100.2)
    # min_touches 2 drops the lone 120
    kept = [c for c in clusters if len(c.pivots) >= 2]
    assert len(kept) == 1 and kept[0].price == pytest.approx(100.0333, abs=1e-3)


def test_levels_tolerance_scales_with_atr() -> None:
    pivots = [piv(100.0, 10), piv(100.3, 20)]
    wide = cluster_pivots(pivots, np.full(50, 1.0), 0.5)  # tolerance 0.5 >= gap 0.3
    tight = cluster_pivots(pivots, np.full(50, 0.1), 0.5)  # tolerance 0.05 < gap 0.3
    assert [len(c.pivots) for c in wide] == [2]
    assert [len(c.pivots) for c in tight] == [1, 1]


def test_levels_cluster_uses_atr_at_latest_confirmed_pivot() -> None:
    atr = np.ones(50)
    atr[10] = 0.1  # the open cluster's latest-confirmed pivot (the first one) sits at bar 10
    out = cluster_pivots([piv(100.0, 10), piv(100.3, 30)], atr, 0.5)
    assert [len(c.pivots) for c in out] == [1, 1]


def test_levels_cluster_chain_follows_running_mean() -> None:
    # 100, 100.4, 100.8: the third is 0.6 from the mean 100.2 (> 0.5), so it starts a new cluster
    out = cluster_pivots([piv(100.0, 10), piv(100.4, 11), piv(100.8, 12)], np.ones(20), 0.5)
    assert [len(c.pivots) for c in out] == [2, 1]


def test_levels_side_support_resistance_at() -> None:
    # peaks at 110.5 (high) and troughs at 99.5 (low), two of each
    legs = [105, 110, 100, 110, 100, 110, 100, 110, 100, 110, 100]
    base = zigzag([float(v) for v in legs])
    res = run(base)
    assert {round(x.price, 1) for x in res.levels} == {110.5, 99.5}
    by_price = {round(x.price, 1): x for x in res.levels}
    # last close is 100 (legs end at 100): above the 99.5 trough band, below the 110.5 peak band
    assert by_price[99.5].side == "support" and by_price[110.5].side == "resistance"
    # end on a close inside the trough band: 99.5 exactly
    at = StatBars(
        ts=base.ts, high=base.high, low=base.low, close=base.close.copy(),
        volume=base.volume, volume_missing=base.volume_missing,
    )  # fmt: skip
    at.close[-1] = 99.5
    got = {round(x.price, 1): x.side for x in run(at).levels}
    assert got[99.5] == "at" and got[110.5] == "resistance"
    # above everything -> both are support
    hi = StatBars(
        ts=base.ts, high=base.high, low=base.low, close=base.close.copy(),
        volume=base.volume, volume_missing=base.volume_missing,
    )  # fmt: skip
    hi.close[-1] = 130.0
    assert {x.side for x in run(hi).levels} == {"support"}


def test_levels_pivot_counts_and_timestamps() -> None:
    legs = [105, 110, 100, 110, 100, 110, 100]
    bars = zigzag([float(v) for v in legs])
    res = run(bars)
    # leg_len 4: peaks at bars 4, 12, 20; troughs at 8, 16; the final bar 24 is unconfirmed
    assert res.pivots.highs == 3 and res.pivots.lows == 2
    top = next(x for x in res.levels if round(x.price, 1) == 110.5)
    assert top.first_ts == int(bars.ts[4]) and top.last_ts == int(bars.ts[20])
    assert top.touches == 3


def _hist_ref(
    high: np.ndarray, low: np.ndarray, close: np.ndarray, atr: np.ndarray,
    band: tuple[float, float], start: int,
) -> tuple[int, int, int]:  # fmt: skip
    """Independent formulation: contact flags first, then onsets, then outcomes."""
    n = len(close)
    contact = [bool(low[i] <= band[1] and high[i] >= band[0]) for i in range(n)]
    onsets = [b for b in range(start + 1, n) if contact[b] and not contact[b - 1]]
    held = broke = 0
    for b in onsets:
        above = close[b - 1] > band[1]
        verdict = None
        for c in range(b + 1, min(n, b + 11)):
            if close[c] >= band[1] + atr[c]:
                verdict = "up"
            elif close[c] <= band[0] - atr[c]:
                verdict = "down"
            if verdict:
                break
        if verdict == ("up" if above else "down"):
            held += 1
        elif verdict:
            broke += 1
    return len(onsets), held, broke


def test_levels_history_held_and_broke_hand_case() -> None:
    # band 100..101, ATR 1, history starts after bar 2
    rows = [
        # high, low, close
        (110, 108, 109),  # 0
        (110, 108, 109),  # 1
        (110, 108, 109),  # 2 (confirmation bar of the second pivot), no contact
        (109, 100.5, 101.5),  # 3 first test, price came from above
        (102, 101.5, 101.8),  # 4 no contact (low 101.5 > 101)
        (104, 102.5, 103),  # 5 close 103 >= 101 + 1: above -> held
        (102, 100.8, 101.5),  # 6 second test from above
        (100, 98, 98.5),  # 7 close 98.5 <= 100 - 1: below -> broke
        (98, 97, 97.5),  # 8 no contact
        (100.5, 99, 99.5),  # 9 third test, from below
        (100, 99, 99.8),  # 10 nothing settles it
    ]
    h, lo, c = (np.array([r[i] for r in rows], dtype=float) for i in range(3))
    atr = np.ones(len(rows))
    assert level_history(h, lo, c, atr, (100.0, 101.0), 2) == (3, 1, 1)
    assert _hist_ref(h, lo, c, atr, (100.0, 101.0), 2) == (3, 1, 1)


def test_levels_history_matches_independent_reference() -> None:
    rng = np.random.default_rng(3)
    n = 400
    close = 100 + np.cumsum(rng.normal(0, 0.8, n))
    high, low = close + rng.random(n), close - rng.random(n)
    atr = np.full(n, 0.9)
    for band in ((98.0, 99.0), (100.0, 100.4), (95.0, 105.0)):
        assert level_history(high, low, close, atr, band, 20) == _hist_ref(
            high, low, close, atr, band, 20
        )


def test_levels_history_uses_only_later_bars() -> None:
    rng = np.random.default_rng(8)
    n = 120
    close = 100 + np.cumsum(rng.normal(0, 0.7, n))
    high, low = close + 0.3, close - 0.3
    atr = np.full(n, 0.8)
    band, start = (99.0, 100.0), 50
    base = level_history(high, low, close, atr, band, start)
    h2, l2, c2 = high.copy(), low.copy(), close.copy()
    h2[:start] += 40.0
    l2[:start] += 40.0
    c2[:start] += 40.0  # rewrite everything before the confirmation bar
    assert level_history(h2, l2, c2, atr, band, start) == base


def test_levels_empty_window_returns_empty_list() -> None:
    empty = StatBars(
        ts=np.zeros(0, dtype=np.int64), high=np.zeros(0), low=np.zeros(0), close=np.zeros(0),
        volume=np.zeros(0), volume_missing=np.zeros(0, dtype=np.bool_),
    )  # fmt: skip
    assert run(empty).levels == []
    short = zigzag([100.0, 105.0], leg_len=3)  # 4 bars < 2k+1 = 5
    res = run(short)
    assert res.levels == [] and res.pivots.highs == 0
    one = zigzag([100.0, 100.0], leg_len=1)
    assert run(one, k=5).levels == []
    flat = zigzag([100.0, 100.0, 100.0], leg_len=20, wick=0.0)  # no pivots, ATR 0
    assert run(flat).levels == []


def test_levels_capped_at_12_nearest_first(monkeypatch: pytest.MonkeyPatch) -> None:
    bars = zigzag([105.0, 110.0, 100.0, 110.0, 100.0, 110.0, 100.0, 110.0, 100.0])
    n = len(bars.close)

    def fake(pivots: list[Pivot], atr: np.ndarray, tol: float) -> list[Cluster]:
        # 20 two-pivot clusters at prices 100 + 10 j, j = 0..19, shuffled order
        out = [
            Cluster([Pivot(100.0 + 10 * j, 3, 9), Pivot(100.0 + 10 * j, 5, 12)]) for j in range(20)
        ]
        return out[::-1]

    monkeypatch.setattr(lv, "cluster_pivots", fake)
    res = run(bars)
    assert len(res.levels) == lv.MAX_LEVELS == 12
    last = float(bars.close[-1])
    dist = [abs(x.price - last) for x in res.levels]
    assert dist == sorted(dist)
    assert n > 12
    # the 12 nearest of the 20: nothing dropped is closer than something kept
    all_prices = [100.0 + 10 * j for j in range(20)]
    kept = {x.price for x in res.levels}
    dropped = [p for p in all_prices if p not in kept]
    assert min(abs(p - last) for p in dropped) >= max(dist)


def test_compute_levels_hand_case_end_to_end() -> None:
    # peaks at 110.5 (three), troughs at 99.5 (two) plus one lone higher peak that must not
    # become a level with min_touches 2
    legs = [105.0, 110, 100, 110, 100, 110, 100, 125, 100, 110, 100, 105, 104, 105, 104]
    bars = zigzag([float(v) for v in legs])
    res = run(bars)
    prices = {round(x.price, 1) for x in res.levels}
    assert 125.5 not in prices and 99.5 in prices
    assert all(x.touches >= 2 for x in res.levels)
    only = {round(x.price, 1): x for x in run(bars, min_touches=1).levels}
    assert 125.5 in only and only[125.5].touches == 1  # present once the minimum allows it


def test_compute_levels_changes_before_first_pivot_never_change_counts() -> None:
    legs = [105.0, 110, 100, 110, 100, 110, 100, 110, 100, 110, 100, 108, 101, 109, 101]
    body = zigzag([float(v) for v in legs])

    def with_lead(level: float) -> StatBars:
        lead = np.full(20, level)
        return StatBars(
            ts=np.arange(20 + len(body.close), dtype=np.int64) * DAY,
            high=np.concatenate([lead, body.high]),
            low=np.concatenate([lead, body.low]),
            close=np.concatenate([lead, body.close]),
            volume=np.full(20 + len(body.close), 1000.0),
            volume_missing=np.zeros(20 + len(body.close), dtype=np.bool_),
        )

    def counts(bars: StatBars) -> dict[float, tuple[int, int, int]]:
        return {round(x.price, 1): (x.tests, x.held, x.broke) for x in run(bars).levels}

    a, b = counts(with_lead(100.0)), counts(with_lead(105.0))  # bars before any pivot differ
    assert a == b and a  # a level with a non-trivial history exists
    assert any(v[0] > 0 for v in a.values())


def test_levels_rank_and_cap_before_history(monkeypatch: pytest.MonkeyPatch) -> None:
    bars = zigzag([105.0, 110.0, 100.0, 110.0, 100.0, 110.0, 100.0, 110.0, 100.0])
    calls: list[int] = []
    real = lv.level_history

    def spy(*a, **k):  # type: ignore[no-untyped-def]
        calls.append(1)
        return real(*a, **k)

    def fake(pivots: list[Pivot], atr: np.ndarray, tol: float) -> list[Cluster]:
        return [
            Cluster([Pivot(100.0 + 10 * j, 3, 9), Pivot(100.0 + 10 * j, 5, 12)]) for j in range(40)
        ]

    monkeypatch.setattr(lv, "level_history", spy)
    monkeypatch.setattr(lv, "cluster_pivots", fake)
    res = run(bars)
    assert len(res.levels) == 12 and len(calls) == 12  # history only for the capped set


def test_levels_under_cap_unchanged_by_ranking_first() -> None:
    """Pins the result to the older order of work: history for every cluster, then rank."""
    legs = [105.0, 110, 100, 110, 100, 110, 100, 110, 100, 108, 101, 109, 101]
    bars = zigzag([float(v) for v in legs])
    res = run(bars)
    assert 0 < len(res.levels) <= 12
    x = lv.kernel_input(bars)
    rs = lv.validate_specs(
        [lv.Spec(id="swing", params={"k": 2}), lv.Spec(id="atr", params={"n": 14})], tf="1D"
    )
    sw = lv.run_kernel(rs[0], x, None)[0]
    atr = lv.run_kernel(rs[1], x, None)[0]["value"]
    pivots, _, _ = lv._pivots_of(sw, 2)
    last = float(bars.close[-1])
    old = []
    for cl in cluster_pivots(pivots, atr, 0.5):
        if len(cl.pivots) < 2:
            continue
        confs = sorted(p.conf for p in cl.pivots)
        hist = level_history(bars.high, bars.low, bars.close, atr, cl.band, confs[1])
        gap = max(cl.band[0] - last, last - cl.band[1], 0.0)
        old.append((gap, abs(cl.price - last), cl.price, hist))
    old.sort(key=lambda r: (r[0], r[1]))
    assert [(x.price, (x.tests, x.held, x.broke)) for x in res.levels] == [
        (p, h) for _, _, p, h in old
    ]
