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
    n = int(rs.params["n"])
    tvol = _tail(state, "tail_volume")
    tmiss = np.array(state.get("tail_missing", []) if state else [], dtype=np.bool_)
    vol = np.concatenate([tvol, x.volume])
    miss = np.concatenate([tmiss, x.volume_missing])
    m = len(x.volume)
    base = len(tvol)
    out = np.full(m, np.nan, dtype=np.float64)
    if len(vol) > n:
        # window for full[j] is full[j-n:j]; w[k] covers full[k:k+n], so k = j-n
        vw = sliding_window_view(vol, n)[: len(vol) - n]
        mw = sliding_window_view(miss, n)[: len(vol) - n]
        ok = ~mw.any(axis=-1)  # fewer than n valid volumes -> null
        with np.errstate(invalid="ignore", divide="ignore"):
            mean = vw.mean(axis=-1)
            val = vol[n:] / mean
        val = np.where(ok & (mean != 0) & ~miss[n:], val, np.nan)
        full_out = np.full(len(vol), np.nan, dtype=np.float64)
        full_out[n:] = val
        out = full_out[base:]
    keep = max(0, len(vol) - n)
    return {"value": out}, {
        "tail_volume": [float(v) for v in vol[keep:]],
        "tail_missing": [bool(v) for v in miss[keep:]],
    }
