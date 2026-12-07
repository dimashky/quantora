"""The scanner's feature snapshot and condition evaluation (pure, hand-built bars).

Every reference value below is a plain loop written in this file, never the code under test
(except the 2E alignment, which the correlation feature is specified to reuse).
"""

import math

import numpy as np
import pytest

from quantora_engine.analysis import scan
from quantora_engine.analysis.errors import BadParams
from quantora_engine.analysis.relationships import Frame, compute_correlation
from quantora_engine.analysis.scan import (
    FEATURES,
    BenchmarkFrame,
    Condition,
    compute_features,
    evaluate,
)
from quantora_engine.analysis.stats import StatBars

DAY = 86_400_000
T0 = 1_700_000_000_000 // DAY * DAY


def make_bars(
    n: int, tail: str = "up", missing: bool = False, volume_last: float = 2600.0
) -> StatBars:
    close = [100.0 + 8.0 * math.sin(i / 9.0) + 0.04 * i for i in range(n)]
    high = [close[i] + 1.0 + 0.25 * (i % 3) for i in range(n)]
    low = [close[i] - 1.0 - 0.15 * (i % 4) for i in range(n)]
    vol = [1000.0 + 37.0 * (i % 13) for i in range(n)]
    vol[-1] = volume_last
    if n > 21 and tail == "up":
        close[-1] = max(high[-21:-1]) + 2.0
        high[-1] = close[-1] + 1.0
    elif n > 21 and tail == "down":
        close[-1] = min(low[-21:-1]) - 2.0
        low[-1] = close[-1] - 1.0
    return StatBars(
        ts=np.array([T0 + i * DAY for i in range(n)], dtype=np.int64),
        high=np.array(high),
        low=np.array(low),
        close=np.array(close),
        volume=np.array(vol),
        volume_missing=np.full(n, missing, dtype=np.bool_),
    )


# -- plain-loop references ---------------------------------------------------------------


def loop_atr(bars: StatBars, n: int = 14) -> list[float]:
    out = [math.nan] * len(bars.close)
    seed, value = 0.0, 0.0
    for i in range(len(bars.close)):
        tr = bars.high[i] - bars.low[i]
        if i > 0:
            tr = max(
                tr, abs(bars.high[i] - bars.close[i - 1]), abs(bars.low[i] - bars.close[i - 1])
            )
        if i < n:
            seed += tr
            if i == n - 1:
                value = seed / n
                out[i] = value
        else:
            value = (value * (n - 1) + tr) / n
            out[i] = value
    return out


def loop_rsi(close: np.ndarray, n: int = 14) -> float:
    gains = [max(close[i] - close[i - 1], 0.0) for i in range(1, len(close))]
    losses = [max(close[i - 1] - close[i], 0.0) for i in range(1, len(close))]
    ag = sum(gains[:n]) / n
    al = sum(losses[:n]) / n
    for g, ls in zip(gains[n:], losses[n:], strict=True):
        ag = (ag * (n - 1) + g) / n
        al = (al * (n - 1) + ls) / n
    return 100.0 - 100.0 / (1.0 + ag / al)


def loop_adx(bars: StatBars, n: int = 14) -> float:
    h, lo, c = bars.high, bars.low, bars.close
    trs, pdms, mdms = [], [], []
    for i in range(1, len(c)):
        trs.append(max(h[i] - lo[i], abs(h[i] - c[i - 1]), abs(lo[i] - c[i - 1])))
        up, dn = h[i] - h[i - 1], lo[i - 1] - lo[i]
        pdms.append(up if up > dn and up > 0 else 0.0)
        mdms.append(dn if dn > up and dn > 0 else 0.0)
    s_tr, s_p, s_m = sum(trs[:n]) / n, sum(pdms[:n]) / n, sum(mdms[:n]) / n
    dxs: list[float] = []

    def dx(a: float, b: float, t: float) -> float:
        pdi, mdi = 100 * a / t, 100 * b / t
        return 100 * abs(pdi - mdi) / (pdi + mdi) if pdi + mdi > 0 else 0.0

    dxs.append(dx(s_p, s_m, s_tr))
    adx = math.nan
    for k in range(n, len(trs)):
        s_tr = (s_tr * (n - 1) + trs[k]) / n
        s_p = (s_p * (n - 1) + pdms[k]) / n
        s_m = (s_m * (n - 1) + mdms[k]) / n
        d = dx(s_p, s_m, s_tr)
        if len(dxs) < n:
            dxs.append(d)
            if len(dxs) == n:
                adx = sum(dxs) / n
        else:
            adx = (adx * (n - 1) + d) / n
    return adx


def loop_mid_rank(values: list[float]) -> float:
    last = values[-1]
    below = sum(1 for v in values if v < last)
    equal = sum(1 for v in values if v == last)
    return (below + 0.5 * equal) / len(values)


def loop_pearson(x: list[float], y: list[float]) -> float:
    mx, my = sum(x) / len(x), sum(y) / len(y)
    sxy = sum((a - mx) * (b - my) for a, b in zip(x, y, strict=True))
    sxx = sum((a - mx) ** 2 for a in x)
    syy = sum((b - my) ** 2 for b in y)
    return sxy / math.sqrt(sxx * syy)


# -- features ----------------------------------------------------------------------------


@pytest.mark.parametrize("tail", ["up", "down", "none"])
def test_features_match_independent_loops(tail: str) -> None:
    bars = make_bars(300, tail=tail)
    c, h, lo, v = bars.close, bars.high, bars.low, bars.volume
    last_ts = int(bars.ts[-1])
    f = compute_features(
        bars, "equity", "1D", None, flagged_bars=3, newest_last_ts=last_ts + 5 * DAY
    )
    approx = pytest.approx

    assert f["rel_volume"] == approx(v[-1] / (sum(v[-21:-1]) / 20))
    atr = loop_atr(bars)
    assert f["atr_pct"] == approx(atr[-1] / c[-1] * 100.0)
    ratios = [a / x for a, x in zip(atr, c, strict=True) if not math.isnan(a)]
    assert f["atr_percentile"] == approx(loop_mid_rank(ratios))
    for k in (1, 5, 20):
        assert f[f"ret_{k}"] == approx(100.0 * math.log(c[-1] / c[-1 - k]))
    assert f["abs_ret_5"] == approx(abs(100.0 * math.log(c[-1] / c[-6])))
    assert f["rsi"] == approx(loop_rsi(c))
    assert f["close_vs_sma50_pct"] == approx((c[-1] / (sum(c[-50:]) / 50) - 1.0) * 100.0)
    assert f["dist_high_250_pct"] == approx((c[-1] - max(h[-250:])) / c[-1] * 100.0)
    assert f["dist_low_250_pct"] == approx((c[-1] - min(lo[-250:])) / c[-1] * 100.0)
    expected = {"up": 1, "down": -1, "none": 0}[tail]
    if tail == "none":  # the plain rule: close beyond the previous 20 bars' extremes
        assert c[-1] <= max(h[-21:-1]) and c[-1] >= min(lo[-21:-1])
    assert f["breakout"] == expected
    assert f["adx"] == approx(loop_adx(bars))
    assert f["corr_change"] is None and f["abs_corr_change"] is None
    assert f["flagged_bars"] == 3
    assert f["last_ts"] == last_ts
    assert f["stale_bars"] == 5
    assert set(f) == set(FEATURES)


def test_features_null_when_too_few_bars() -> None:
    f = compute_features(make_bars(25, tail="none"), "equity", "1D", None)
    assert f["close_vs_sma50_pct"] is None
    assert f["adx"] is None  # needs 2 * 14 - 1 = 27 bars
    assert f["atr_percentile"] is None and f["dist_high_250_pct"] is None  # need 60 bars
    assert f["dist_low_250_pct"] is None
    for key in ("rsi", "atr_pct", "ret_1", "ret_5", "ret_20", "rel_volume", "breakout"):
        assert f[key] is not None, key
    g = compute_features(make_bars(10, tail="none"), "equity", "1D", None)
    assert g["ret_20"] is None and g["rsi"] is None and g["breakout"] is None
    assert g["rel_volume"] is None and g["atr_pct"] is None
    assert g["ret_5"] is not None and g["ret_1"] is not None
    assert g["last_ts"] == int(make_bars(10).ts[-1])
    one = compute_features(make_bars(1, tail="none"), "equity", "1D", None)
    assert one["ret_1"] is None and one["last_ts"] is not None


def test_features_without_volume_have_null_volume_features_and_are_not_skipped() -> None:
    f = compute_features(make_bars(120, tail="up", missing=True), "equity", "1D", None)
    assert f["rel_volume"] is None
    assert f["breakout"] == 1  # the breakout direction needs prices only
    for key in ("atr_pct", "rsi", "adx", "ret_5", "dist_high_250_pct"):
        assert f[key] is not None, key
    assert FEATURES["rel_volume"].needs_volume
    assert [k for k, d in FEATURES.items() if d.needs_volume] == ["rel_volume"]


def test_stale_bars_computed_against_newest_last_bar() -> None:
    bars = make_bars(80, tail="none")
    last = int(bars.ts[-1])
    at = lambda newest: compute_features(  # noqa: E731
        bars, "equity", "1D", None, newest_last_ts=newest
    )["stale_bars"]
    assert at(last) == 0
    assert at(last + 3 * DAY) == 3
    assert at(last + 3 * DAY + DAY // 2) == 3  # whole bars only (rounded down)
    assert at(last - DAY) == 0  # never negative
    assert compute_features(bars, "equity", "1D", None)["stale_bars"] is None  # no reference
    hourly = compute_features(bars, "equity", "1h", None, newest_last_ts=last + 7 * 3_600_000)
    assert hourly["stale_bars"] == 7


def frames(n: int, drop: set[int]) -> tuple[StatBars, BenchmarkFrame]:
    rng = np.random.default_rng(11)
    base_close = 100.0 * np.exp(np.cumsum(rng.normal(0.0, 0.01, n)))
    drive = rng.normal(0.0, 0.01, n)
    bench_close = 50.0 * np.exp(np.cumsum(0.6 * np.diff(np.log(base_close), prepend=0.0) + drive))
    bars = make_bars(n, tail="none")
    bars = StatBars(
        ts=bars.ts, high=base_close + 1, low=base_close - 1, close=base_close,
        volume=bars.volume, volume_missing=bars.volume_missing,
    )  # fmt: skip
    keep = [i for i in range(n) if i not in drop]
    bench = BenchmarkFrame(
        instrument_id=2, ts=bars.ts[keep], close=bench_close[keep], asset_class="equity"
    )
    return bars, bench


def test_corr_change_matches_relationships_alignment() -> None:
    bars, bench = frames(300, drop={40, 41, 150, 280})
    f = compute_features(bars, "equity", "1D", bench)
    core = compute_correlation(
        [
            Frame(1, "A", bars.ts, bars.close),
            Frame(2, "B", bench.ts, bench.close),
        ],
        ["equity", "equity"],
        tf="1D", window=60, benchmark=1,
    )  # fmt: skip
    assert core.pair.change is not None
    assert f["corr_change"] == pytest.approx(core.pair.change)
    assert f["abs_corr_change"] == pytest.approx(abs(core.pair.change))
    # with identical timestamps the plain loop gives the same number
    full, same = frames(300, drop=set())
    g = compute_features(full, "equity", "1D", same)
    rb = [math.log(same.close[i] / same.close[i - 1]) for i in range(1, 300)]
    ra = [math.log(full.close[i] / full.close[i - 1]) for i in range(1, 300)]
    recent = loop_pearson(ra[-60:], rb[-60:])
    prior = loop_pearson(ra[-120:-60], rb[-120:-60])
    assert g["corr_change"] == pytest.approx(recent - prior)
    # a benchmark that is the instrument itself, or too short, gives null
    short, short_b = frames(100, drop=set())
    assert compute_features(short, "equity", "1D", short_b)["corr_change"] is None


# -- conditions --------------------------------------------------------------------------


def cond(feature: str, op: str, value: float, value2: float | None = None) -> Condition:
    return Condition.model_validate(
        {"feature": feature, "op": op, "value": value, "value2": value2}
    )


def test_condition_ops_between_inclusive_and_null_never_matches() -> None:
    f: dict[str, float | int | None] = {"rsi": 70.0, "ret_5": None, "rel_volume": 2.0}
    assert evaluate(f, [cond("rsi", ">=", 70)])
    assert not evaluate(f, [cond("rsi", ">", 70)])
    assert evaluate(f, [cond("rsi", "<=", 70)])
    assert not evaluate(f, [cond("rsi", "<", 70)])
    assert evaluate(f, [cond("rsi", "between", 70, 80)])  # inclusive at both ends
    assert evaluate(f, [cond("rsi", "between", 60, 70)])
    assert not evaluate(f, [cond("rsi", "between", 70.0001, 80)])
    for op in (">", ">=", "<", "<="):  # a null never matches, whatever the op
        assert not evaluate(f, [cond("ret_5", op, 0)])
    assert not evaluate(f, [cond("ret_5", "between", -100, 100)])
    assert not evaluate(f, [cond("missing", ">=", 0)])  # an absent feature is a null too
    assert evaluate(f, [cond("rsi", ">=", 70), cond("rel_volume", ">=", 2)])  # AND
    assert not evaluate(f, [cond("rsi", ">=", 70), cond("rel_volume", ">", 2)])


def test_validation_rejects_unknown_feature_bad_op_over_four_conditions_oversized_universe() -> (
    None
):
    ok = [cond("rsi", ">=", 70)]
    scan.validate_conditions(ok, None)  # does not raise
    with pytest.raises(BadParams, match="rsi_x"):
        scan.validate_conditions([cond("rsi_x", ">=", 1)], None)
    with pytest.raises(Exception):  # noqa: B017 - the operator set is a Literal
        cond("rsi", "==", 70)
    five = [cond("rsi", ">=", i) for i in range(5)]
    with pytest.raises(BadParams, match="four"):
        scan.validate_conditions(five, None)
    with pytest.raises(BadParams, match="at least one"):
        scan.validate_conditions([], None)
    with pytest.raises(BadParams, match="second value"):
        scan.validate_conditions([cond("rsi", "between", 10)], None)
    with pytest.raises(BadParams, match="lower"):
        scan.validate_conditions([cond("rsi", "between", 80, 10)], None)
    with pytest.raises(BadParams, match="number"):
        scan.validate_conditions([cond("rsi", ">=", float("nan"))], None)
    scan.check_universe_size(2000)
    with pytest.raises(BadParams, match="2,000"):
        scan.check_universe_size(2001)
    with pytest.raises(BadParams, match="sort"):
        scan.validate_sort("nope")
    scan.validate_sort(None)
    scan.validate_sort("rel_volume")
    for needs in ("corr_change", "abs_corr_change"):
        with pytest.raises(BadParams, match="benchmark"):
            scan.validate_conditions([cond(needs, ">=", 0.4)], None)
        scan.validate_conditions([cond(needs, ">=", 0.4)], 7)


def test_registry_has_exactly_the_specified_features() -> None:
    assert list(FEATURES) == [
        "rel_volume", "atr_pct", "atr_percentile", "ret_1", "ret_5", "ret_20", "abs_ret_5",
        "rsi", "close_vs_sma50_pct", "dist_high_250_pct", "dist_low_250_pct", "breakout",
        "adx", "corr_change", "abs_corr_change", "flagged_bars", "stale_bars", "last_ts",
    ]  # fmt: skip
    assert {k for k, d in FEATURES.items() if d.caveat} == {"flagged_bars", "stale_bars", "last_ts"}
    for d in FEATURES.values():
        assert d.label and d.description and d.unit is not None


def test_default_sort_skips_caveat_fields() -> None:
    assert scan.effective_sort(None, [cond("stale_bars", "<=", 2), cond("rsi", ">=", 70)]) == "rsi"
    assert scan.effective_sort(None, [cond("rsi", ">=", 70)]) == "rsi"
    assert scan.effective_sort(None, [cond("last_ts", ">=", 1)]) is None
    assert scan.effective_sort("ret_5", [cond("rsi", ">=", 70)]) == "ret_5"


def test_sort_direction_follows_the_sort_features_condition() -> None:
    low = [cond("rsi", "<=", 30)]
    assert scan.effective_sort_dir(None, "rsi", low) == "asc"
    assert scan.effective_sort_dir(None, "rsi", [cond("rsi", "<", 30)]) == "asc"
    assert scan.effective_sort_dir(None, "rsi", [cond("rsi", ">=", 70)]) == "desc"
    assert scan.effective_sort_dir(None, "rsi", [cond("rsi", ">", 70)]) == "desc"
    assert scan.effective_sort_dir(None, "rsi", [cond("rsi", "between", 30, 70)]) == "desc"
    # the sort feature's first condition decides, not a caveat condition before it
    mixed = [cond("stale_bars", "<=", 2), cond("dist_low_250_pct", "<=", 2)]
    assert scan.effective_sort_dir(None, "dist_low_250_pct", mixed) == "asc"
    # a sort feature with no condition of its own, or no sort at all: highest first
    assert scan.effective_sort_dir(None, "ret_5", low) == "desc"
    assert scan.effective_sort_dir(None, None, low) == "desc"
    # an explicit direction wins
    assert scan.effective_sort_dir("desc", "rsi", low) == "desc"
    assert scan.effective_sort_dir("asc", "ret_5", [cond("ret_5", ">", 0)]) == "asc"


def test_sort_key_ascending_keeps_nulls_last() -> None:
    rows = [("A", 3.0), ("B", None), ("C", 1.0), ("D", 2.0)]
    for desc, want in ((True, ["A", "D", "C", "B"]), (False, ["C", "D", "A", "B"])):
        got = sorted(rows, key=lambda r: scan.sort_key({"x": r[1]}, r[0], 0, "x", desc))
        assert [r[0] for r in got] == want
