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
