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
    out, tail_out = _relvol_values(x, _tail(state, "tail_volume"), int(rs.params["n"]))
    return {"value": out}, {"tail_volume": tail_out}


def _relvol_values(x: KernelInput, tail: F64, n: int) -> tuple[F64, list[float]]:
    """Relative volume of each bar over `tail` (the last n non-missing volumes seen so far) and
    the new tail."""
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
        with np.errstate(invalid="ignore", divide="ignore", over="ignore"):
            val = x.volume[idx] / mean
        out[idx] = np.where(mean != 0, val, np.nan)
    return out, [float(v) for v in pool[max(0, len(pool) - n) :]]


def relvol_tod(
    rs: ResolvedSpec, x: KernelInput, state: State | None
) -> tuple[dict[str, F64], State]:
    """Volume over the mean volume of the same time-of-day slot on the n previous days.

    Each slot keeps its own last n non-missing volumes (the current bar is excluded from its
    own mean). Null until the slot holds n earlier volumes, on a missing-volume bar, or when
    the slot's mean is zero. Slots a session never visits (early closes, halts) simply have
    no new entry that day.
    """
    n = int(rs.params["n"])
    slots: dict[int, list[float]] = {
        int(k): [float(v) for v in vals] for k, vals in (state or {}).get("slots", {}).items()
    }
    out = np.full(len(x.volume), np.nan, dtype=np.float64)
    for i in range(len(x.volume)):
        if x.volume_missing[i]:
            continue
        hist = slots.setdefault(int(x.slot[i]), [])
        vol = float(x.volume[i])
        if len(hist) >= n:
            mean = float(np.array(hist, dtype=np.float64).mean())
            if mean != 0.0:
                out[i] = vol / mean
        hist.append(vol)
        del hist[: max(0, len(hist) - n)]
    return {"value": out}, {"slots": {str(k): v for k, v in slots.items()}}


def pv_flow(rs: ResolvedSpec, x: KernelInput, state: State | None) -> tuple[dict[str, F64], State]:
    """Signed volume over total volume across the n most recent usable bars.

    A bar's signed volume is sign(close - previous close) * volume. A missing-volume bar, and
    the very first bar (no previous close), are null and never enter the window. `div` is +1
    when the close rose over the window while flow is not positive, -1 when it fell while flow
    is not negative, else 0; the close change runs from the previous close of the window's
    oldest bar to the current close.
    """
    n = int(rs.params["n"])
    sg = _tail(state, "tail_signed").tolist()
    vl = _tail(state, "tail_volume").tolist()
    pv = _tail(state, "tail_prev").tolist()
    last = float(state["last_close"]) if state is not None and "last_close" in state else np.nan
    m = len(x.close)
    flow = np.full(m, np.nan, dtype=np.float64)
    div = np.full(m, np.nan, dtype=np.float64)
    for i in range(m):
        close = float(x.close[i])
        prev, last = last, close
        if x.volume_missing[i] or np.isnan(prev):
            continue
        vol = float(x.volume[i])
        step = close - prev
        sg.append(vol if step > 0.0 else -vol if step < 0.0 else 0.0)
        vl.append(vol)
        pv.append(prev)
        del sg[: max(0, len(sg) - n)], vl[: max(0, len(vl) - n)], pv[: max(0, len(pv) - n)]
        if len(vl) < n:
            continue
        total = float(np.array(vl, dtype=np.float64).sum())
        if total <= 0.0:
            continue
        f = float(np.array(sg, dtype=np.float64).sum()) / total
        change = close - pv[0]
        flow[i] = f
        div[i] = 1.0 if change > 0.0 and f <= 0.0 else -1.0 if change < 0.0 and f >= 0.0 else 0.0
    new: State = {"tail_signed": sg, "tail_volume": vl, "tail_prev": pv, "last_close": last}
    return {"flow": flow, "div": div}, new


def breakout(rs: ResolvedSpec, x: KernelInput, state: State | None) -> tuple[dict[str, F64], State]:
    """Close beyond the highest high (+1) or lowest low (-1) of the previous n bars.

    The current bar is not part of its own window, and equality is not a breakout. `value` is
    the bar's relative volume over the previous rv non-missing volumes (as `relvol`), kept only
    on breakout bars. `dir` is null for the first n bars.
    """
    n, rv = int(rs.params["n"]), int(rs.params["rv"])
    rows_h, keep_h = _roll(x.high, _tail(state, "tail_high"), n + 1)
    rows_l, keep_l = _roll(x.low, _tail(state, "tail_low"), n + 1)
    hh = rows_h[:, :-1].max(axis=-1)  # a NaN row (short history) stays NaN
    ll = rows_l[:, :-1].min(axis=-1)
    direction = np.where(x.close > hh, 1.0, np.where(x.close < ll, -1.0, 0.0))
    direction = np.where(np.isnan(hh) | np.isnan(ll), np.nan, direction)
    rel, keep_v = _relvol_values(x, _tail(state, "tail_volume"), rv)
    value = np.where(np.nan_to_num(direction) != 0.0, rel, np.nan)
    new: State = {
        "tail_high": _floats(keep_h),
        "tail_low": _floats(keep_l),
        "tail_volume": keep_v,
    }
    return {"value": value, "dir": direction}, new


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


def cmf(rs: ResolvedSpec, x: KernelInput, state: State | None) -> tuple[dict[str, F64], State]:
    """Sum(CLV * volume) / sum(volume) over n bars; CLV is 0 on a flat bar (H = L).

    Null while the window holds a missing-volume bar, or when its volume sums to zero.
    """
    n = int(rs.params["n"])
    span = x.high - x.low
    with np.errstate(invalid="ignore", divide="ignore"):
        clv = np.where(span > 0.0, ((x.close - x.low) - (x.high - x.close)) / span, 0.0)
    rows_f, keep_f = _roll(clv * x.volume, _tail(state, "tail_flow"), n)
    rows_v, keep_v = _roll(x.volume, _tail(state, "tail_volume"), n)
    rows_m, keep_m = _roll(x.volume_missing.astype(np.float64), _tail(state, "tail_missing"), n)
    total = rows_v.sum(axis=-1)
    with np.errstate(invalid="ignore", divide="ignore"):
        out = np.where(total > 0.0, rows_f.sum(axis=-1) / total, np.nan)
    out = np.where(rows_m.max(axis=-1) > 0.0, np.nan, out)  # a NaN window row stays NaN
    new: State = {
        "tail_flow": _floats(keep_f),
        "tail_volume": _floats(keep_v),
        "tail_missing": _floats(keep_m),
    }
    return {"value": out}, new


def mfi(rs: ResolvedSpec, x: KernelInput, state: State | None) -> tuple[dict[str, F64], State]:
    """100 - 100 / (1 + positive / negative money flow) over n flows (n + 1 bars).

    A bar's raw flow (typical price * volume) is positive or negative by its typical price
    against the previous bar's. No negative flow with some positive gives 100; no flow at all,
    a missing-volume bar in the n + 1 bars, or a short window give null.
    """
    n = int(rs.params["n"])
    tp = (x.high + x.low + x.close) / 3.0
    rows_t, keep_t = _roll(tp, _tail(state, "tail_tp"), n + 1)
    rows_f, keep_f = _roll(tp * x.volume, _tail(state, "tail_flow"), n + 1)
    rows_m, keep_m = _roll(x.volume_missing.astype(np.float64), _tail(state, "tail_missing"), n + 1)
    step = np.diff(rows_t, axis=-1)
    flow = rows_f[:, 1:]
    pos = np.where(step > 0.0, flow, 0.0).sum(axis=-1)
    neg = np.where(step < 0.0, flow, 0.0).sum(axis=-1)
    with np.errstate(invalid="ignore", divide="ignore", over="ignore"):
        out = np.where(
            neg > 0.0, 100.0 - 100.0 / (1.0 + pos / neg), np.where(pos > 0.0, 100.0, np.nan)
        )
    out = np.where(np.isnan(rows_t[:, 0]) | (rows_m.max(axis=-1) > 0.0), np.nan, out)
    new: State = {
        "tail_tp": _floats(keep_t),
        "tail_flow": _floats(keep_f),
        "tail_missing": _floats(keep_m),
    }
    return {"value": out}, new


def hv(rs: ResolvedSpec, x: KernelInput, state: State | None) -> tuple[dict[str, F64], State]:
    """Sample stdev (ddof=1) of the last n log returns, annualised: * sqrt(bars/year) * 100.

    A constant series has zero volatility (defined), not null. The previous close is carried.
    """
    n = int(rs.params["n"])
    prev = np.empty(len(x.close), dtype=np.float64)
    if len(x.close):
        last = float(state["last_close"]) if state is not None and "last_close" in state else np.nan
        prev[0] = last
        prev[1:] = x.close[:-1]
    with np.errstate(invalid="ignore", divide="ignore"):
        ret = np.log(x.close / prev)
    rows, keep = _roll(ret, _tail(state, "tail_ret"), n)
    with np.errstate(invalid="ignore"):
        out = rows.std(axis=-1, ddof=1) * (np.sqrt(x.periods_per_year) * 100.0)
    last_close = (
        float(x.close[-1])
        if len(x.close)
        else (float(state["last_close"]) if state is not None and "last_close" in state else np.nan)
    )
    return {"value": out}, {"tail_ret": _floats(keep), "last_close": last_close}


def ichimoku(rs: ResolvedSpec, x: KernelInput, state: State | None) -> tuple[dict[str, F64], State]:
    """Midpoints of the highest high and lowest low over three windows, all unshifted.

    tenkan and kijun are (HH + LL) / 2 over their windows, senkou A is their mean, senkou B the
    midpoint over its own window, and chikou is the close itself. The chart applies the
    displacement by bar index, so each value belongs to the bar it is computed on.
    """
    tail_h = _tail(state, "tail_high")
    tail_l = _tail(state, "tail_low")

    def mid(n: int) -> F64:
        rows_h, _ = _roll(x.high, tail_h, n)
        rows_l, _ = _roll(x.low, tail_l, n)
        return np.asarray((rows_h.max(axis=-1) + rows_l.min(axis=-1)) / 2.0, dtype=np.float64)

    nt, nk, nb = int(rs.params["tenkan"]), int(rs.params["kijun"]), int(rs.params["senkou_b"])
    tenkan, kijun = mid(nt), mid(nk)
    w = max(nt, nk, nb)
    _, keep_h = _roll(x.high, tail_h, w)
    _, keep_l = _roll(x.low, tail_l, w)
    out = {
        "tenkan": tenkan,
        "kijun": kijun,
        "senkou_a": (tenkan + kijun) / 2.0,
        "senkou_b": mid(nb),
        "chikou": x.close.copy(),
    }
    return out, {"tail_high": _floats(keep_h), "tail_low": _floats(keep_l)}


def swing(rs: ResolvedSpec, x: KernelInput, state: State | None) -> tuple[dict[str, F64], State]:
    """Swing pivots, emitted at the bar that confirms them (the pivot bar plus k).

    At bar i the kernel decides bar j = i - k: a pivot high when its high is strictly above the
    k highs before it and at or above the k highs after it (equal highs give one pivot, the
    first); a pivot low symmetrically. `high` and `low` carry the pivot bar's own price, never
    the confirmation bar's. `lag` is k on every bar from index 2k (the first bar that can
    confirm anything), else null. The state is the last 2k highs and lows.
    """
    k = int(rs.params["k"])
    th, tl = _tail(state, "tail_high"), _tail(state, "tail_low")
    fh, fl = np.concatenate([th, x.high]), np.concatenate([tl, x.low])
    m, t = len(x.high), len(th)
    out_h = np.full(m, np.nan, dtype=np.float64)
    out_l = np.full(m, np.nan, dtype=np.float64)
    lag = np.full(m, np.nan, dtype=np.float64)
    if len(fh) > 2 * k:
        # p indexes the combined array; the tail holds all history until 2k bars exist, then
        # exactly 2k, so p >= 2k is the same test as a global index >= 2k.
        p = np.arange(max(t, 2 * k), len(fh))
        a = p - t  # index into the new bars
        win_h = sliding_window_view(fh, 2 * k + 1)[p - 2 * k]  # bars p-2k .. p
        win_l = sliding_window_view(fl, 2 * k + 1)[p - 2 * k]
        piv_h, piv_l = win_h[:, k], win_l[:, k]
        is_h = (piv_h > win_h[:, :k].max(axis=-1)) & (piv_h >= win_h[:, k + 1 :].max(axis=-1))
        is_l = (piv_l < win_l[:, :k].min(axis=-1)) & (piv_l <= win_l[:, k + 1 :].min(axis=-1))
        out_h[a] = np.where(is_h, piv_h, np.nan)
        out_l[a] = np.where(is_l, piv_l, np.nan)
        lag[a] = float(k)
    keep = 2 * k
    new: State = {
        "tail_high": _floats(fh[max(0, len(fh) - keep) :]),
        "tail_low": _floats(fl[max(0, len(fl) - keep) :]),
    }
    return {"high": out_h, "low": out_l, "lag": lag}, new
