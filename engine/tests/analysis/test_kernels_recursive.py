import math

import numpy as np
import pytest
from hypothesis import given, settings
from hypothesis import strategies as st
from numpy.typing import NDArray

from quantora_engine.analysis.kernels import KernelInput, run_kernel
from quantora_engine.analysis.kernels.state import decode_state, encode_state
from quantora_engine.analysis.registry import ResolvedSpec, Spec, validate_specs
from tests.analysis.test_kernels_rolling import _assert_golden

NAN = float("nan")
F = NDArray[np.float64]


def spec(id_: str, **params: float) -> ResolvedSpec:
    return validate_specs([Spec(id=id_, params=dict(params))], tf="1h")[0]


def kin(
    close: list[float],
    volume: list[float] | None = None,
    missing: list[bool] | None = None,
    *,
    high: list[float] | None = None,
    low: list[float] | None = None,
    anchor: list[int] | None = None,
) -> KernelInput:
    n = len(close)
    c = np.array(close, dtype=np.float64)
    return KernelInput(
        ts=np.arange(n, dtype=np.int64) * 86_400_000,
        high=np.array(high, dtype=np.float64) if high is not None else c.copy(),
        low=np.array(low, dtype=np.float64) if low is not None else c.copy(),
        close=c,
        volume=np.array(volume if volume is not None else [1.0] * n, dtype=np.float64),
        volume_missing=np.array(missing if missing is not None else [False] * n, dtype=np.bool_),
        anchor=np.array(anchor if anchor is not None else [0] * n, dtype=np.int64),
        slot=np.zeros(n, dtype=np.int64),
        periods_per_year=252.0,
    )


def sl(x: KernelInput, a: int, b: int) -> KernelInput:
    return KernelInput(
        x.ts[a:b],
        x.high[a:b],
        x.low[a:b],
        x.close[a:b],
        x.volume[a:b],
        x.volume_missing[a:b],
        x.anchor[a:b],
        x.slot[a:b],
        x.periods_per_year,
    )


def same(a: F, b: list[float]) -> bool:
    return bool(np.array_equal(a, np.array(b, dtype=np.float64), equal_nan=True))


def test_ema_seeded_with_sma() -> None:
    out, _ = run_kernel(spec("ema", n=3), kin([1, 2, 3, 4, 5, 6]), None)
    assert same(out["value"], [NAN, NAN, 2, 3, 4, 5])


def test_rsi_wilder_constant_up_is_100() -> None:
    out, _ = run_kernel(spec("rsi", n=3), kin([1, 2, 3, 4, 5, 6]), None)
    assert same(out["value"], [NAN, NAN, NAN, 100, 100, 100])


def test_rsi_flat_series_is_null() -> None:
    # zero average gain and zero average loss: undefined, so null (documented in ANALYSIS.md)
    out, _ = run_kernel(spec("rsi", n=3), kin([5.0] * 6), None)
    assert np.isnan(out["value"]).all()


def test_rsi_constant_down_is_0() -> None:
    out, _ = run_kernel(spec("rsi", n=3), kin([6, 5, 4, 3, 2]), None)
    assert same(out["value"], [NAN, NAN, NAN, 0, 0])


# Wilder's RSI(14) worked example as published in the StockCharts "Relative Strength
# Index (RSI)" ChartSchool spreadsheet (cs-rsi.xls): closes 44.34 ... and RSI values
# 70.53, 66.32, 66.55, 69.41, 66.36, 57.97 from the 15th close on (2 decimals).
WILDER_CLOSES = [
    44.3389, 44.0902, 44.1497, 43.6124, 44.3278, 44.8264, 45.0955, 45.4245, 45.8433,
    46.0826, 45.8931, 46.0328, 45.6140, 46.2820, 46.2820, 46.0028, 46.0328, 46.4116,
    46.2222, 45.6439, 46.2122, 46.2521, 45.7137, 46.4515, 45.7835, 45.3548, 44.0288,
    44.1783, 44.2181, 44.5672,
]  # fmt: skip
WILDER_RSI = [70.53, 66.32, 66.55, 69.41, 66.36, 57.97]


def test_rsi_hand_case() -> None:
    out, _ = run_kernel(spec("rsi", n=14), kin(WILDER_CLOSES), None)
    v = out["value"]
    assert np.isnan(v[:14]).all()
    assert v[14:20] == pytest.approx(WILDER_RSI, abs=0.01)


def test_macd_columns_and_signal_seed() -> None:
    closes = [float(i * i % 17) + i for i in range(1, 30)]
    rs = spec("macd", fast=3, slow=5, signal=3)
    out, _ = run_kernel(rs, kin(closes), None)
    fast = run_kernel(spec("ema", n=3), kin(closes), None)[0]["value"]
    slow = run_kernel(spec("ema", n=5), kin(closes), None)[0]["value"]
    m = out["macd"]
    assert np.isnan(m[:4]).all() and not np.isnan(m[4:]).any()  # valid from slow-1
    assert np.array_equal(m[4:], (fast - slow)[4:])
    s = out["signal"]
    assert np.isnan(s[:6]).all() and not np.isnan(s[6:]).any()  # slow-1+signal-1
    assert s[6] == pytest.approx(float(np.mean(m[4:7])), abs=1e-12)  # SMA seed
    a = 2.0 / 4.0
    assert s[7] == pytest.approx(s[6] + a * (m[7] - s[6]), abs=1e-12)
    h = out["hist"]
    assert np.isnan(h[:6]).all()
    assert np.array_equal(h[6:], (m - s)[6:])


def test_atr_first_tr_is_high_minus_low() -> None:
    x = kin([10, 11, 12], high=[12, 13, 14], low=[9, 10, 11])
    out, _ = run_kernel(spec("atr", n=2), x, None)
    # TR0 = 3 (high-low only), TR1 = max(3, |13-10|, |10-10|) = 3 -> seed mean 3
    assert same(out["value"], [NAN, 3.0, 3.0])


def test_atr_true_range_uses_previous_close_and_wilder() -> None:
    x = kin([10, 20, 20], high=[11, 21, 20.5], low=[9, 19, 20])
    out, _ = run_kernel(spec("atr", n=2), x, None)
    # TR0 = 2; TR1 = max(2, 11, 9) = 11; seed = 6.5; TR2 = max(0.5, 0.5, 0) = 0.5
    assert same(out["value"], [NAN, 6.5, (6.5 * 1 + 0.5) / 2])


def test_obv_equal_close_adds_zero() -> None:
    out, _ = run_kernel(spec("obv"), kin([1, 2, 2, 1], [5, 10, 7, 3]), None)
    assert same(out["value"], [0, 10, 10, 7])
    assert same(out["restart"], [0, 0, 0, 0])


def test_obv_restarts_after_missing_volume() -> None:
    x = kin([1, 2, 3, 4, 5], [5, 10, 99, 20, 30], [False, False, True, False, False])
    out, _ = run_kernel(spec("obv"), x, None)
    assert same(out["value"], [0, 10, NAN, 0, 30])
    assert same(out["restart"], [0, 0, 0, 1, 0])


def test_obv_genuine_zero_volume_is_used() -> None:
    out, _ = run_kernel(spec("obv"), kin([1, 2, 3], [5, 0, 4]), None)
    assert same(out["value"], [0, 0, 4])


def test_vwap_resets_each_anchor_and_ignores_missing_volume_bars() -> None:
    x = kin(
        [3, 6, 9, 12, 15, 18],
        [1, 2, 99, 1, 1, 3],
        [False, False, True, False, False, False],
        anchor=[0, 0, 0, 1, 1, 1],
    )  # high = low = close, so typical price = close
    out, _ = run_kernel(spec("vwap"), x, None)
    assert same(out["value"], [3.0, 5.0, NAN, 12.0, 13.5, (12 + 15 + 54) / 5])


def test_vwap_typical_price() -> None:
    x = kin([3.0], [2.0], high=[6.0], low=[0.0])
    out, _ = run_kernel(spec("vwap"), x, None)
    assert out["value"][0] == 3.0  # (6 + 0 + 3) / 3


def test_vwap_zero_cumulative_volume_is_null() -> None:
    out, _ = run_kernel(spec("vwap"), kin([5, 6, 7], [0, 0, 2]), None)
    assert same(out["value"], [NAN, NAN, 7.0])


def test_vwap_missing_first_bar_then_anchor_reset_on_missing_bar() -> None:
    x = kin([5, 6, 7], [9, 9, 2], [True, True, False], anchor=[0, 1, 1])
    out, _ = run_kernel(spec("vwap"), x, None)
    assert same(out["value"], [NAN, NAN, 7.0])


def test_state_is_json_roundtrippable_for_every_kernel() -> None:
    x = kin([float(i) + (i % 3) for i in range(1, 40)])
    for rs in (
        spec("ema", n=5),
        spec("rsi", n=5),
        spec("macd", fast=3, slow=5, signal=3),
        spec("atr", n=5),
        spec("obv"),
        spec("vwap"),
        spec("adx", n=5),
        spec("supertrend", n=5),
        spec("keltner", ema=5, atr=4),
        spec("ad"),
    ):
        _, state = run_kernel(rs, x, None)
        assert decode_state(encode_state(state)) == state or encode_state(
            decode_state(encode_state(state))
        ) == encode_state(state)


def _chunked(rs: ResolvedSpec, x: KernelInput, cuts: list[int]) -> dict[str, F]:
    bounds = [0, *sorted(set(cuts)), len(x.ts)]
    state = None
    parts: list[dict[str, F]] = []
    for a, b in zip(bounds, bounds[1:], strict=False):
        out, state = run_kernel(rs, sl(x, a, b), state)
        state = decode_state(encode_state(state))
        parts.append(out)
    return {k: np.concatenate([p[k] for p in parts]) for k in parts[0]}


@settings(max_examples=150, deadline=None)
@given(
    data=st.data(),
    closes=st.lists(st.floats(0.01, 1e6, allow_nan=False), min_size=1, max_size=120),
    n=st.integers(2, 20),
    ind=st.sampled_from(["ema", "rsi", "macd", "atr", "obv", "vwap"]),
)
def test_recursive_chunked_equals_whole(
    data: st.DataObject, closes: list[float], n: int, ind: str
) -> None:
    m = len(closes)
    miss = data.draw(st.lists(st.booleans(), min_size=m, max_size=m))
    vol = data.draw(st.lists(st.floats(0.0, 1e6, allow_nan=False), min_size=m, max_size=m))
    spread = data.draw(st.lists(st.floats(0.0, 50.0, allow_nan=False), min_size=m, max_size=m))
    anchors = np.cumsum(data.draw(st.lists(st.integers(0, 1), min_size=m, max_size=m))).tolist()
    if ind == "macd":
        rs = spec("macd", fast=n, slow=n + 3, signal=max(2, n // 2))
    elif ind in ("obv", "vwap"):
        rs = spec(ind)
    else:
        rs = spec(ind, n=n)
    x = kin(
        closes,
        vol,
        miss,
        high=[c + s for c, s in zip(closes, spread, strict=True)],
        low=[c - s / 2 for c, s in zip(closes, spread, strict=True)],
        anchor=[int(a) for a in anchors],
    )
    cuts = data.draw(st.lists(st.integers(0, m), max_size=5))
    whole, _ = run_kernel(rs, x, None)
    chunk = _chunked(rs, x, cuts)
    assert whole.keys() == chunk.keys()
    for k in whole:
        assert whole[k].shape == (m,)
        assert whole[k].tobytes() == chunk[k].tobytes()


# ---- Phase 2B group C: adx, supertrend, keltner, ad ----


def _walk(m: int, seed: int = 7) -> KernelInput:
    rng = np.random.default_rng(seed)
    c = 100.0 * np.exp(np.cumsum(rng.normal(0.0, 0.02, m)))
    up = np.abs(rng.normal(0.0, 0.01, m)) * c
    dn = np.abs(rng.normal(0.0, 0.01, m)) * c
    return kin(c.tolist(), high=(c + up).tolist(), low=(c - dn).tolist())


def test_adx_first_valid_bar_is_2n_minus_1() -> None:
    n = 4
    out, _ = run_kernel(spec("adx", n=n), _walk(40), None)
    valid = np.flatnonzero(~np.isnan(out["adx"]))
    assert valid[0] == 2 * n - 1
    assert not np.isnan(out["adx"][valid[0] :]).any()
    di = np.flatnonzero(~np.isnan(out["plus_di"]))
    assert di[0] == n
    assert np.array_equal(np.isnan(out["plus_di"]), np.isnan(out["minus_di"]))
    assert ((out["adx"][valid] >= 0.0) & (out["adx"][valid] <= 100.0)).all()


def test_adx_hand_case_pure_uptrend() -> None:
    # Every bar makes a higher high and higher low by 1: +DM = 1, -DM = 0, TR = 2 (H-L = 2).
    c = [float(10 + i) for i in range(12)]
    x = kin(c, high=[v + 1 for v in c], low=[v - 1 for v in c])
    out, _ = run_kernel(spec("adx", n=3), x, None)
    assert np.allclose(out["plus_di"][3:], 50.0)
    assert np.allclose(out["minus_di"][3:], 0.0)
    assert np.allclose(out["adx"][5:], 100.0)  # DX = 100 throughout


def test_adx_flat_series_is_nan_not_inf() -> None:
    out, state = run_kernel(spec("adx", n=3), kin([5.0] * 20), None)
    for k, v in out.items():
        assert np.isnan(v).all(), k
    assert all(math.isfinite(v) or v != v for v in state.values() if isinstance(v, float))
    # A flat stretch after a move: the smoothed range decays but is never exactly 0 -> finite.
    x = kin([5.0, 6.0, 7.0, 7.0, 7.0, 7.0, 7.0, 7.0])
    out2, _ = run_kernel(spec("adx", n=2), x, None)
    for v in out2.values():
        assert not np.isinf(v).any()


def test_adx_no_directional_movement_has_zero_dx() -> None:
    # Inside bars from the second bar on: no +DM and no -DM, a positive range -> DI 0, DX 0.
    h = [10.0, 9.9, 9.8, 9.7, 9.6, 9.5, 9.4, 9.3]
    low = [9.0, 9.1, 9.2, 9.25, 9.28, 9.3, 9.31, 9.32]
    out, _ = run_kernel(spec("adx", n=2), kin([9.5] * 8, high=h, low=low), None)
    assert (out["plus_di"][2:] == 0.0).all() and (out["minus_di"][2:] == 0.0).all()
    assert (out["adx"][3:] == 0.0).all()  # DX is 0, not NaN, so ADX is 0 from bar 2n


def test_supertrend_direction_flips_on_close_through_band() -> None:
    c = [10.0, 10, 10, 10, 20, 20, 20, 5, 5, 30]
    x = kin(c, high=[v + 1 for v in c], low=[v - 1 for v in c])
    out, _ = run_kernel(spec("supertrend", n=2, mult=1.0), x, None)
    assert same(out["direction"], [NAN, 1, 1, 1, 1, 1, 1, -1, -1, 1])
    want = [NAN, 8, 8, 8, 13.5, 15.75, 16.875, 14.5625, 10.78125, 14.109375]
    np.testing.assert_allclose(out["value"], want, rtol=0, atol=1e-12, equal_nan=True)


def test_supertrend_first_valid_is_n_minus_1_and_starts_up() -> None:
    out, _ = run_kernel(spec("supertrend", n=5), _walk(30), None)
    valid = np.flatnonzero(~np.isnan(out["value"]))
    assert valid[0] == 4
    assert out["direction"][4] == 1.0
    assert set(np.unique(out["direction"][valid])) <= {1.0, -1.0}


def test_keltner_is_ema_plus_minus_mult_atr() -> None:
    x = _walk(60)
    k, _ = run_kernel(spec("keltner", ema=8, atr=5, mult=1.5), x, None)
    e, _ = run_kernel(spec("ema", n=8), x, None)
    a, _ = run_kernel(spec("atr", n=5), x, None)
    assert np.array_equal(k["mid"][7:], e["value"][7:])
    np.testing.assert_allclose(k["upper"][7:] - k["mid"][7:], 1.5 * a["value"][7:], rtol=1e-12)
    np.testing.assert_allclose(k["mid"][7:] - k["lower"][7:], 1.5 * a["value"][7:], rtol=1e-12)
    assert np.isnan(k["mid"][:7]).all()


def test_keltner_null_until_both_components_valid() -> None:
    k, _ = run_kernel(spec("keltner", ema=3, atr=6), _walk(12), None)
    assert np.isnan(k["mid"][:5]).all()
    assert not np.isnan(k["mid"][5:]).any()


def test_ad_matches_hand_case() -> None:
    x = kin([11, 9, 10, 7], [10, 10, 5, 3], high=[12, 12, 11, 7], low=[8, 8, 9, 7])
    out, _ = run_kernel(spec("ad"), x, None)
    # CLV = 0.5, -0.5, 0, and 0 on the flat (high == low) bar.
    assert same(out["value"], [5.0, 0.0, 0.0, 0.0])
    assert same(out["restart"], [0, 0, 0, 0])


def test_ad_restarts_after_missing_volume_and_flags_it() -> None:
    x = kin(
        [3, 1, 2, 2, 3],
        [1, 2, 99, 4, 5],
        [False, False, True, False, False],
        high=[3] * 5,
        low=[1] * 5,
    )
    out, _ = run_kernel(spec("ad"), x, None)
    # CLV = 1, -1, (missing), 0, 1. The restart bar starts from 0 and adds its own 0 * 4.
    assert same(out["value"], [1, -1, NAN, 0, 5])
    assert same(out["restart"], [0, 0, 0, 1, 0])


def test_ad_missing_across_chunk_boundary_matches_one_shot() -> None:
    x = kin(
        [3, 1, 2, 2, 3],
        [1, 2, 99, 4, 5],
        [False, False, True, False, False],
        high=[3] * 5,
        low=[1] * 5,
    )
    whole, _ = run_kernel(spec("ad"), x, None)
    for cut in range(6):
        parts = _chunked(spec("ad"), x, [cut])
        for k in whole:
            assert whole[k].tobytes() == parts[k].tobytes()


@settings(max_examples=150, deadline=None)
@given(
    data=st.data(),
    m=st.integers(1, 90),
    n=st.integers(2, 8),
    ind=st.sampled_from(["adx", "supertrend", "keltner", "ad"]),
)
def test_recursive_group_chunked_equals_one_shot(
    data: st.DataObject, m: int, n: int, ind: str
) -> None:
    steps = data.draw(st.lists(st.floats(-8.0, 8.0), min_size=m, max_size=m))
    closes = (np.cumsum(steps) + 1000.0).tolist()  # big swings: bands are crossed often
    spread = data.draw(st.lists(st.floats(0.0, 5.0), min_size=m, max_size=m))
    vol = data.draw(st.lists(st.floats(0.0, 1e6), min_size=m, max_size=m))
    miss = data.draw(st.lists(st.booleans(), min_size=m, max_size=m))
    if ind == "adx":
        rs = spec("adx", n=n)
    elif ind == "supertrend":
        rs = spec("supertrend", n=n, mult=data.draw(st.sampled_from([0.1, 0.5, 1.0, 3.0])))
    elif ind == "keltner":
        rs = spec("keltner", ema=n + 1, atr=n, mult=1.5)
    else:
        rs = spec("ad")
    x = kin(
        closes,
        vol,
        miss,
        high=[c + s for c, s in zip(closes, spread, strict=True)],
        low=[c - s / 2 for c, s in zip(closes, spread, strict=True)],
    )
    # Cut points biased to land inside the ADX seed windows (n .. 2n) and anywhere else.
    cuts = data.draw(
        st.lists(st.one_of(st.integers(0, m), st.integers(n - 1, 2 * n + 1)), max_size=6)
    )
    whole, _ = run_kernel(rs, x, None)
    chunk = _chunked(rs, x, [min(c, m) for c in cuts])
    assert whole.keys() == chunk.keys()
    for k in whole:
        assert whole[k].tobytes() == chunk[k].tobytes()
        assert not np.isinf(whole[k]).any()


def test_supertrend_chunked_across_direction_flips() -> None:
    rng = np.random.default_rng(3)
    c = (100.0 + np.cumsum(rng.normal(0.0, 4.0, 200))).tolist()
    x = kin(c, high=[v + 1 for v in c], low=[v - 1 for v in c])
    rs = spec("supertrend", n=3, mult=0.5)
    whole, _ = run_kernel(rs, x, None)
    assert (np.diff(whole["direction"][2:]) != 0).sum() > 5  # it really flips
    for cuts in ([50], [3, 4, 5], list(range(2, 200, 7))):
        part = _chunked(rs, x, cuts)
        for k in whole:
            assert whole[k].tobytes() == part[k].tobytes()


def test_adx_matches_golden() -> None:
    _assert_golden("adx")


def test_supertrend_matches_golden() -> None:
    _assert_golden("supertrend")


def test_keltner_matches_golden() -> None:
    _assert_golden("keltner")


def test_ad_matches_golden() -> None:
    _assert_golden("ad")


# ---- Phase 2B group E: stochrsi (composed on the RSI recurrence) ----


def test_stochrsi_matches_golden() -> None:
    _assert_golden("stochrsi")


def test_stochrsi_hand_case_and_warmup() -> None:
    # rsi=2, stoch=2, k=1, d=1: RSI from bar 2, raw from bar 3. Rising bars give RSI 100.
    out, _ = run_kernel(
        spec("stochrsi", rsi=2, stoch=2, k=1, d=1), kin([1, 2, 3, 2, 3, 5, 4]), None
    )
    rsi_out, _ = run_kernel(spec("rsi", n=2), kin([1, 2, 3, 2, 3, 5, 4]), None)
    r = rsi_out["value"]
    assert np.isnan(out["k"][:3]).all()
    for i in range(3, 7):
        lo, hi = min(r[i - 1], r[i]), max(r[i - 1], r[i])
        want = 100.0 * (r[i] - lo) / (hi - lo) if hi > lo else NAN
        assert out["k"][i] == pytest.approx(want, nan_ok=True, abs=1e-12)
    assert same(out["k"], out["d"].tolist())  # k=1 and d=1: no smoothing


def test_stochrsi_flat_rsi_window_is_nan() -> None:
    # A constant-up run pins RSI at 100: max == min over the window, so raw is null (not 0, inf).
    out, _ = run_kernel(spec("stochrsi", rsi=3, stoch=3, k=2, d=2), kin(list(range(1, 15))), None)
    assert np.isnan(out["k"]).all() and np.isnan(out["d"]).all()
    # A flat price series has undefined RSI, so everything is null as well.
    flat, _ = run_kernel(spec("stochrsi", rsi=3, stoch=3, k=2, d=2), kin([5.0] * 12), None)
    assert np.isnan(flat["k"]).all()


def test_stochrsi_prefix_outputs_and_bounds() -> None:
    from quantora_engine.analysis.registry import REGISTRY, column_names

    rs = spec("stochrsi")
    assert rs.prefix == "stochrsi_14_14_3_3"
    assert column_names(rs) == ["stochrsi_14_14_3_3.k", "stochrsi_14_14_3_3.d"]
    d = REGISTRY["stochrsi"]
    assert (d.family, d.cluster, d.recursive, d.inputs) == (
        "momentum",
        "oscillator",
        True,
        ("close",),
    )
    assert [(p.name, p.min, p.max) for p in d.params] == [
        ("rsi", 2, 1000),
        ("stoch", 2, 1000),
        ("k", 1, 1000),
        ("d", 1, 1000),
    ]
    for bad in ({"rsi": 1}, {"stoch": 1}, {"k": 0}, {"d": 1001}):
        with pytest.raises(Exception):  # noqa: B017,PT011
            spec("stochrsi", **bad)


def test_stochrsi_state_roundtrips() -> None:
    x = kin([float(i) + (i % 4) for i in range(1, 60)])
    _, state = run_kernel(spec("stochrsi", rsi=5, stoch=4, k=3, d=2), x, None)
    assert encode_state(decode_state(encode_state(state))) == encode_state(state)


@settings(max_examples=150, deadline=None)
@given(
    data=st.data(),
    m=st.integers(1, 90),
    rsi_n=st.integers(2, 6),
    stoch_n=st.integers(2, 6),
    k=st.integers(1, 4),
    d=st.integers(1, 4),
)
def test_stochrsi_chunked_equals_one_shot(
    data: st.DataObject, m: int, rsi_n: int, stoch_n: int, k: int, d: int
) -> None:
    steps = data.draw(st.lists(st.floats(-5.0, 5.0), min_size=m, max_size=m))
    closes = (np.cumsum(steps) + 1000.0).tolist()
    rs = spec("stochrsi", rsi=rsi_n, stoch=stoch_n, k=k, d=d)
    x = kin(closes)
    cuts = data.draw(st.lists(st.integers(0, m), max_size=6))
    whole, _ = run_kernel(rs, x, None)
    chunk = _chunked(rs, x, cuts)
    assert whole.keys() == chunk.keys()
    for name in whole:
        assert whole[name].tobytes() == chunk[name].tobytes()
