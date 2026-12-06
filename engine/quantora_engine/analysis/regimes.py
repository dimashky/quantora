"""Regime labels of one instrument over one bounded bar read (`POST /analysis/regimes`).

Pure numpy, stateless and not cached. Every label of a bar uses only that bar and the bars
before it (appending later bars never changes an earlier label). Labels describe past
conditions with fixed thresholds; they say nothing about what follows. There is no composite
regime and no score, and no liquidity-stress regime: OHLCV cannot show it.

- `trend`: `up` when the close is above SMA(50) and SMA(50) rose by more than 0.1 % over 10
  bars, `down` when below and it fell by more than 0.1 %, else `sideways`. Exactly 0.1 % is
  `sideways` (the comparison allows 1e-9 percentage points of rounding).
- `volatility`: ATR(14) / close, as a percentile within the trailing 250 bars: `high` at 0.8
  and above, `low` at 0.2 and below, else `normal`.
- `momentum`: ROC(12), as a percentile within the trailing 250 bars: `strong_up` at 0.9 and
  above, `strong_down` at 0.1 and below, else `none`.
- A percentile is mid-rank: (values below + half the values equal, the bar itself included)
  over the values in the window. Ties count half, so a window of identical values sits at 0.5
  and is never `high` or `low`.
- `drawdown`: against the highest close of the trailing 250 bars: `correction` when the close
  is 10 % or more below it; `recovery` when a bar within the last 60 was in `correction`, the
  close is now less than 10 % below and it is not at a new 250-bar high; else `none`.
- Labels start once 60 bars exist (`min_history`). Until 250 bars exist a percentile or high
  is taken over the bars available.
- Segments are runs of one label (an unlabelled bar ends a run); the 200 most recent are
  returned per dimension. The summary covers every run. Its returns are the log returns of
  the labelled bars themselves, so they are partly what produced the label, not what followed
  it.

Any number that is undefined is null.
"""

import math
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Literal

import numpy as np
from numpy.lib.stride_tricks import sliding_window_view
from numpy.typing import NDArray
from pydantic import BaseModel

from quantora_engine.analysis.kernels import run_kernel
from quantora_engine.analysis.registry import Spec, validate_specs
from quantora_engine.analysis.stats import StatBars, kernel_input

F64 = NDArray[np.float64]
I64 = NDArray[np.int64]
DEFINITIONS_VERSION = "2e"
MIN_HISTORY = 60
TRAILING = 250
MAX_SEGMENTS = 200
SMA_BARS = 50
SLOPE_BARS = 10
SLOPE_PCT = 0.1
SLOPE_EPS = 1e-9  # percentage points: an exact 0.1 % is not beyond 0.1 %
ATR_BARS = 14
ROC_BARS = 12
CORRECTION_PCT = 10.0
RECOVERY_BARS = 60
_CHUNK = 4096

NOTES = [
    "Labels describe past conditions using fixed thresholds; they say nothing about what follows.",
    "Trend compares the close with SMA(50) and its change over 10 bars (0.1 %). Volatility and "
    "momentum are percentiles of ATR(14) over the close and of the 12-bar change within the "
    "trailing 250 bars; drawdown is measured from the highest close of the trailing 250 bars "
    "(10 %).",
    "Labels start at bar 60. Until 250 bars exist a percentile or high uses the bars available.",
    "Mean and stdev of returns are of the bars carrying each label (log returns, ignoring "
    "autocorrelation); they are partly what produced the label, not what followed it.",
    "A liquidity-stressed regime is not offered because open, high, low, close and volume "
    "cannot show it. There is no combined regime or score.",
]

TrendLabel = Literal["up", "down", "sideways"]
VolatilityLabel = Literal["high", "normal", "low"]
MomentumLabel = Literal["strong_up", "none", "strong_down"]
DrawdownLabel = Literal["correction", "recovery", "none"]
Label = TrendLabel | VolatilityLabel | MomentumLabel | DrawdownLabel
Dimension = Literal["trend", "volatility", "momentum", "drawdown"]

DIMENSIONS: tuple[Dimension, ...] = ("trend", "volatility", "momentum", "drawdown")
ORDER: dict[Dimension, list[Label]] = {
    "trend": ["up", "sideways", "down"],
    "volatility": ["high", "normal", "low"],
    "momentum": ["strong_up", "none", "strong_down"],
    "drawdown": ["correction", "recovery", "none"],
}


class TrendNow(BaseModel):
    label: TrendLabel | None
    close: float | None
    sma50: float | None
    close_vs_sma50_pct: float | None
    sma50_slope_pct_10: float | None


class VolatilityNow(BaseModel):
    label: VolatilityLabel | None
    atr_pct: float | None  # ATR(14) as a percentage of the close
    percentile: float | None  # 0 to 100


class MomentumNow(BaseModel):
    label: MomentumLabel | None
    roc_pct: float | None  # the 12-bar change, in percent
    percentile: float | None  # 0 to 100


class DrawdownNow(BaseModel):
    label: DrawdownLabel | None
    drawdown_pct: float | None  # how far the close is below the 250-bar high, in percent
    high: float | None
    bars_since_correction: int | None  # 0 while in correction; null if never


class Current(BaseModel):
    trend: TrendNow
    volatility: VolatilityNow
    momentum: MomentumNow
    drawdown: DrawdownNow


class Segment(BaseModel):
    start_ts: int
    end_ts: int  # open time of the last bar of the run
    bars: int
    label: Label


class SummaryRow(BaseModel):
    dimension: Dimension
    label: Label
    share: float
    segments: int
    mean_duration_bars: float | None
    mean_return: float | None
    stdev_return: float | None
    n: int


class RegimesCore(BaseModel):
    current: Current
    segments: dict[Dimension, list[Segment]]
    summary: list[SummaryRow]
    min_history: int
    bars: int  # bars read: fewer than 250 means percentiles and highs cover only these
    notes: list[str]


@dataclass(frozen=True)
class Labels:
    """Per bar, null (None or NaN) while a label or number is not defined."""

    trend: list[TrendLabel | None]
    volatility: list[VolatilityLabel | None]
    momentum: list[MomentumLabel | None]
    drawdown: list[DrawdownLabel | None]
    sma50: F64
    slope_pct: F64
    atr_pct: F64
    vol_pct: F64
    roc: F64
    mom_pct: F64
    drawdown_pct: F64
    high250: F64
    since_correction: I64  # bars since the latest correction bar, -1 if none yet


def _f(x: float) -> float | None:
    v = float(x)
    return v if math.isfinite(v) else None


def slope_pct(sma: float, lagged: float) -> float:
    """Change of the average over the lag, in percent."""
    if not (math.isfinite(sma) and math.isfinite(lagged)) or lagged == 0.0:
        return math.nan
    return (sma / lagged - 1.0) * 100.0


def classify_trend(close: float, sma: float, slope: float) -> TrendLabel:
    limit = SLOPE_PCT + SLOPE_EPS
    if close > sma and slope > limit:
        return "up"
    if close < sma and slope < -limit:
        return "down"
    return "sideways"


def trailing_rank(values: F64, window: int = TRAILING) -> tuple[I64, I64]:
    """Per bar, `score2 = 2 * (values below) + (values equal)` and `count` over the finite
    values of the trailing `window` (the bar itself included); the percentile is
    `score2 / (2 * count)`. Both are 0 where the bar's own value is not finite."""
    n = len(values)
    score2 = np.zeros(n, dtype=np.int64)
    count = np.zeros(n, dtype=np.int64)
    if n == 0:
        return score2, count
    padded = np.concatenate([np.full(window - 1, np.nan), values])
    wins = sliding_window_view(padded, window)
    for s in range(0, n, _CHUNK):
        w = wins[s : s + _CHUNK]
        cur = values[s : s + _CHUNK, None]
        less = (w < cur).sum(axis=1)
        eq = (w == cur).sum(axis=1)
        fin = np.isfinite(w).sum(axis=1)
        ok = np.isfinite(values[s : s + _CHUNK])
        score2[s : s + _CHUNK] = np.where(ok, 2 * less + eq, 0)
        count[s : s + _CHUNK] = np.where(ok, fin, 0)
    return score2, count


def volatility_band(score2: int, count: int) -> VolatilityLabel | None:
    """Integer form of: percentile >= 0.8 high, <= 0.2 low (exact at the boundaries)."""
    if count <= 0:
        return None
    if 5 * score2 >= 8 * count:
        return "high"
    if 5 * score2 <= 2 * count:
        return "low"
    return "normal"


def momentum_band(score2: int, count: int) -> MomentumLabel | None:
    """Integer form of: percentile >= 0.9 strong_up, <= 0.1 strong_down."""
    if count <= 0:
        return None
    if 5 * score2 >= 9 * count:
        return "strong_up"
    if 5 * score2 <= count:
        return "strong_down"
    return "none"


def _percent(score2: I64, count: I64) -> F64:
    out = np.full(len(score2), np.nan)
    ok = count > 0
    out[ok] = 100.0 * score2[ok] / (2.0 * count[ok])
    return out


def _rolling_high(close: F64) -> F64:
    n = len(close)
    padded = np.concatenate([np.full(TRAILING - 1, -np.inf), close])
    out: F64 = sliding_window_view(padded, TRAILING).max(axis=1)[:n]
    return out


def label_series(bars: StatBars, tf: str = "1D") -> Labels:
    close = bars.close
    n = len(close)
    nan = np.full(n, np.nan)
    if n == 0:
        e = np.zeros(0)
        return Labels(
            trend=[], volatility=[], momentum=[], drawdown=[], sma50=e, slope_pct=e, atr_pct=e,
            vol_pct=e, roc=e, mom_pct=e, drawdown_pct=e, high250=e,
            since_correction=np.zeros(0, dtype=np.int64),
        )  # fmt: skip
    x = kernel_input(bars)
    specs = validate_specs(
        [
            Spec(id="sma", params={"n": SMA_BARS}),
            Spec(id="atr", params={"n": ATR_BARS}),
            Spec(id="roc", params={"n": ROC_BARS}),
        ],
        tf=tf,
    )
    sma = run_kernel(specs[0], x, None)[0]["value"]
    atr = run_kernel(specs[1], x, None)[0]["value"]
    roc = run_kernel(specs[2], x, None)[0]["value"]
    slope = nan.copy()
    for i in range(SLOPE_BARS, n):
        slope[i] = slope_pct(float(sma[i]), float(sma[i - SLOPE_BARS]))
    with np.errstate(invalid="ignore", divide="ignore"):
        atr_pct = np.where(close > 0.0, atr / close * 100.0, np.nan)
    vol_s, vol_n = trailing_rank(atr_pct)
    mom_s, mom_n = trailing_rank(roc)
    high = _rolling_high(close)
    with np.errstate(invalid="ignore", divide="ignore"):
        dd = np.where((high > 0.0) & np.isfinite(high), (high - close) / high * 100.0, np.nan)
    in_corr = np.isfinite(dd) & (dd >= CORRECTION_PCT - 1e-9)
    since = np.full(n, -1, dtype=np.int64)
    last = -1
    for i in range(n):
        if in_corr[i]:
            last = i
        since[i] = i - last if last >= 0 else -1
    trend: list[TrendLabel | None] = [None] * n
    vol: list[VolatilityLabel | None] = [None] * n
    mom: list[MomentumLabel | None] = [None] * n
    draw: list[DrawdownLabel | None] = [None] * n
    for i in range(MIN_HISTORY - 1, n):
        if math.isfinite(float(sma[i])) and math.isfinite(float(slope[i])):
            trend[i] = classify_trend(float(close[i]), float(sma[i]), float(slope[i]))
        vol[i] = volatility_band(int(vol_s[i]), int(vol_n[i]))
        mom[i] = momentum_band(int(mom_s[i]), int(mom_n[i]))
        if not math.isfinite(float(dd[i])):
            continue
        if in_corr[i]:
            draw[i] = "correction"
        else:
            recent = 0 <= since[i] <= RECOVERY_BARS  # a correction bar within the last 60
            draw[i] = "recovery" if recent and close[i] < high[i] else "none"
    return Labels(
        trend=trend, volatility=vol, momentum=mom, drawdown=draw,
        sma50=sma, slope_pct=slope, atr_pct=atr_pct, vol_pct=_percent(vol_s, vol_n),
        roc=roc, mom_pct=_percent(mom_s, mom_n), drawdown_pct=dd, high250=high,
        since_correction=since,
    )  # fmt: skip


def dimension_result(
    dimension: Dimension,
    ts: I64,
    labels: Sequence[Label | None],
    returns: F64,
    order: list[Label],
) -> tuple[list[Segment], list[SummaryRow]]:
    """Runs of one label and the per-label summary of one dimension. `returns[i]` is the log
    return ending at bar i (NaN where undefined)."""
    runs: list[tuple[int, int, Label]] = []
    for i, lab in enumerate(labels):
        if lab is None:
            continue
        if runs and runs[-1][1] == i - 1 and runs[-1][2] == lab:
            runs[-1] = (runs[-1][0], i, lab)
        else:
            runs.append((i, i, lab))
    labelled = sum(b - a + 1 for a, b, _ in runs)
    segments = [
        Segment(start_ts=int(ts[a]), end_ts=int(ts[b]), bars=b - a + 1, label=lab)
        for a, b, lab in runs[-MAX_SEGMENTS:]
    ]
    if labelled == 0:
        return segments, []
    rows: list[SummaryRow] = []
    for lab in order:
        mine = [(a, b) for a, b, run_label in runs if run_label == lab]
        nbars = sum(b - a + 1 for a, b in mine)
        vals = np.concatenate([returns[a : b + 1] for a, b in mine] or [np.zeros(0)])
        vals = vals[np.isfinite(vals)]
        rows.append(
            SummaryRow(
                dimension=dimension,
                label=lab,
                share=nbars / labelled,
                segments=len(mine),
                mean_duration_bars=nbars / len(mine) if mine else None,
                mean_return=_f(float(vals.mean())) if len(vals) else None,
                stdev_return=_f(float(vals.std(ddof=1))) if len(vals) > 1 else None,
                n=len(vals),
            )
        )
    return segments, rows


def _current(lab: Labels, bars: StatBars) -> Current:
    n = len(bars.close)
    if n == 0:
        return Current(
            trend=TrendNow(label=None, close=None, sma50=None, close_vs_sma50_pct=None,
                           sma50_slope_pct_10=None),
            volatility=VolatilityNow(label=None, atr_pct=None, percentile=None),
            momentum=MomentumNow(label=None, roc_pct=None, percentile=None),
            drawdown=DrawdownNow(label=None, drawdown_pct=None, high=None,
                                 bars_since_correction=None),
        )  # fmt: skip
    i = n - 1
    close = float(bars.close[i])
    sma = float(lab.sma50[i])
    with np.errstate(invalid="ignore", divide="ignore"):
        vs = (close / sma - 1.0) * 100.0 if math.isfinite(sma) and sma != 0.0 else math.nan
    since = int(lab.since_correction[i])
    return Current(
        trend=TrendNow(
            label=lab.trend[i], close=_f(close), sma50=_f(sma),
            close_vs_sma50_pct=_f(vs), sma50_slope_pct_10=_f(float(lab.slope_pct[i])),
        ),
        volatility=VolatilityNow(
            label=lab.volatility[i], atr_pct=_f(float(lab.atr_pct[i])),
            percentile=_f(float(lab.vol_pct[i])),
        ),
        momentum=MomentumNow(
            label=lab.momentum[i], roc_pct=_f(float(lab.roc[i])),
            percentile=_f(float(lab.mom_pct[i])),
        ),
        drawdown=DrawdownNow(
            label=lab.drawdown[i], drawdown_pct=_f(float(lab.drawdown_pct[i])),
            high=_f(float(lab.high250[i])),
            bars_since_correction=since if since >= 0 else None,
        ),
    )  # fmt: skip


def compute_regimes(bars: StatBars, tf: str) -> RegimesCore:
    n = len(bars.close)
    lab = label_series(bars, tf)
    rets = np.full(n, np.nan)
    if n > 1:
        with np.errstate(invalid="ignore", divide="ignore"):
            rets[1:] = np.log(bars.close[1:] / bars.close[:-1])
    segments: dict[Dimension, list[Segment]] = {}
    summary: list[SummaryRow] = []
    for dim in DIMENSIONS:
        segs, rows = dimension_result(dim, bars.ts, getattr(lab, dim), rets, ORDER[dim])
        segments[dim] = segs
        summary += rows
    notes = list(NOTES)
    if n < MIN_HISTORY:
        notes.append(
            f"Only {n} bars; labels start once {MIN_HISTORY} bars exist, so none are shown."
        )
    return RegimesCore(
        current=_current(lab, bars),
        segments=segments,
        summary=summary,
        min_history=MIN_HISTORY,
        bars=n,
        notes=notes,
    )
