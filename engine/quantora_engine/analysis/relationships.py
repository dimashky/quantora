"""Correlation and beta between instruments over aligned bars (`POST /analysis/correlation`).

Pure numpy, stateless and not cached. Nothing here shows cause, and nothing is a forecast.
Definitions (also repeated in the notes of every answer):

- Alignment. Intraday bars are matched on their exact open time. Daily bars are matched on
  the session date: the New York date for equities and ETFs, the UTC date for crypto. Weekly
  bars are matched on the Monday of their week and monthly bars on their year and month. Only
  keys present in every instrument are used, nothing is filled in, and returns are log returns
  between consecutive common keys, so a Monday return is Friday to Monday for an equity and a
  24/7 asset alike. A return that is not finite (a non-positive close) is left out for every
  instrument and counted.
- Fewer than 30 aligned returns: every statistic is null and a note says so.
- Pearson on the aligned log returns; Spearman is Pearson on average ranks (ties share the mean
  of their ranks). A constant series has no correlation: null.
- Beta is the least-squares slope of the base returns on the benchmark returns, alpha the
  intercept per bar, r2 the squared correlation, the residual stdev uses n - 2.
- `recent` is the last `window` returns, `prior` the `window` before it (disjoint and
  consecutive). A window shorter than asked for is shown with its size and no numbers.
- 95 % intervals are Fisher-z intervals with n - 3, assuming independent returns, which
  overstates certainty. Null when |r| = 1 or n <= 3.
- The rolling series is computed over every window, then thinned to at most 400 points by even
  index stride, keeping the first and the last.

Any number that is undefined is null.
"""

import math
from collections.abc import Callable
from dataclasses import dataclass

import numpy as np
from numpy.lib.stride_tricks import sliding_window_view
from numpy.typing import NDArray
from pydantic import BaseModel

from quantora_engine.analysis.kernels import anchor_keys
from quantora_engine.analysis.registry import INTRADAY_TFS

F64 = NDArray[np.float64]
I64 = NDArray[np.int64]
DEFINITIONS_VERSION = "2e"
MIN_RETURNS = 30
MAX_ROLLING_POINTS = 400
Z95 = 1.959963984540054
_CHUNK = 2048

NOTES = [
    "Correlation is not causation: a high value does not mean one instrument moves the other.",
    "Computed on log returns of aligned bars at this timeframe only; correlations differ by "
    "timeframe.",
    "Based on the chosen date range; outliers are not removed.",
    "Bars are matched by exact open time for intraday timeframes, by session date (New York "
    "for equities, UTC for crypto) for daily, and by week or month for weekly and monthly; "
    "only keys present in every instrument are used and nothing is filled in, so one return "
    "can span a weekend or a missing bar.",
    "Intervals are 95 % Fisher-z intervals that assume independent returns; returns often are "
    "not independent, so they overstate certainty.",
    "Spearman is the correlation of ranks, with tied values sharing their average rank.",
]


@dataclass(frozen=True)
class Frame:
    """One instrument's bars (open time and close) for alignment."""

    instrument_id: int
    symbol: str
    ts: I64
    close: F64


@dataclass(frozen=True)
class Aligned:
    keys: I64  # the common keys (open time, or the session date as days since the epoch)
    ts: I64  # the first instrument's open time at each common key
    closes: list[F64]  # per instrument, one close per common key
    returns: F64  # shape (instruments, aligned returns): log returns between common keys
    return_ts: I64  # the first instrument's open time of the bar that ends each return
    bars: list[int]  # bars read per instrument
    dropped: list[int]  # bars read but not used, per instrument
    dropped_returns: int  # returns left out because a close was not positive


class WindowCorr(BaseModel):
    corr: float | None
    n: int
    lo: float | None
    hi: float | None


class RollingPoint(BaseModel):
    ts: int
    corr: float | None


class PairStats(BaseModel):
    base_id: int
    benchmark_id: int
    window: int
    beta: float | None
    alpha_per_bar: float | None
    r2: float | None
    corr: float | None
    residual_stdev: float | None
    recent: WindowCorr
    prior: WindowCorr
    full: WindowCorr
    change: float | None
    rolling: list[RollingPoint]


class InstrumentCount(BaseModel):
    instrument_id: int
    symbol: str
    bars: int
    dropped: int


class CorrelationCore(BaseModel):
    matrix: list[list[float | None]]
    spearman: list[list[float | None]]
    n: int
    aligned_bars: int
    per_instrument: list[InstrumentCount]
    pair: PairStats
    notes: list[str]


@dataclass(frozen=True)
class Regression:
    beta: float | None
    alpha: float | None
    r2: float | None
    corr: float | None
    residual_stdev: float | None


# --- alignment ------------------------------------------------------------------------------


def _unique_keys(keys: I64) -> tuple[I64, I64]:
    """(sorted unique keys, index of the last bar with each key)."""
    rev = keys[::-1]
    uniq, first_in_rev = np.unique(rev, return_index=True)
    return uniq, (len(keys) - 1 - first_in_rev).astype(np.int64)


def _keys(ts: I64, tf: str, asset_class: str) -> I64:
    """Alignment keys: the open time for intraday; for 1D the session date; for 1W the Monday of
    the week of the session date and for 1M the (year, month) of it, so a week or month that a
    provider stamps from its first trading day still meets one stamped on its calendar start."""
    if tf in INTRADAY_TFS:
        return np.asarray(ts, dtype=np.int64)
    days = anchor_keys(np.asarray(ts, dtype=np.int64), asset_class)
    if tf == "1W":  # day 0 (1970-01-01) was a Thursday
        out: I64 = days - (days + 3) % 7
        return out
    if tf == "1M":
        months: I64 = days.astype("datetime64[D]").astype("datetime64[M]").astype(np.int64)
        return months
    return days


def align(frames: list[Frame], tf: str, asset_classes: list[str]) -> Aligned:
    """See the module notes. `asset_classes` has one entry per frame."""
    per: list[tuple[I64, I64]] = []
    for fr, ac in zip(frames, asset_classes, strict=True):
        per.append(_unique_keys(_keys(fr.ts, tf, ac)))
    common = per[0][0]
    for uniq, _ in per[1:]:
        common = np.intersect1d(common, uniq, assume_unique=True)
    closes: list[F64] = []
    base_ts = np.zeros(0, dtype=np.int64)
    for i, (fr, (uniq, last_idx)) in enumerate(zip(frames, per, strict=True)):
        pos = last_idx[np.searchsorted(uniq, common)]
        closes.append(np.asarray(fr.close, dtype=np.float64)[pos])
        if i == 0:
            base_ts = np.asarray(fr.ts, dtype=np.int64)[pos]
    k = len(frames)
    m = len(common)
    if m >= 2:
        with np.errstate(invalid="ignore", divide="ignore"):
            rets = np.vstack([np.log(c[1:] / c[:-1]) for c in closes])
        ok = np.isfinite(rets).all(axis=0)
        dropped_returns = int((~ok).sum())
        rets = rets[:, ok]
        return_ts = base_ts[1:][ok]
    else:
        rets = np.zeros((k, 0), dtype=np.float64)
        return_ts = np.zeros(0, dtype=np.int64)
        dropped_returns = 0
    bars = [len(fr.ts) for fr in frames]
    return Aligned(
        keys=common,
        ts=base_ts,
        closes=closes,
        returns=rets,
        return_ts=return_ts,
        bars=bars,
        dropped=[b - m for b in bars],
        dropped_returns=dropped_returns,
    )


# --- statistics -----------------------------------------------------------------------------


def _f(x: float) -> float | None:
    v = float(x)
    return v if math.isfinite(v) else None


def _constant(x: F64) -> bool:
    return bool(len(x) == 0 or x.max() == x.min())


def pearson(x: F64, y: F64) -> float | None:
    if len(x) < 2 or len(x) != len(y) or _constant(x) or _constant(y):
        return None
    dx = x - x.mean()
    dy = y - y.mean()
    denom = math.sqrt(float(dx @ dx)) * math.sqrt(float(dy @ dy))
    if denom == 0.0:
        return None
    r = _f(float(dx @ dy) / denom)
    return None if r is None else min(1.0, max(-1.0, r))


def average_ranks(x: F64) -> F64:
    """1-based ranks; tied values share the mean of the ranks they span."""
    _, inverse, counts = np.unique(x, return_inverse=True, return_counts=True)
    last = np.cumsum(counts).astype(np.float64)
    mean_rank = last - (counts - 1) / 2.0
    out: F64 = mean_rank[inverse.reshape(-1)]
    return out


def spearman(x: F64, y: F64) -> float | None:
    if len(x) < 2 or _constant(x) or _constant(y):
        return None
    return pearson(average_ranks(x), average_ranks(y))


def regression(y: F64, x: F64) -> Regression:
    """Least squares of `y` on `x`."""
    n = len(y)
    if n < 2 or len(x) != n or _constant(x):
        return Regression(None, None, None, None, None)
    dx = x - x.mean()
    dy = y - y.mean()
    sxx = float(dx @ dx)
    beta = float(dx @ dy) / sxx
    alpha = float(y.mean()) - beta * float(x.mean())
    corr = pearson(x, y)
    resid = y - alpha - beta * x
    sd = math.sqrt(float(resid @ resid) / (n - 2)) if n > 2 else None
    return Regression(
        beta=_f(beta),
        alpha=_f(alpha),
        r2=None if corr is None else corr * corr,
        corr=corr,
        residual_stdev=None if sd is None else _f(sd),
    )


def fisher_interval(r: float | None, n: int) -> tuple[float | None, float | None]:
    if r is None or n <= 3 or abs(r) >= 1.0:
        return None, None
    z = math.atanh(r)
    half = Z95 / math.sqrt(n - 3)
    return math.tanh(z - half), math.tanh(z + half)


def window_bounds(n: int, window: int) -> tuple[tuple[int, int], tuple[int, int]]:
    """((prior start, end), (recent start, end)) over `n` returns: the last `window` returns
    and the `window` before them, disjoint and consecutive (shorter when `n` runs out)."""
    start = max(0, n - window)
    return (max(0, n - 2 * window), start), (start, n)


def rolling_corr(y: F64, x: F64, window: int) -> F64:
    """Pearson correlation of every `window` consecutive returns; NaN for a constant window."""
    count = len(x) - window + 1
    out = np.full(max(count, 0), np.nan)
    if count <= 0:
        return out
    wx = sliding_window_view(x, window)
    wy = sliding_window_view(y, window)
    for s in range(0, count, _CHUNK):
        a = wx[s : s + _CHUNK]
        b = wy[s : s + _CHUNK]
        da = a - a.mean(axis=1, keepdims=True)
        db = b - b.mean(axis=1, keepdims=True)
        with np.errstate(invalid="ignore", divide="ignore"):
            r = (da * db).sum(axis=1) / (
                np.sqrt((da * da).sum(axis=1)) * np.sqrt((db * db).sum(axis=1))
            )
        flat = (a.max(axis=1) == a.min(axis=1)) | (b.max(axis=1) == b.min(axis=1))
        r = np.where(flat | ~np.isfinite(r), np.nan, np.clip(r, -1.0, 1.0))
        out[s : s + len(r)] = r
    return out


def _thin(m: int) -> list[int]:
    if m <= MAX_ROLLING_POINTS:
        return list(range(m))
    idx = np.unique(np.rint(np.linspace(0, m - 1, MAX_ROLLING_POINTS)).astype(np.int64))
    return [int(i) for i in idx]


def _window_corr(y: F64, x: F64, bounds: tuple[int, int], window: int) -> WindowCorr:
    s, e = bounds
    n = e - s
    if n < window:
        return WindowCorr(corr=None, n=n, lo=None, hi=None)
    r = pearson(x[s:e], y[s:e])
    lo, hi = fisher_interval(r, n)
    return WindowCorr(corr=r, n=n, lo=lo, hi=hi)


def _matrix(rows: list[F64], fn: Callable[[F64, F64], float | None]) -> list[list[float | None]]:
    k = len(rows)
    out: list[list[float | None]] = [[None] * k for _ in range(k)]
    for i in range(k):
        out[i][i] = None if _constant(rows[i]) else 1.0
        for j in range(i + 1, k):
            v = fn(rows[i], rows[j])
            out[i][j] = out[j][i] = v
    return out


def compute_correlation(
    frames: list[Frame], asset_classes: list[str], *, tf: str, window: int, benchmark: int
) -> CorrelationCore:
    """Everything of the response except the evidence. `benchmark` indexes `frames`; the base
    is frame 0."""
    if not 0 < benchmark < len(frames):
        raise ValueError("The benchmark must be one of the other instruments.")
    al = align(frames, tf, asset_classes)
    n = al.returns.shape[1]
    k = len(frames)
    base, bench = frames[0], frames[benchmark]
    notes = list(NOTES)
    notes.append(f"Recent is the last {window} aligned returns and prior the {window} before it.")
    if al.dropped_returns:
        notes.append(
            f"{al.dropped_returns} returns were left out because a close was not positive."
        )
    counts = [
        InstrumentCount(instrument_id=f.instrument_id, symbol=f.symbol, bars=b, dropped=d)
        for f, b, d in zip(frames, al.bars, al.dropped, strict=True)
    ]
    prior_b, recent_b = window_bounds(n, window)
    if n < MIN_RETURNS:
        notes.append(
            f"Only {n} aligned returns; at least {MIN_RETURNS} are needed, so no statistics "
            "are shown."
        )
        if (
            tf in INTRADAY_TFS
            and "crypto" in asset_classes
            and ({"equity", "etf"} & set(asset_classes))
        ):
            notes.append(
                "Intraday bars are matched on exact open times. Equity 1h and 4h bars start at "
                "09:30 New York time, so they never share an open time with crypto hour bars; "
                "use 30m or 1D to compare equities with crypto."
            )
        empty: list[list[float | None]] = [[None] * k for _ in range(k)]
        none = WindowCorr(corr=None, n=n, lo=None, hi=None)
        return CorrelationCore(
            matrix=empty,
            spearman=[list(r) for r in empty],
            n=n,
            aligned_bars=len(al.keys),
            per_instrument=counts,
            pair=PairStats(
                base_id=base.instrument_id, benchmark_id=bench.instrument_id, window=window,
                beta=None, alpha_per_bar=None, r2=None, corr=None, residual_stdev=None,
                recent=WindowCorr(corr=None, n=recent_b[1] - recent_b[0], lo=None, hi=None),
                prior=WindowCorr(corr=None, n=prior_b[1] - prior_b[0], lo=None, hi=None),
                full=none, change=None, rolling=[],
            ),
            notes=notes,
        )  # fmt: skip
    rows = [al.returns[i] for i in range(k)]
    y, x = rows[0], rows[benchmark]
    reg = regression(y, x)
    recent = _window_corr(y, x, recent_b, window)
    prior = _window_corr(y, x, prior_b, window)
    for name, w in (("recent", recent), ("prior", prior)):
        if w.n < window:
            notes.append(
                f"The {name} window holds {w.n} returns, fewer than the {window} asked for, "
                "so it is not shown."
            )
    full_corr = pearson(x, y)
    lo, hi = fisher_interval(full_corr, n)
    roll = rolling_corr(y, x, window)
    rolling = [
        RollingPoint(ts=int(al.return_ts[window - 1 + i]), corr=_f(float(roll[i])))
        for i in _thin(len(roll))
    ]
    return CorrelationCore(
        matrix=_matrix(rows, pearson),
        spearman=_matrix(rows, spearman),
        n=n,
        aligned_bars=len(al.keys),
        per_instrument=counts,
        pair=PairStats(
            base_id=base.instrument_id,
            benchmark_id=bench.instrument_id,
            window=window,
            beta=reg.beta,
            alpha_per_bar=reg.alpha,
            r2=reg.r2,
            corr=reg.corr,
            residual_stdev=reg.residual_stdev,
            recent=recent,
            prior=prior,
            full=WindowCorr(corr=full_corr, n=n, lo=lo, hi=hi),
            change=None if recent.corr is None or prior.corr is None else recent.corr - prior.corr,
            rolling=rolling,
        ),
        notes=notes,
    )
