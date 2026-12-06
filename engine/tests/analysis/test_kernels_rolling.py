import numpy as np
import pytest
from hypothesis import given, settings
from hypothesis import strategies as st
from numpy.typing import NDArray

from quantora_engine.analysis.kernels import KERNELS, KernelInput, run_kernel
from quantora_engine.analysis.kernels.state import anchor_keys, decode_state, encode_state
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
