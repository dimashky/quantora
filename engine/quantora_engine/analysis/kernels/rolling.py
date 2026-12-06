"""Rolling-window kernels: each value depends only on its own window."""

import numpy as np
from numpy.lib.stride_tricks import sliding_window_view
from numpy.typing import NDArray

from quantora_engine.analysis.kernels.state import KernelInput, State
from quantora_engine.analysis.registry import ResolvedSpec

F64 = NDArray[np.float64]


def _tail(state: State | None, key: str) -> F64:
    if state is None:
        return np.empty(0, dtype=np.float64)
    return np.array(state.get(key, []), dtype=np.float64)


def _windows_close(
    close: F64, state: State | None, n: int
) -> tuple[NDArray[np.float64], F64, State]:
    """Windows ending at each new bar (NaN rows where history is short)."""
    tail = _tail(state, "tail_close")
    full = np.concatenate([tail, close])
    m = len(close)
    rows = np.full((m, n), np.nan, dtype=np.float64)
    if len(full) >= n:
        w = sliding_window_view(full, n)  # w[k] ends at full[k + n - 1]
        # new bar i sits at full[len(tail) + i]
        first = max(0, n - 1 - len(tail))  # first new bar with a full window
        rows[first:] = w[len(tail) + first - (n - 1) :]
    keep = full[max(0, len(full) - (n - 1)) :]
    return rows, full, {"tail_close": [float(v) for v in keep]}


def sma(rs: ResolvedSpec, x: KernelInput, state: State | None) -> tuple[dict[str, F64], State]:
    n = int(rs.params["n"])
    rows, _, new = _windows_close(x.close, state, n)
    return {"value": rows.mean(axis=-1)}, new


def bbands(rs: ResolvedSpec, x: KernelInput, state: State | None) -> tuple[dict[str, F64], State]:
    n = int(rs.params["n"])
    k = float(rs.params["k"])
    rows, _, new = _windows_close(x.close, state, n)
    mid = rows.mean(axis=-1)
    sd = rows.std(axis=-1, ddof=0)
    return {"mid": mid, "upper": mid + k * sd, "lower": mid - k * sd}, new


def relvol(rs: ResolvedSpec, x: KernelInput, state: State | None) -> tuple[dict[str, F64], State]:
    """Volume over the mean of the n most recent non-missing volumes before the bar."""
    n = int(rs.params["n"])
    tail = _tail(state, "tail_volume")  # the last n non-missing volumes seen so far
    valid_new = ~x.volume_missing
    pool = np.concatenate([tail, x.volume[valid_new]])
    # valid volumes strictly before each new bar
    before = len(tail) + np.cumsum(valid_new) - valid_new
    out = np.full(len(x.volume), np.nan, dtype=np.float64)
    if len(pool) >= n:
        windows = sliding_window_view(pool, n)  # windows[k] covers pool[k:k+n]
        ok = (before >= n) & valid_new
        idx = np.nonzero(ok)[0]
        mean = windows[before[idx] - n].mean(axis=-1)
        with np.errstate(invalid="ignore", divide="ignore"):
            val = x.volume[idx] / mean
        out[idx] = np.where(mean != 0, val, np.nan)
    return {"value": out}, {"tail_volume": [float(v) for v in pool[max(0, len(pool) - n) :]]}


def _roll(new: F64, tail: F64, n: int) -> tuple[F64, F64]:
    """Windows of length n ending at each new value, given the tail carried from before.

    Rows are NaN where fewer than n values (tail included) exist. Returns the rows and the new
    tail (the last n-1 values).
    """
    full = np.concatenate([tail, new])
    rows = np.full((len(new), n), np.nan, dtype=np.float64)
    if len(full) >= n:
        w = sliding_window_view(full, n)
        first = max(0, n - 1 - len(tail))
        rows[first:] = w[len(tail) + first - (n - 1) :]
    return rows, full[max(0, len(full) - (n - 1)) :]


def _floats(a: F64) -> list[float]:
    return [float(v) for v in a]


def _range(rows_h: F64, rows_l: F64) -> tuple[F64, F64, F64]:
    """Highest high, lowest low and their span (NaN while incomplete; 0 when flat)."""
    hh = rows_h.max(axis=-1)
    ll = rows_l.min(axis=-1)
    return hh, ll, hh - ll


def stoch(rs: ResolvedSpec, x: KernelInput, state: State | None) -> tuple[dict[str, F64], State]:
    """%K = SMA(k) of raw %K over n bars; %D = SMA(d) of %K. A flat window makes raw %K, and
    every smoothing window containing it, NaN. Lookback is n + k + d - 3 bars."""
    n, k, d = int(rs.params["n"]), int(rs.params["k"]), int(rs.params["d"])
    rows_h, keep_h = _roll(x.high, _tail(state, "tail_high"), n)
    rows_l, keep_l = _roll(x.low, _tail(state, "tail_low"), n)
    _, keep_c = _roll(x.close, _tail(state, "tail_close"), n)
    hh, ll, span = _range(rows_h, rows_l)
    with np.errstate(invalid="ignore", divide="ignore"):
        raw = np.where(span > 0.0, 100.0 * (x.close - ll) / span, np.nan)
    rows_r, keep_r = _roll(raw, _tail(state, "tail_raw"), k)
    pct_k = rows_r.mean(axis=-1)
    rows_k, keep_k = _roll(pct_k, _tail(state, "tail_k"), d)
    pct_d = rows_k.mean(axis=-1)
    new: State = {
        "tail_high": _floats(keep_h),
        "tail_low": _floats(keep_l),
        "tail_close": _floats(keep_c),
        "tail_raw": _floats(keep_r),
        "tail_k": _floats(keep_k),
    }
    return {"k": pct_k, "d": pct_d}, new


def willr(rs: ResolvedSpec, x: KernelInput, state: State | None) -> tuple[dict[str, F64], State]:
    n = int(rs.params["n"])
    rows_h, keep_h = _roll(x.high, _tail(state, "tail_high"), n)
    rows_l, keep_l = _roll(x.low, _tail(state, "tail_low"), n)
    hh, ll, span = _range(rows_h, rows_l)
    with np.errstate(invalid="ignore", divide="ignore"):
        out = np.where(span > 0.0, -100.0 * (hh - x.close) / span, np.nan)
    return {"value": out}, {"tail_high": _floats(keep_h), "tail_low": _floats(keep_l)}


def roc(rs: ResolvedSpec, x: KernelInput, state: State | None) -> tuple[dict[str, F64], State]:
    """100 * (C / C[n] - 1); needs the n-th previous close, so n values are carried."""
    n = int(rs.params["n"])
    rows, keep = _roll(x.close, _tail(state, "tail_close"), n + 1)
    base = rows[:, 0]
    with np.errstate(invalid="ignore", divide="ignore"):
        out = np.where(base != 0.0, 100.0 * (x.close / base - 1.0), np.nan)
    return {"value": out}, {"tail_close": _floats(keep)}


def cci(rs: ResolvedSpec, x: KernelInput, state: State | None) -> tuple[dict[str, F64], State]:
    """(TP - SMA(TP)) / (0.015 * mean absolute deviation about the window mean)."""
    n = int(rs.params["n"])
    tp = (x.high + x.low + x.close) / 3.0
    rows, keep = _roll(tp, _tail(state, "tail_tp"), n)
    mean = rows.mean(axis=-1)
    mad = np.abs(rows - mean[:, None]).mean(axis=-1)
    flat = rows.max(axis=-1) == rows.min(axis=-1)  # rounding must not turn a flat window into noise
    with np.errstate(invalid="ignore", divide="ignore"):
        out = np.where((mad > 0.0) & ~flat, (tp - mean) / (0.015 * mad), np.nan)
    return {"value": out}, {"tail_tp": _floats(keep)}
