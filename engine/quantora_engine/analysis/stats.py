"""Return and volume statistics over one bounded bar read (`POST /analysis/stats`).

Pure numpy, stateless and not cached. Definitions (also repeated in the evidence notes):

- Returns are log returns of consecutive stored bars; flagged bars are used as stored.
- Mean and stdev use the sample (n-1) form; skew and excess kurtosis use population central
  moments (m3 / m2^1.5 and m4 / m2^2 - 3). Quantiles interpolate linearly (numpy default).
- Histogram: 20 equal-width bins between the 0.5 and 99.5 percentiles; values outside are
  counted in the first or last bin.
- `var95` = -q(0.05) and `es95` = -mean(returns <= q(0.05)); historical, losses are positive.
- Volume by time: per time-of-day slot, the slot's mean volume over the mean volume of all
  bars in the range (missing-volume bars excluded); above 1 is busier than average. Slots are
  New York clock minutes for equities, UTC for crypto. Not defined on daily bars and above.
- Breakouts use the `breakout` indicator (close beyond the previous n bars' high or low). One
  "reverses" when, within the next n bars, a close is back at or inside the prior window's
  extreme. Breakouts without n bars after them are counted in neither group.

Any number that is undefined (too few returns, a constant series, an empty group) is null.
"""

import math
from dataclasses import dataclass

import numpy as np
from numpy.lib.stride_tricks import sliding_window_view
from numpy.typing import NDArray
from pydantic import BaseModel

from quantora_engine.analysis.kernels import KernelInput, run_kernel, slot_keys
from quantora_engine.analysis.registry import INTRADAY_TFS, Spec, validate_specs

F64 = NDArray[np.float64]
QUANTILE_LEVELS = (0.01, 0.05, 0.25, 0.5, 0.75, 0.95, 0.99)
BINS = 20
MIN_RETURNS = 3

NOTES = [
    "Returns are log returns of consecutive stored bars; flagged bars are used as stored.",
    "Skew and excess kurtosis use population moments; quantiles interpolate linearly.",
    "Value at risk and expected shortfall are historical, with losses shown as positive numbers.",
    "A breakout reversed when a close came back inside the prior range within n bars; "
    "this describes what happened, not what will happen.",
    "Time-of-day slots follow the New York clock for equities and UTC for crypto; derived "
    "1h and 4h equity bars carry regular-session volume only.",
    "Open, high, low, close and volume cannot show order-book activity or who traded.",
]


class Histogram(BaseModel):
    edges: list[float]
    counts: list[int]


class ReturnStats(BaseModel):
    count: int
    mean: float | None
    stdev: float | None
    skew: float | None
    excess_kurtosis: float | None
    quantiles: dict[str, float | None]
    histogram: Histogram | None
    var95: float | None
    es95: float | None


class SlotVolume(BaseModel):
    slot: int
    mean_rel_volume: float
    bars: int


class BreakoutStats(BaseModel):
    count_up: int
    count_down: int
    reversed_up: int
    reversed_down: int
    median_rel_volume_reversed: float | None
    median_rel_volume_held: float | None


@dataclass(frozen=True)
class StatBars:
    ts: NDArray[np.int64]
    high: F64
    low: F64
    close: F64
    volume: F64
    volume_missing: NDArray[np.bool_]


@dataclass(frozen=True)
class StatsCore:
    returns: ReturnStats
    volume_by_time: list[SlotVolume] | None
    breakouts: BreakoutStats


def kernel_input(bars: StatBars) -> KernelInput:
    """The bars as stateless kernel input (no session anchors; periods per year unused)."""
    count = len(bars.close)
    return KernelInput(
        ts=bars.ts, high=bars.high, low=bars.low, close=bars.close, volume=bars.volume,
        volume_missing=bars.volume_missing, anchor=np.zeros(count, dtype=np.int64),
        slot=np.zeros(count, dtype=np.int64), periods_per_year=1.0,
    )  # fmt: skip


def _f(x: float) -> float | None:
    v = float(x)
    return v if math.isfinite(v) else None


def log_returns(close: F64) -> F64:
    if len(close) < 2:
        return np.zeros(0, dtype=np.float64)
    with np.errstate(invalid="ignore", divide="ignore"):
        r = np.log(close[1:] / close[:-1])
    out: F64 = r[np.isfinite(r)]
    return out


def return_stats(r: F64) -> ReturnStats:
    keys = [str(q) for q in QUANTILE_LEVELS]
    if len(r) < MIN_RETURNS:
        return ReturnStats(
            count=len(r), mean=None, stdev=None, skew=None, excess_kurtosis=None,
            quantiles=dict.fromkeys(keys), histogram=None, var95=None, es95=None,
        )  # fmt: skip
    mean = float(r.mean())
    stdev = float(r.std(ddof=1))
    d = r - mean
    m2 = float((d**2).mean())
    # Zero spread leaves skew and kurtosis undefined. The test has an absolute floor: a
    # variance of at most 1e-24 (stdev about 1e-12) counts as rounding dust, not spread.
    flat = m2 <= 1e-24 * max(1.0, mean * mean)
    skew = None if flat else _f(float((d**3).mean()) / m2**1.5)
    kurt = None if flat else _f(float((d**4).mean()) / m2**2 - 3.0)
    qs = np.quantile(r, QUANTILE_LEVELS)
    q05 = float(np.quantile(r, 0.05))
    lo, hi = (float(v) for v in np.quantile(r, [0.005, 0.995]))
    hist: Histogram | None = None
    if hi > lo:
        edges = np.linspace(lo, hi, BINS + 1)
        idx = np.clip(np.floor((r - lo) / (hi - lo) * BINS).astype(np.int64), 0, BINS - 1)
        counts = np.bincount(idx, minlength=BINS)
        hist = Histogram(edges=[float(e) for e in edges], counts=[int(c) for c in counts])
    return ReturnStats(
        count=len(r),
        mean=_f(mean),
        stdev=_f(stdev),
        skew=skew,
        excess_kurtosis=kurt,
        quantiles={k: _f(float(v)) for k, v in zip(keys, qs, strict=True)},
        histogram=hist,
        var95=_f(-q05),
        es95=_f(-float(r[r <= q05].mean())),
    )


def volume_by_time(bars: StatBars, asset_class: str) -> list[SlotVolume]:
    """Per slot, the slot's mean volume over the mean volume of all non-missing bars in the
    range (above 1 means busier than average at that time of day)."""
    ok = ~bars.volume_missing & np.isfinite(bars.volume)
    slots = slot_keys(bars.ts, asset_class)[ok]
    vol = bars.volume[ok]
    overall = float(vol.mean()) if len(vol) else 0.0
    if overall <= 0.0:
        return []
    return [
        SlotVolume(
            slot=int(s),
            mean_rel_volume=float(vol[slots == s].mean()) / overall,
            bars=int((slots == s).sum()),
        )
        for s in np.unique(slots)
    ]


def breakout_stats(bars: StatBars, asset_class: str, tf: str, n: int) -> BreakoutStats:
    count = len(bars.close)
    rs = validate_specs([Spec(id="breakout", params={"n": n})], tf=tf)[0]
    out, _ = run_kernel(rs, kernel_input(bars), None)
    direction, rel = out["dir"], out["value"]
    prior_hi = np.full(count, np.nan)
    prior_lo = np.full(count, np.nan)
    if count > n:
        prior_hi[n:] = sliding_window_view(bars.high, n).max(axis=-1)[: count - n]
        prior_lo[n:] = sliding_window_view(bars.low, n).min(axis=-1)[: count - n]
    counts = {1: 0, -1: 0}
    rev = {1: 0, -1: 0}
    rv_rev: list[float] = []
    rv_held: list[float] = []
    for i in np.nonzero(np.nan_to_num(direction) != 0.0)[0]:
        side = int(direction[i])
        counts[side] += 1
        if i + n >= count:
            continue  # not n bars after it yet
        after = bars.close[i + 1 : i + n + 1]
        back = bool((after <= prior_hi[i]).any() if side == 1 else (after >= prior_lo[i]).any())
        rev[side] += int(back)
        if math.isfinite(float(rel[i])):
            (rv_rev if back else rv_held).append(float(rel[i]))
    return BreakoutStats(
        count_up=counts[1], count_down=counts[-1], reversed_up=rev[1], reversed_down=rev[-1],
        median_rel_volume_reversed=_f(float(np.median(rv_rev))) if rv_rev else None,
        median_rel_volume_held=_f(float(np.median(rv_held))) if rv_held else None,
    )  # fmt: skip


def compute_stats(bars: StatBars, *, asset_class: str, tf: str, n: int) -> StatsCore:
    return StatsCore(
        returns=return_stats(log_returns(bars.close)),
        volume_by_time=volume_by_time(bars, asset_class) if tf in INTRADAY_TFS else None,
        breakouts=breakout_stats(bars, asset_class, tf, n),
    )
