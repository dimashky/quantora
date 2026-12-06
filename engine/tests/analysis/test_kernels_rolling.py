import numpy as np
import pytest
from hypothesis import given, settings
from hypothesis import strategies as st
from numpy.typing import NDArray

from quantora_engine.analysis.errors import BadParams
from quantora_engine.analysis.kernels import KERNELS, KernelInput, run_kernel
from quantora_engine.analysis.kernels.state import (
    anchor_keys,
    decode_state,
    encode_state,
    slot_keys,
)
from quantora_engine.analysis.registry import REGISTRY, ResolvedSpec, Spec, validate_specs
from tests.analysis.test_golden import _read

NAN = float("nan")


def spec(id_: str, **params: float) -> ResolvedSpec:
    return validate_specs([Spec(id=id_, params=dict(params))], tf="1D")[0]


def kin(
    close: list[float],
    volume: list[float] | None = None,
    missing: list[bool] | None = None,
) -> KernelInput:
    n = len(close)
    c = np.array(close, dtype=np.float64)
    vol = np.array(volume if volume is not None else [1.0] * n, dtype=np.float64)
    return KernelInput(
        ts=np.arange(n, dtype=np.int64) * 86_400_000,
        high=c.copy(),
        low=c.copy(),
        close=c,
        volume=vol,
        volume_missing=np.array(missing if missing is not None else [False] * n, dtype=np.bool_),
        anchor=np.zeros(n, dtype=np.int64),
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


def test_sma_hand_values() -> None:
    out, _ = run_kernel(spec("sma", n=3), kin([1, 2, 3, 4, 5, 6]), None)
    assert np.array_equal(out["value"], [NAN, NAN, 2, 3, 4, 5], equal_nan=True)


def test_bbands_population_stdev() -> None:
    out, _ = run_kernel(spec("bbands", n=8, k=2.0), kin([2, 4, 4, 4, 5, 5, 7, 9]), None)
    assert out["mid"][-1] == 5.0
    assert out["upper"][-1] == 9.0
    assert out["lower"][-1] == 1.0
    assert np.isnan(out["mid"][:7]).all()


def test_relvol_excludes_current_bar() -> None:
    out, _ = run_kernel(spec("relvol", n=3), kin([1] * 4, [10, 10, 10, 30]), None)
    assert out["value"][-1] == 3.0
    assert np.isnan(out["value"][:3]).all()


def test_relvol_missing_bar_is_null_and_excluded_from_later_means() -> None:
    # bar 3 is missing (its 99 must never be used); n=3
    x = kin(
        [1] * 8,
        [10, 20, 30, 99, 40, 50, 60, 70],
        [False, False, False, True, False, False, False, False],
    )
    v = run_kernel(spec("relvol", n=3), x, None)[0]["value"]
    assert np.isnan(v[:3]).all()
    assert np.isnan(v[3])  # own volume missing
    assert v[4] == 40 / 20.0  # previous 3 valid: 10, 20, 30
    assert v[5] == 50 / 30.0  # 20, 30, 40
    assert v[6] == 60 / 40.0  # 30, 40, 50
    assert v[7] == 70 / 50.0  # 40, 50, 60


def test_relvol_zero_mean_is_null() -> None:
    out, _ = run_kernel(spec("relvol", n=2), kin([1] * 3, [0, 0, 5]), None)
    assert np.isnan(out["value"][2])


def test_unregistered_kernel_not_implemented(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delitem(KERNELS, "ema")
    with pytest.raises(NotImplementedError):
        run_kernel(spec("ema"), kin([1, 2, 3]), None)


def test_state_roundtrip_exact() -> None:
    vals = [0.1 + 0.2, 1 / 3, -0.0, float("inf"), float("-inf")]
    raw = encode_state({"tail_close": vals, "n": 3, "flag": [True]})
    back = decode_state(raw)
    assert [v.hex() for v in back["tail_close"]] == [v.hex() for v in vals]
    assert str(back["tail_close"][2]) == "-0.0"
    assert back["tail_close"][3] == float("inf") and back["tail_close"][4] == float("-inf")
    assert back["n"] == 3 and back["flag"] == [True]
    assert encode_state(back) == raw
    assert (0.1 + 0.2).hex() in raw


def _chunked(rs: ResolvedSpec, x: KernelInput, cuts: list[int]) -> dict[str, NDArray[np.float64]]:
    bounds = [0, *sorted(set(cuts)), len(x.ts)]
    state = None
    parts: list[dict[str, NDArray[np.float64]]] = []
    for a, b in zip(bounds, bounds[1:], strict=False):
        out, state = run_kernel(rs, sl(x, a, b), state)
        state = decode_state(encode_state(state))  # through JSON, as the cache will
        parts.append(out)
    return {k: np.concatenate([p[k] for p in parts]) for k in parts[0]}


@settings(max_examples=120, deadline=None)
@given(
    data=st.data(),
    closes=st.lists(st.floats(0.01, 1e6, allow_nan=False), min_size=1, max_size=120),
    n=st.integers(2, 30),
    ind=st.sampled_from(["sma", "bbands", "relvol"]),
)
def test_rolling_chunked_equals_whole(
    data: st.DataObject, closes: list[float], n: int, ind: str
) -> None:
    m = len(closes)
    miss = data.draw(st.lists(st.booleans(), min_size=m, max_size=m))
    rs = spec(ind, n=n)
    x = kin(closes, closes, miss)
    cuts = data.draw(st.lists(st.integers(0, m), max_size=5))
    whole, _ = run_kernel(rs, x, None)
    chunk = _chunked(rs, x, cuts)
    assert whole.keys() == chunk.keys()
    for k in whole:
        assert whole[k].shape == (m,)
        assert np.array_equal(whole[k], chunk[k], equal_nan=True)
        assert whole[k].tobytes() == chunk[k].tobytes()


def _days(ms: list[int], cls: str) -> list[int]:
    return anchor_keys(np.array(ms, dtype=np.int64), cls).tolist()


def test_anchor_keys_crypto_utc_date() -> None:
    day = 20_000
    assert _days([day * 86_400_000, day * 86_400_000 + 86_399_999], "crypto") == [day, day]


def test_anchor_keys_equity_late_evening_post_market() -> None:
    # 2024-06-12 19:55 ET (post-market) = 2024-06-12 23:55 UTC; 20:30 ET = next UTC date
    base = np.datetime64("2024-06-12", "D").astype(np.int64)
    t1 = int(np.datetime64("2024-06-12T23:55", "ms").astype(np.int64))
    t2 = int(np.datetime64("2024-06-13T00:30", "ms").astype(np.int64))  # 20:30 ET still 12th
    t3 = int(np.datetime64("2024-06-13T04:30", "ms").astype(np.int64))  # 00:30 ET on 13th
    assert _days([t1, t2, t3], "equity") == [base, base, base + 1]
    assert _days([t1, t2], "etf") == [base, base]


def test_anchor_keys_equity_across_dst_change() -> None:
    # US spring-forward 2024-03-10: 09:30 ET is 14:30 UTC (EST) on the 8th, 13:30 UTC on the 10th
    d8 = int(np.datetime64("2024-03-08", "D").astype(np.int64))
    t8 = int(np.datetime64("2024-03-08T14:30", "ms").astype(np.int64))
    t8_late = int(np.datetime64("2024-03-09T00:30", "ms").astype(np.int64))  # 19:30 EST, the 8th
    t10 = int(np.datetime64("2024-03-10T13:30", "ms").astype(np.int64))
    t10_late = int(np.datetime64("2024-03-11T00:30", "ms").astype(np.int64))  # 20:30 EDT, the 10th
    assert _days([t8, t8_late, t10, t10_late], "equity") == [d8, d8, d8 + 2, d8 + 2]


def test_anchor_keys_unknown_asset_class() -> None:
    with pytest.raises(ValueError):
        anchor_keys(np.array([0], dtype=np.int64), "fx")


# ---- group A: stoch, willr, roc, cci -------------------------------------------------------


def khlc(high: list[float], low: list[float], close: list[float]) -> KernelInput:
    x = kin(close)
    return KernelInput(
        x.ts,
        np.array(high, dtype=np.float64),
        np.array(low, dtype=np.float64),
        x.close,
        x.volume,
        x.volume_missing,
        x.anchor,
        x.slot,
        x.periods_per_year,
    )


def _golden_input() -> KernelInput:
    d = _read("golden_input.csv")
    return KernelInput(
        ts=d["ts"].astype(np.int64),
        high=d["high"],
        low=d["low"],
        close=d["close"],
        volume=d["volume"],
        volume_missing=d["volume_missing"].astype(np.bool_),
        anchor=d["anchor"].astype(np.int64),
        slot=slot_keys(d["ts"].astype(np.int64), "crypto"),
        periods_per_year=252.0,
    )


def _assert_golden(indicator: str) -> None:
    want_all = _read("golden_expected.csv")
    rs = validate_specs([Spec(id=indicator)], tf="30m")[0]
    out, _ = run_kernel(rs, _golden_input(), None)
    assert out
    for name, got in out.items():
        want = want_all[f"{indicator}.{name}"]
        assert np.isfinite(want).sum() > 300, f"{indicator}.{name} golden is mostly empty"
        assert np.array_equal(np.isnan(got), np.isnan(want)), f"{indicator}.{name} null pattern"
        np.testing.assert_allclose(got, want, rtol=1e-12, atol=1e-12, equal_nan=True)


def test_stoch_matches_golden() -> None:
    _assert_golden("stoch")


def test_willr_matches_golden() -> None:
    _assert_golden("willr")


def test_cci_matches_golden() -> None:
    _assert_golden("cci")


def test_stoch_hand_values_and_warmup() -> None:
    # n=2, k=2, d=2: raw valid from bar 1, %K from bar 2, %D from bar 3 (n+k+d-3 = 3 -> index 3)
    h = [10.0, 12.0, 14.0, 13.0, 15.0]
    low = [8.0, 9.0, 10.0, 10.0, 11.0]
    c = [9.0, 11.0, 13.0, 11.0, 14.0]
    out, _ = run_kernel(spec("stoch", n=2, k=2, d=2), khlc(h, low, c), None)
    raw1 = 100 * (11 - 8) / (12 - 8)  # 75
    raw2 = 100 * (13 - 9) / (14 - 9)  # 80
    raw3 = 100 * (11 - 10) / (14 - 10)  # 25
    raw4 = 100 * (14 - 10) / (15 - 10)  # 80
    k2, k3, k4 = (raw1 + raw2) / 2, (raw2 + raw3) / 2, (raw3 + raw4) / 2
    assert np.array_equal(out["k"], [NAN, NAN, k2, k3, k4], equal_nan=True)
    assert np.array_equal(out["d"], [NAN, NAN, NAN, (k2 + k3) / 2, (k3 + k4) / 2], equal_nan=True)


def test_stoch_flat_window_is_nan() -> None:
    # bars 1-3 are flat (HH == LL): raw undefined there, and it poisons the smoothing windows
    h = [10.0, 10.0, 10.0, 10.0, 12.0, 13.0, 14.0]
    low = [8.0, 10.0, 10.0, 10.0, 9.0, 10.0, 11.0]
    c = [9.0, 10.0, 10.0, 10.0, 11.0, 12.0, 13.0]
    out, _ = run_kernel(spec("stoch", n=2, k=1, d=1), khlc(h, low, c), None)
    assert np.isnan(out["k"][2:4]).all()  # windows [1,2] and [2,3] have HH == LL == 10
    assert not np.isnan(out["k"][1])  # [0,1]: HH 10, LL 8
    assert np.isfinite(out["k"][4:]).all()
    assert np.array_equal(out["k"], out["d"], equal_nan=True)  # k = d = 1 is a pass-through
    assert not np.isinf(out["k"]).any()


def test_willr_hand_values() -> None:
    out, _ = run_kernel(spec("willr", n=2), khlc([10, 12, 14], [8, 9, 10], [9, 11, 13]), None)
    want = [NAN, -100 * (12 - 11) / (12 - 8), -100 * (14 - 13) / (14 - 9)]
    assert np.array_equal(out["value"], want, equal_nan=True)


def test_willr_flat_window_is_nan() -> None:
    out, _ = run_kernel(spec("willr", n=2), khlc([5, 5, 6], [5, 5, 4], [5, 5, 5]), None)
    assert np.isnan(out["value"][:2]).all()  # warm-up, then HH == LL == 5
    assert out["value"][2] == -50.0


def test_roc_matches_hand_case() -> None:
    out, _ = run_kernel(spec("roc", n=2), kin([10, 11, 12]), None)
    assert np.isnan(out["value"][:2]).all()
    assert out["value"][2] == pytest.approx(20.0, rel=1e-12)  # 100 * (12 / 10 - 1) in floats


def test_roc_zero_base_is_nan() -> None:
    out, _ = run_kernel(spec("roc", n=2), kin([0, 1, 2]), None)
    assert np.isnan(out["value"]).all()


def test_cci_hand_value() -> None:
    # n=4, high=low=close so TP = close: window 1,2,3,6 -> mean 3, MAD (2+1+0+3)/4 = 1.5
    out, _ = run_kernel(spec("cci", n=4), kin([1, 2, 3, 6]), None)
    assert np.isnan(out["value"][:3]).all()
    assert out["value"][3] == (6 - 3) / (0.015 * 1.5)


def test_cci_zero_deviation_is_nan() -> None:
    out, _ = run_kernel(spec("cci", n=3), kin([0.1, 0.1, 0.1, 0.1, 0.3]), None)
    assert np.isnan(out["value"][:4]).all()
    assert np.isfinite(out["value"][4])


GROUP_A = ["stoch", "willr", "roc", "cci"]


@settings(max_examples=150, deadline=None)
@given(
    data=st.data(),
    m=st.integers(1, 100),
    n=st.integers(2, 12),
    k=st.integers(1, 6),
    d=st.integers(1, 6),
    ind=st.sampled_from(GROUP_A),
    flat=st.booleans(),
)
def test_rolling_group_a_chunked_equals_one_shot(
    data: st.DataObject, m: int, n: int, k: int, d: int, ind: str, flat: bool
) -> None:
    close = data.draw(st.lists(st.floats(0.01, 1e4, allow_nan=False), min_size=m, max_size=m))
    up = data.draw(st.lists(st.floats(0.0, 50.0), min_size=m, max_size=m))
    dn = data.draw(st.lists(st.floats(0.0, 50.0), min_size=m, max_size=m))
    if flat:  # long flat stretches exercise the undefined (NaN) path across chunk edges
        up = [0.0] * m
        dn = [0.0] * m
        close = [close[0]] * (m // 2) + close[m // 2 :]
    hi = [c + u for c, u in zip(close, up, strict=True)]
    lo = [c - v * 0.0001 for c, v in zip(close, dn, strict=True)]
    params: dict[str, float] = {"stoch": {"n": n, "k": k, "d": d}}.get(ind, {"n": n})  # type: ignore[assignment]
    rs = spec(ind, **params)
    x = khlc(hi, lo, close)
    cuts = data.draw(st.lists(st.integers(0, m), max_size=6))
    whole, _ = run_kernel(rs, x, None)
    chunk = _chunked(rs, x, cuts)
    assert whole.keys() == chunk.keys()
    for name in whole:
        assert whole[name].shape == (m,)
        assert np.array_equal(whole[name], chunk[name], equal_nan=True)
        assert whole[name].tobytes() == chunk[name].tobytes()


def test_group_a_state_is_bounded_by_lookback() -> None:
    x = khlc(*([list(np.linspace(1, 50, 80))] * 3))
    _, st_ = run_kernel(spec("stoch", n=5, k=3, d=4), x, None)
    assert len(st_["tail_close"]) == 4  # n-1
    assert len(st_["tail_raw"]) == 2  # k-1
    assert len(st_["tail_k"]) == 3  # d-1
    _, st2 = run_kernel(spec("roc", n=7), x, None)
    assert len(st2["tail_close"]) == 7


def test_group_a_registry() -> None:
    for id_, outs, inputs in (
        ("stoch", ("k", "d"), ("high", "low", "close")),
        ("willr", ("value",), ("high", "low", "close")),
        ("roc", ("value",), ("close",)),
        ("cci", ("value",), ("high", "low", "close")),
    ):
        d = REGISTRY[id_]
        assert (d.family, d.cluster, d.recursive) == ("momentum", "oscillator", False)
        assert d.inputs == inputs
        assert tuple(o.name for o in d.outputs) == outs
        assert not d.needs_volume and not d.intraday_only
    assert spec("stoch").key == "stoch(d=3,k=3,n=14)"
    assert spec("stoch").prefix == "stoch_14_3_3"
    assert spec("willr").prefix == "willr_14"
    assert spec("roc").prefix == "roc_12"
    assert spec("cci").prefix == "cci_20"
    assert spec("stoch", k=1, d=1000).params["d"] == 1000
    for bad in ({"n": 1}, {"n": 1001}, {"k": 0}, {"d": 1001}, {"k": 2.5}):
        with pytest.raises(Exception):  # noqa: B017,PT011 - BadParams
            spec("stoch", **bad)
    for id_ in ("willr", "roc", "cci"):
        for n in (1, 1001):
            with pytest.raises(Exception):  # noqa: B017,PT011
                spec(id_, n=n)


def khlcv(
    high: list[float],
    low: list[float],
    close: list[float],
    volume: list[float],
    missing: list[bool] | None = None,
) -> KernelInput:
    x = khlc(high, low, close)
    return KernelInput(
        x.ts,
        x.high,
        x.low,
        x.close,
        np.array(volume, dtype=np.float64),
        np.array(missing if missing is not None else [False] * len(close), dtype=np.bool_),
        x.anchor,
        x.slot,
        x.periods_per_year,
    )


def test_cmf_matches_golden() -> None:
    _assert_golden("cmf")


def test_mfi_matches_golden() -> None:
    _assert_golden("mfi")


def test_hv_matches_golden() -> None:
    _assert_golden("hv")


def test_cmf_hand_values_and_flat_bar_clv_is_zero() -> None:
    # CLV: 0, +1, -1 (as H-L = 2 each); a flat bar (H = L) counts as CLV 0.
    x = khlcv([10, 10, 10, 5], [8, 8, 8, 5], [9, 10, 8, 5], [100, 200, 100, 100])
    out, _ = run_kernel(spec("cmf", n=2), x, None)
    np.testing.assert_allclose(
        out["value"], [NAN, 200 / 300, 100 / 300, -100 / 200], rtol=1e-14, equal_nan=True
    )


def test_cmf_zero_volume_sum_is_nan() -> None:
    x = khlcv([10, 10, 10], [8, 8, 8], [9, 10, 8], [0, 0, 5])  # genuine zero volume, not missing
    out, _ = run_kernel(spec("cmf", n=2), x, None)
    assert np.isnan(out["value"][1])
    assert out["value"][2] == pytest.approx(-1.0)


def test_cmf_null_while_window_has_missing_volume() -> None:
    m = 10
    c = [10.0 + i for i in range(m)]
    miss = [i == 4 for i in range(m)]
    x = khlcv(
        [v + 1 for v in c], [v - 1 for v in c], c, [0.0 if i == 4 else 50.0 for i in range(m)], miss
    )
    out, _ = run_kernel(spec("cmf", n=3), x, None)
    v = out["value"]
    assert np.isnan(v[:2]).all()
    assert np.isfinite(v[2]) and np.isfinite(v[3])
    assert np.isnan(v[4:7]).all()  # the windows holding bar 4
    assert np.isfinite(v[7:]).all()


def test_mfi_hand_values() -> None:
    # n=2 uses 3 bars: typical price (h = l = c) 10, 11, 10, 12 with volumes 1..4.
    c = [10.0, 11.0, 10.0, 12.0]
    x = khlcv(c, c, c, [1.0, 2.0, 3.0, 4.0])
    out, _ = run_kernel(spec("mfi", n=2), x, None)
    want = [NAN, NAN, 100 - 100 / (1 + 22 / 30), 100 - 100 / (1 + 48 / 30)]
    np.testing.assert_allclose(out["value"], want, rtol=1e-13, equal_nan=True)


def test_mfi_all_gains_is_100() -> None:
    c = [10.0 + i for i in range(8)]
    out, _ = run_kernel(spec("mfi", n=3), khlcv(c, c, c, [5.0] * 8), None)
    assert np.isnan(out["value"][:3]).all()
    assert (out["value"][3:] == 100.0).all()


def test_mfi_flat_window_and_all_losses() -> None:
    flat = [10.0] * 6
    out, _ = run_kernel(spec("mfi", n=3), khlcv(flat, flat, flat, [5.0] * 6), None)
    assert np.isnan(out["value"]).all()  # no flow either way: undefined
    c = [20.0 - i for i in range(6)]
    out, _ = run_kernel(spec("mfi", n=3), khlcv(c, c, c, [5.0] * 6), None)
    assert (out["value"][3:] == 0.0).all()


def test_mfi_null_while_window_has_missing_volume() -> None:
    m = 14
    c = [10.0 + (i % 4) for i in range(m)]
    miss = [i == 6 for i in range(m)]
    x = khlcv(c, c, c, [0.0 if i == 6 else 5.0 for i in range(m)], miss)
    out, _ = run_kernel(spec("mfi", n=3), x, None)
    v = out["value"]
    assert np.isfinite(v[5])
    assert np.isnan(v[6:10]).all()  # windows of n+1 = 4 bars holding bar 6
    assert np.isfinite(v[10:]).all()


def test_hv_hand_value_annualised_by_periods_per_year() -> None:
    c = [100.0, 110.0, 99.0, 104.0]
    r = np.diff(np.log(c))
    out, _ = run_kernel(spec("hv", n=3), kin(c), None)
    assert np.isnan(out["value"][:3]).all()
    assert out["value"][3] == pytest.approx(np.std(r, ddof=1) * np.sqrt(252.0) * 100.0, rel=1e-13)
    x2 = KernelInput(**{**kin(c).__dict__, "periods_per_year": 365.0 * 1440})
    out2, _ = run_kernel(spec("hv", n=3), x2, None)
    assert out2["value"][3] / out["value"][3] == pytest.approx(np.sqrt(1440 * 365 / 252.0))


def test_hv_constant_series_is_zero_not_nan() -> None:
    out, _ = run_kernel(spec("hv", n=4), kin([50.0] * 9), None)
    assert np.isnan(out["value"][:4]).all()
    assert (out["value"][4:] == 0.0).all()


def test_window_straddling_chunk_boundary_matches_one_shot() -> None:
    rng = np.random.default_rng(7)
    m = 90
    close = list(100.0 * np.exp(np.cumsum(rng.normal(0, 0.01, m))))
    hi = [v * 1.01 for v in close]
    lo = [v * 0.99 for v in close]
    vol = list(rng.uniform(1, 100, m))
    miss = [i in (33, 61) for i in range(m)]
    x = khlcv(hi, lo, close, vol, miss)
    for ind, n in (("cmf", 10), ("mfi", 10), ("hv", 10)):
        rs = spec(ind, n=n)
        whole, _ = run_kernel(rs, x, None)
        for cuts in ([33], [30, 31, 32], [5, 60, 61, 62], list(range(1, m))):
            chunk = _chunked(rs, x, cuts)
            assert whole["value"].tobytes() == chunk["value"].tobytes(), (ind, cuts)


GROUP_B = ["cmf", "mfi", "hv"]


@settings(max_examples=150, deadline=None)
@given(
    data=st.data(),
    m=st.integers(1, 100),
    n=st.integers(2, 12),
    ind=st.sampled_from(GROUP_B),
    flat=st.booleans(),
)
def test_rolling_group_b_chunked_equals_one_shot(
    data: st.DataObject, m: int, n: int, ind: str, flat: bool
) -> None:
    close = data.draw(st.lists(st.floats(0.01, 1e4, allow_nan=False), min_size=m, max_size=m))
    up = data.draw(st.lists(st.floats(0.0, 50.0), min_size=m, max_size=m))
    dn = data.draw(st.lists(st.floats(0.0, 50.0), min_size=m, max_size=m))
    vol = data.draw(st.lists(st.floats(0.0, 1e6), min_size=m, max_size=m))
    miss = data.draw(st.lists(st.booleans(), min_size=m, max_size=m))
    if flat:
        up, dn = [0.0] * m, [0.0] * m
        close = [close[0]] * (m // 2) + close[m // 2 :]
    hi = [c + u for c, u in zip(close, up, strict=True)]
    lo = [c - v * 0.0001 for c, v in zip(close, dn, strict=True)]
    vol = [0.0 if mi else v for v, mi in zip(vol, miss, strict=True)]
    rs = spec(ind, n=n)
    x = khlcv(hi, lo, close, vol, miss)
    cuts = data.draw(st.lists(st.integers(0, m), max_size=6))
    whole, _ = run_kernel(rs, x, None)
    chunk = _chunked(rs, x, cuts)
    assert whole.keys() == chunk.keys()
    for name in whole:
        assert whole[name].shape == (m,)
        assert whole[name].tobytes() == chunk[name].tobytes()


def test_group_b_registry() -> None:
    for id_, family, cluster, vol in (
        ("cmf", "volume", "volume_flow", True),
        ("mfi", "volume", "volume_flow", True),
        ("hv", "volatility", "volatility_band", False),
    ):
        d = REGISTRY[id_]
        assert (d.family, d.cluster, d.needs_volume) == (family, cluster, vol)
        assert not d.recursive and not d.intraday_only
        assert tuple(o.name for o in d.outputs) == ("value",)
    assert REGISTRY["cmf"].inputs == ("high", "low", "close", "volume")
    assert REGISTRY["mfi"].inputs == ("high", "low", "close", "volume")
    assert REGISTRY["hv"].inputs == ("close",)
    assert spec("cmf").prefix == "cmf_20" and spec("mfi").prefix == "mfi_14"
    assert spec("hv").prefix == "hv_20"
    for id_ in GROUP_B:
        for n in (1, 1001):
            with pytest.raises(Exception):  # noqa: B017,PT011
                spec(id_, n=n)


# ---- Phase 2B group E: ichimoku ----


def _hlc(m: int, seed: int = 11) -> KernelInput:
    rng = np.random.default_rng(seed)
    c = 100.0 + np.cumsum(rng.normal(0.0, 1.0, m))
    h = c + rng.uniform(0.0, 2.0, m)
    lo = c - rng.uniform(0.0, 2.0, m)
    return khlc(h.tolist(), lo.tolist(), c.tolist())


def test_ichimoku_matches_golden() -> None:
    _assert_golden("ichimoku")


def test_ichimoku_short_series_first_valid_bars() -> None:
    x = _hlc(60)
    out, _ = run_kernel(spec("ichimoku"), x, None)
    first = {k: int(np.argmax(~np.isnan(v))) for k, v in out.items()}
    assert first == {"tenkan": 8, "kijun": 25, "senkou_a": 25, "senkou_b": 51, "chikou": 0}
    for k, v in out.items():
        assert np.isnan(v[: first[k]]).all() and not np.isnan(v[first[k] :]).any(), k
    # fewer bars than any window: no error, only chikou is valid
    short, _ = run_kernel(spec("ichimoku"), _hlc(5), None)
    assert not np.isnan(short["chikou"]).any()
    assert all(np.isnan(short[k]).all() for k in ("tenkan", "kijun", "senkou_a", "senkou_b"))
    empty, st_ = run_kernel(spec("ichimoku"), _hlc(0), None)
    assert all(len(v) == 0 for v in empty.values())
    assert st_ is not None


def test_ichimoku_senkou_values_are_unshifted() -> None:
    x = _hlc(70)
    out, _ = run_kernel(spec("ichimoku", tenkan=3, kijun=5, senkou_b=8), x, None)
    i = 30
    hh = lambda n: x.high[i - n + 1 : i + 1].max()  # noqa: E731
    ll = lambda n: x.low[i - n + 1 : i + 1].min()  # noqa: E731
    tenkan, kijun = (hh(3) + ll(3)) / 2, (hh(5) + ll(5)) / 2
    assert out["tenkan"][i] == tenkan and out["kijun"][i] == kijun
    assert out["senkou_a"][i] == (tenkan + kijun) / 2  # same bar, not 26 bars ahead
    assert out["senkou_b"][i] == (hh(8) + ll(8)) / 2
    assert np.array_equal(out["chikou"], x.close)  # same bar, not 26 bars back


def test_ichimoku_prefix_registry_and_bounds() -> None:
    from quantora_engine.analysis.registry import column_names

    rs = spec("ichimoku")
    assert rs.prefix == "ichimoku_9_26_52"
    assert column_names(rs) == [
        f"ichimoku_9_26_52.{n}" for n in ("tenkan", "kijun", "senkou_a", "senkou_b", "chikou")
    ]
    d = REGISTRY["ichimoku"]
    assert (d.family, d.cluster, d.recursive, d.needs_volume) == (
        "trend",
        "trend_following",
        False,
        False,
    )
    assert d.inputs == ("high", "low", "close")
    assert [p.name for p in d.params] == ["tenkan", "kijun", "senkou_b"]  # no displacement param
    for bad in ({"tenkan": 1}, {"kijun": 1001}, {"senkou_b": 1.5}):
        with pytest.raises(Exception):  # noqa: B017,PT011
            spec("ichimoku", **bad)


def test_composed_group_chunked_equals_one_shot_ichimoku_windows() -> None:
    x = _hlc(130)
    rs = spec("ichimoku", tenkan=4, kijun=9, senkou_b=17)
    whole, _ = run_kernel(rs, x, None)
    for cuts in ([3], [8, 9, 10], [16, 17, 18, 60], list(range(1, 130))):
        part = _chunked(rs, x, cuts)
        for k in whole:
            assert whole[k].tobytes() == part[k].tobytes(), (k, cuts)


@settings(max_examples=150, deadline=None)
@given(
    data=st.data(),
    m=st.integers(0, 100),
    t=st.integers(2, 5),
    kj=st.integers(2, 9),
    sb=st.integers(2, 14),
)
def test_composed_group_chunked_equals_one_shot(
    data: st.DataObject, m: int, t: int, kj: int, sb: int
) -> None:
    steps = data.draw(st.lists(st.floats(-5.0, 5.0), min_size=m, max_size=m))
    spread = data.draw(st.lists(st.floats(0.0, 5.0), min_size=m, max_size=m))
    c = (np.cumsum(steps) + 1000.0).tolist()
    x = khlc(
        [v + s for v, s in zip(c, spread, strict=True)],
        [v - s for v, s in zip(c, spread, strict=True)],
        c,
    )
    rs = spec("ichimoku", tenkan=t, kijun=kj, senkou_b=sb)
    cuts = data.draw(st.lists(st.integers(0, m), max_size=6))
    whole, _ = run_kernel(rs, x, None)
    chunk = _chunked(rs, x, cuts)
    assert whole.keys() == chunk.keys()
    for name in whole:
        assert whole[name].shape == (m,)
        assert whole[name].tobytes() == chunk[name].tobytes()


# ---- Phase 2C: relvol_tod and the slot key ----


def _ms(stamp: str) -> int:
    return int(np.datetime64(stamp, "ms").astype(np.int64))


def test_slot_keys_equity_uses_new_york_time() -> None:
    summer = _ms("2024-07-01T13:30")  # 09:30 EDT
    winter = _ms("2024-01-02T14:30")  # 09:30 EST
    got = slot_keys(np.array([summer, winter], dtype=np.int64), "equity")
    assert got.tolist() == [570, 570]
    assert slot_keys(np.array([summer], dtype=np.int64), "etf").tolist() == [570]
    assert got.dtype == np.int64


def test_slot_keys_crypto_is_utc_minute() -> None:
    got = slot_keys(np.array([_ms("2024-01-02T13:30"), _ms("2024-07-01T00:00")]), "crypto")
    assert got.tolist() == [13 * 60 + 30, 0]
    with pytest.raises(ValueError):
        slot_keys(np.array([0], dtype=np.int64), "fx")


def ispec(id_: str, **params: float) -> ResolvedSpec:
    return validate_specs([Spec(id=id_, params=dict(params))], tf="30m")[0]


def kslot(slots: list[int], volume: list[float], missing: list[bool] | None = None) -> KernelInput:
    x = kin([1.0] * len(slots), volume, missing)
    return KernelInput(
        x.ts, x.high, x.low, x.close, x.volume, x.volume_missing, x.anchor,
        np.array(slots, dtype=np.int64), x.periods_per_year,
    )  # fmt: skip


def test_relvol_tod_hand_case() -> None:
    x = kslot([570, 600, 570, 601, 570, 602], [10, 5, 20, 5, 30, 5])
    out, _ = run_kernel(ispec("relvol_tod", n=2), x, None)
    v = out["value"]
    assert v[4] == 30 / 15.0
    assert np.isnan(v[[0, 1, 2, 3, 5]]).all()


def test_relvol_tod_skips_missing_volume_bars() -> None:
    x = kslot([5, 5, 5, 5], [10, 99, 20, 30], [False, True, False, False])
    v = run_kernel(ispec("relvol_tod", n=2), x, None)[0]["value"]
    assert np.isnan(v[:3]).all()  # own volume missing, then only one earlier volume
    assert v[3] == 30 / 15.0  # the 99 never entered the slot history


def test_relvol_tod_zero_mean_is_nan() -> None:
    out, _ = run_kernel(ispec("relvol_tod", n=2), kslot([7, 7, 7], [0, 0, 5]), None)
    assert np.isnan(out["value"][2])


@settings(max_examples=120, deadline=None)
@given(
    data=st.data(),
    m=st.integers(1, 90),
    n=st.integers(2, 6),
    nslots=st.integers(1, 5),
)
def test_relvol_tod_chunked_equals_one_shot(
    data: st.DataObject, m: int, n: int, nslots: int
) -> None:
    slots = data.draw(st.lists(st.integers(0, nslots - 1), min_size=m, max_size=m))
    vol = data.draw(st.lists(st.floats(0.0, 1e6), min_size=m, max_size=m))
    miss = data.draw(st.lists(st.booleans(), min_size=m, max_size=m))
    x = kslot(slots, vol, miss)
    rs = ispec("relvol_tod", n=n)
    cuts = data.draw(st.lists(st.integers(0, m), max_size=6))
    whole, _ = run_kernel(rs, x, None)
    chunk = _chunked(rs, x, cuts)
    assert whole["value"].tobytes() == chunk["value"].tobytes()


def test_relvol_tod_state_keeps_n_volumes_per_slot() -> None:
    x = kslot([1, 2] * 6, [float(i) for i in range(12)])
    _, st_ = run_kernel(ispec("relvol_tod", n=3), x, None)
    assert set(st_["slots"]) == {"1", "2"}
    assert all(len(v) == 3 for v in st_["slots"].values())


def test_relvol_tod_rejected_on_daily() -> None:
    with pytest.raises(BadParams, match="cannot be calculated on 1D bars") as e:
        validate_specs([Spec(id="relvol_tod")], tf="1D")
    assert "needs intraday bars" in str(e.value.hint)
    assert validate_specs([Spec(id="relvol_tod")], tf="30m")[0].prefix == "relvol_tod_20"


def test_relvol_tod_registry() -> None:
    d = REGISTRY["relvol_tod"]
    assert (d.family, d.cluster, d.inputs) == ("volume", "volume_flow", ("volume",))
    assert d.needs_volume and d.intraday_only and not d.recursive
    assert tuple(o.name for o in d.outputs) == ("value",)
    for n in (1, 251):
        with pytest.raises(Exception):  # noqa: B017,PT011
            validate_specs([Spec(id="relvol_tod", params={"n": n})], tf="30m")


# ---- Phase 2C: pv_flow and breakout ----


def _pv_ref(close: list[float], vol: list[float], miss: list[bool], n: int) -> NDArray[np.float64]:
    """Independent loop reference: returns an (m, 2) array of flow and div."""
    m = len(close)
    out = np.full((m, 2), np.nan)
    for i in range(m):
        if miss[i]:
            continue
        ok = [j for j in range(1, i + 1) if not miss[j]][-n:]
        if len(ok) < n:
            continue
        total = sum(vol[j] for j in ok)
        if total <= 0:
            continue
        sgn = [np.sign(close[j] - close[j - 1]) * vol[j] for j in ok]
        flow = sum(sgn) / total
        change = close[i] - close[ok[0] - 1]
        out[i, 0] = flow
        out[i, 1] = 1.0 if change > 0 and flow <= 0 else -1.0 if change < 0 and flow >= 0 else 0.0
    return out


def test_pv_flow_hand_case() -> None:
    x = kin([10, 11, 10, 12], [100, 200, 100, 300])
    out, _ = run_kernel(spec("pv_flow", n=3), x, None)
    assert np.isnan(out["flow"][:3]).all()
    assert out["flow"][3] == 400 / 600
    assert out["div"][3] == 0.0
    assert np.isnan(out["div"][:3]).all()


def test_pv_flow_divergence_flags() -> None:
    # price up over the window (10 -> 11) yet selling volume dominates: bearish divergence
    up = kin([10, 12, 9, 11], [100, 10, 500, 50])  # signed 10, -500, 50
    o1, _ = run_kernel(spec("pv_flow", n=3), up, None)
    assert o1["flow"][3] < 0 and o1["div"][3] == 1.0
    # price down (10 -> 9) yet buying volume dominates: -1
    dn = kin([10, 8, 12, 9], [100, 10, 500, 50])  # signed -10, 500, -50
    o2, _ = run_kernel(spec("pv_flow", n=3), dn, None)
    assert o2["flow"][3] > 0 and o2["div"][3] == -1.0


def test_pv_flow_missing_volume_not_in_window() -> None:
    x = kin(
        [10, 11, 12, 13, 12, 14],
        [100, 100, 777, 100, 100, 100],
        [False, False, True, False, False, False],
    )
    out, _ = run_kernel(spec("pv_flow", n=3), x, None)
    assert np.isnan(out["flow"][:4]).all() and np.isnan(out["div"][2])
    # valid bars 1, 3, 4, 5 -> window at bar 4: bars 1, 3, 4 (777 never used)
    assert np.isnan(out["flow"][3])  # only two usable bars so far
    assert out["flow"][4] == (100 + 100 - 100) / 300
    assert out["flow"][5] == (100 - 100 + 100) / 300


def test_pv_flow_zero_volume_sum_is_nan() -> None:
    out, _ = run_kernel(spec("pv_flow", n=2), kin([1, 2, 3, 4], [0, 0, 0, 0]), None)
    assert np.isnan(out["flow"]).all() and np.isnan(out["div"]).all()


def test_pv_flow_matches_independent_reference() -> None:
    rng = np.random.default_rng(5)
    m = 80
    close = (50 + np.cumsum(rng.integers(-2, 3, m))).astype(float).tolist()
    vol = rng.integers(0, 100, m).astype(float).tolist()
    miss = (rng.random(m) < 0.15).tolist()
    x = kin(close, vol, miss)
    out, _ = run_kernel(spec("pv_flow", n=5), x, None)
    ref = _pv_ref(close, vol, miss, 5)
    np.testing.assert_allclose(out["flow"], ref[:, 0], equal_nan=True, rtol=1e-12)
    assert np.array_equal(out["div"], ref[:, 1], equal_nan=True)


def _bo_ref(
    hi: list[float], lo: list[float], cl: list[float], vol: list[float], miss: list[bool],
    n: int, rv: int,
) -> NDArray[np.float64]:  # fmt: skip
    m = len(cl)
    out = np.full((m, 2), np.nan)
    for i in range(m):
        if i < n:
            continue
        d = 1.0 if cl[i] > max(hi[i - n : i]) else -1.0 if cl[i] < min(lo[i - n : i]) else 0.0
        out[i, 1] = d
        prior = [vol[j] for j in range(i) if not miss[j]][-rv:]
        if d != 0.0 and not miss[i] and len(prior) >= rv and sum(prior) != 0:
            out[i, 0] = vol[i] / (sum(prior) / rv)
    return out


def test_breakout_up_down_and_equality() -> None:
    x = khlcv(
        [10, 11, 12, 12, 13, 12, 12],
        [9, 9, 9, 9, 9, 8, 7],
        [10, 10, 11, 12, 13, 8.5, 6.5],
        [1.0] * 7,
    )
    out, _ = run_kernel(spec("breakout", n=3, rv=2), x, None)
    d = out["dir"]
    assert np.isnan(d[:3]).all()
    assert d[3] == 0.0  # close 12 equals the prior high 12: not a breakout
    assert d[4] == 1.0  # 13 > 12
    assert d[5] == -1.0  # 8.5 < 9, the lowest low of bars 2..4
    assert d[6] == -1.0  # 6.5 < 8, the lowest low of bars 3..5


def test_breakout_down_direction() -> None:
    x = khlcv([10, 10, 10, 10], [9, 9, 9, 9], [9.5, 9.5, 9.5, 8.9], [1.0] * 4)
    d = run_kernel(spec("breakout", n=3, rv=2), x, None)[0]["dir"]
    assert d[3] == -1.0
    eq = khlcv([10, 10, 10, 10], [9, 9, 9, 9], [9.5, 9.5, 9.5, 9.0], [1.0] * 4)
    assert run_kernel(spec("breakout", n=3, rv=2), eq, None)[0]["dir"][3] == 0.0


def test_breakout_first_n_bars_null() -> None:
    x = khlcv([5.0] * 6, [1.0] * 6, [3, 3, 3, 3, 3, 9], [1.0] * 6)
    out, _ = run_kernel(spec("breakout", n=4, rv=2), x, None)
    assert np.isnan(out["dir"][:4]).all() and np.isnan(out["value"][:4]).all()
    assert out["dir"][4] == 0.0


def test_breakout_value_is_relative_volume_only_on_breakouts() -> None:
    hi = [10.0, 10, 10, 10, 20, 10]
    lo = [9.0] * 6
    cl = [9.5, 9.5, 9.5, 9.5, 15, 9.5]
    out, _ = run_kernel(
        spec("breakout", n=3, rv=2), khlcv(hi, lo, cl, [10, 20, 30, 40, 90, 50]), None
    )
    assert out["dir"][4] == 1.0
    assert out["value"][4] == 90 / 35.0  # previous two volumes: 30, 40
    assert np.isnan(out["value"][[0, 1, 2, 3, 5]]).all()


def test_breakout_current_bar_excluded_from_window() -> None:
    # the bar's own high would block a breakout if it were inside its window
    x = khlcv([10, 10, 10, 50], [9, 9, 9, 9], [9.5, 9.5, 9.5, 20], [1.0] * 4)
    assert run_kernel(spec("breakout", n=3, rv=2), x, None)[0]["dir"][3] == 1.0


def test_breakout_missing_volume_bar_has_direction_but_no_value() -> None:
    x = khlcv(
        [10, 10, 10, 50],
        [9, 9, 9, 9],
        [9.5, 9.5, 9.5, 20],
        [1, 1, 1, 99],
        [False, False, False, True],
    )
    out, _ = run_kernel(spec("breakout", n=3, rv=2), x, None)
    assert out["dir"][3] == 1.0 and np.isnan(out["value"][3])


def test_breakout_matches_independent_reference() -> None:
    rng = np.random.default_rng(9)
    m = 90
    cl = (100 + np.cumsum(rng.normal(0, 2, m))).tolist()
    hi = [c + float(rng.uniform(0, 1.5)) for c in cl]
    lo = [c - float(rng.uniform(0, 1.5)) for c in cl]
    vol = rng.integers(0, 50, m).astype(float).tolist()
    miss = (rng.random(m) < 0.1).tolist()
    out, _ = run_kernel(spec("breakout", n=6, rv=4), khlcv(hi, lo, cl, vol, miss), None)
    ref = _bo_ref(hi, lo, cl, vol, miss, 6, 4)
    assert np.array_equal(out["dir"], ref[:, 1], equal_nan=True)
    np.testing.assert_allclose(out["value"], ref[:, 0], equal_nan=True, rtol=1e-12)


@settings(max_examples=150, deadline=None)
@given(
    data=st.data(),
    m=st.integers(1, 80),
    n=st.integers(2, 8),
    rv=st.integers(2, 8),
    ind=st.sampled_from(["pv_flow", "breakout"]),
)
def test_pv_flow_and_breakout_chunked_equals_one_shot(
    data: st.DataObject, m: int, n: int, rv: int, ind: str
) -> None:
    close = data.draw(st.lists(st.floats(1.0, 1e3, allow_nan=False), min_size=m, max_size=m))
    up = data.draw(st.lists(st.floats(0.0, 20.0), min_size=m, max_size=m))
    dn = data.draw(st.lists(st.floats(0.0, 20.0), min_size=m, max_size=m))
    vol = data.draw(st.lists(st.floats(0.0, 1e6), min_size=m, max_size=m))
    miss = data.draw(st.lists(st.booleans(), min_size=m, max_size=m))
    hi = [c + u for c, u in zip(close, up, strict=True)]
    lo = [c - v for c, v in zip(close, dn, strict=True)]
    rs = spec(ind, n=n) if ind == "pv_flow" else spec(ind, n=n, rv=rv)
    x = khlcv(hi, lo, close, vol, miss)
    cuts = data.draw(st.lists(st.integers(0, m), max_size=6))
    whole, _ = run_kernel(rs, x, None)
    chunk = _chunked(rs, x, cuts)
    assert whole.keys() == chunk.keys()
    for name in whole:
        assert whole[name].shape == (m,)
        assert whole[name].tobytes() == chunk[name].tobytes()


def test_pv_flow_and_breakout_registry() -> None:
    pv, bo = REGISTRY["pv_flow"], REGISTRY["breakout"]
    for d in (pv, bo):
        assert (d.family, d.cluster) == ("volume", "volume_flow")
        assert d.needs_volume and not d.recursive and not d.intraday_only
    assert tuple(o.name for o in pv.outputs) == ("flow", "div")
    assert tuple(o.name for o in bo.outputs) == ("value", "dir")
    # sign-carrying columns must stay float: flag columns are cast to uint8 when read
    assert {o.kind for o in pv.outputs + bo.outputs} == {"float"}
    assert spec("pv_flow").prefix == "pv_flow_20"
    assert spec("breakout").prefix == "breakout_20_20"
    assert spec("breakout", n=5, rv=7).key == "breakout(n=5,rv=7)"
    for id_, name in (("pv_flow", "n"), ("breakout", "n"), ("breakout", "rv")):
        for v in (1, 1001):
            with pytest.raises(Exception):  # noqa: B017,PT011
                spec(id_, **{name: v})
        spec(id_, **{name: 2})
        spec(id_, **{name: 1000})


# ---- Phase 2D.1: swing pivots ----


def hl_in(hi: list[float], lo: list[float] | None = None) -> KernelInput:
    """Kernel input with the given highs and lows (close = high)."""
    base = kin(hi)
    low = np.array(lo if lo is not None else hi, dtype=np.float64)
    return KernelInput(
        base.ts, base.high, low, base.close, base.volume, base.volume_missing,
        base.anchor, base.slot, base.periods_per_year,
    )  # fmt: skip


def _swing_ref(
    hi: list[float], lo: list[float], k: int
) -> tuple[NDArray[np.float64], NDArray[np.float64], NDArray[np.float64]]:
    """Independent loop reference for the pivot rules, emitted at the confirmation bar."""
    m = len(hi)
    oh = np.full(m, np.nan)
    ol = np.full(m, np.nan)
    lag = np.full(m, np.nan)
    for i in range(2 * k, m):
        j = i - k
        lag[i] = k
        left_h = max(hi[j - k : j])
        right_h = max(hi[j + 1 : j + k + 1])
        if hi[j] > left_h and hi[j] >= right_h:
            oh[i] = hi[j]
        left_l = min(lo[j - k : j])
        right_l = min(lo[j + 1 : j + k + 1])
        if lo[j] < left_l and lo[j] <= right_l:
            ol[i] = lo[j]
    return oh, ol, lag


def test_swing_hand_case() -> None:
    # k=2, highs by index: 0:1 1:2 2:5 3:2 4:1 5:2 6:3 7:2 8:1 9:0 10:0.
    # Bar 2 (high 5) beats bars 0-1 and bars 3-4, so it is a pivot high, emitted at bar 4.
    # Bar 6 (high 3) beats bars 4-5 and bars 7-8: pivot high, emitted at bar 8.
    # Lows equal highs here: bar 4 (low 1) is below bars 2-3 but not below bars 5-6 ->
    # bar 4 is a pivot low (1 < min(5,2) and 1 <= min(2,3)), confirmed at bar 6.
    hi = [1.0, 2.0, 5.0, 2.0, 1.0, 2.0, 3.0, 2.0, 1.0, 0.0, 0.0]
    out, _ = run_kernel(spec("swing", k=2), hl_in(hi), None)
    assert np.flatnonzero(~np.isnan(out["high"])).tolist() == [4, 8]
    assert out["high"][4] == 5.0 and out["high"][8] == 3.0
    assert 6 in np.flatnonzero(~np.isnan(out["low"])).tolist()
    assert out["low"][6] == 1.0


def test_swing_emits_pivot_bar_price_at_confirmation_bar() -> None:
    hi = [1.0, 2.0, 9.0, 3.0, 2.0, 1.5, 1.0]
    lo = [0.5, 1.0, 8.0, 2.0, 1.0, 0.5, 0.2]
    out, _ = run_kernel(spec("swing", k=2), hl_in(hi, lo), None)
    assert out["high"][4] == 9.0  # the pivot bar's own high, not bar 4's high of 2.0
    assert np.isnan(out["high"][:4]).all()


def test_swing_equal_highs_give_one_pivot_the_first() -> None:
    hi = [1.0, 2.0, 5.0, 5.0, 2.0, 1.0, 0.5]
    out, _ = run_kernel(spec("swing", k=2), hl_in(hi), None)
    assert np.flatnonzero(~np.isnan(out["high"])).tolist() == [4]  # bar 2 only, not bar 3
    lo = [9.0, 8.0, 1.0, 1.0, 8.0, 9.0, 9.5]
    out2, _ = run_kernel(spec("swing", k=2), hl_in(lo, lo), None)
    assert np.flatnonzero(~np.isnan(out2["low"])).tolist() == [4]


def test_swing_short_series_is_all_null() -> None:
    # fewer than 2k+1 bars: no confirmation bar exists
    out, _ = run_kernel(spec("swing", k=3), hl_in([1.0, 5.0, 1.0, 0.0, 0.0, 0.0]), None)
    for name in ("high", "low", "lag"):
        assert out[name].shape == (6,) and np.isnan(out[name]).all()


def test_swing_flat_series_has_no_pivots() -> None:
    out, _ = run_kernel(spec("swing", k=2), hl_in([4.0] * 12), None)
    assert np.isnan(out["high"]).all() and np.isnan(out["low"]).all()
    assert (out["lag"][4:] == 2.0).all()


def test_swing_lag_column_is_k() -> None:
    out, _ = run_kernel(spec("swing", k=3), hl_in([float(v) for v in range(12)]), None)
    assert np.isnan(out["lag"][:6]).all()  # first valid bar index is 2k
    assert (out["lag"][6:] == 3.0).all()


def test_swing_matches_independent_reference() -> None:
    rng = np.random.default_rng(11)
    m = 150
    close = 100 + np.cumsum(rng.integers(-3, 4, m)).astype(float)
    hi = (close + rng.integers(0, 3, m)).tolist()
    lo = (close - rng.integers(0, 3, m)).tolist()
    for k in (2, 5):
        out, _ = run_kernel(spec("swing", k=k), hl_in(hi, lo), None)
        rh, rl, rg = _swing_ref(hi, lo, k)
        assert np.array_equal(out["high"], rh, equal_nan=True)
        assert np.array_equal(out["low"], rl, equal_nan=True)
        assert np.array_equal(out["lag"], rg, equal_nan=True)


@settings(max_examples=150, deadline=None)
@given(
    data=st.data(),
    m=st.integers(1, 80),
    k=st.integers(2, 6),
)
def test_swing_chunked_equals_one_shot(data: st.DataObject, m: int, k: int) -> None:
    # integer-valued prices make ties common; cuts shorter than 2k put pivots across splits
    hi = data.draw(st.lists(st.integers(1, 12), min_size=m, max_size=m))
    drop = data.draw(st.lists(st.integers(0, 5), min_size=m, max_size=m))
    highs = [float(h) for h in hi]
    lows = [float(h - d) for h, d in zip(hi, drop, strict=True)]
    rs = spec("swing", k=k)
    x = hl_in(highs, lows)
    cuts = data.draw(st.lists(st.integers(0, m), max_size=10))
    whole, _ = run_kernel(rs, x, None)
    chunk = _chunked(rs, x, cuts)
    assert whole.keys() == chunk.keys()
    for name in whole:
        assert whole[name].tobytes() == chunk[name].tobytes()
    rh, rl, _ = _swing_ref(highs, lows, k)
    assert np.array_equal(whole["high"], rh, equal_nan=True)
    assert np.array_equal(whole["low"], rl, equal_nan=True)


def test_swing_registry_entry_and_bounds() -> None:
    d = REGISTRY["swing"]
    assert (d.label, d.family, d.cluster) == ("Swing pivots", "trend", "trend_following")
    assert d.inputs == ("high", "low")
    assert not d.recursive and not d.needs_volume and not d.intraday_only
    assert tuple(o.name for o in d.outputs) == ("high", "low", "lag")
    assert {o.kind for o in d.outputs} == {"float"}
    assert spec("swing").prefix == "swing_5"
    assert spec("swing", k=3).key == "swing(k=3)"
    for v in (1, 51):
        with pytest.raises(Exception):  # noqa: B017,PT011
            spec("swing", k=v)
    spec("swing", k=2)
    spec("swing", k=50)
