import numpy as np
import pytest
from hypothesis import given, settings
from hypothesis import strategies as st
from numpy.typing import NDArray

from quantora_engine.analysis.kernels import KernelInput, run_kernel
from quantora_engine.analysis.kernels.state import decode_state, encode_state
from quantora_engine.analysis.registry import ResolvedSpec, Spec, validate_specs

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
