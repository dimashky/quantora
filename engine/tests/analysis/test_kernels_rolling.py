import numpy as np
import pytest
from hypothesis import given, settings
from hypothesis import strategies as st
from numpy.typing import NDArray

from quantora_engine.analysis.kernels import KERNELS, KernelInput, run_kernel
from quantora_engine.analysis.kernels.state import anchor_keys, decode_state, encode_state
from quantora_engine.analysis.registry import ResolvedSpec, Spec, validate_specs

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
