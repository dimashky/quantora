"""Recursive and anchored kernels: pure-Python loops over float lists (ruling R1).

Each kernel is a fixed-order scalar recurrence whose whole state is a few floats, so a run
split at any bar and resumed from the carried state is bit-identical to one run. Sums are
accumulated in order and never maintained by running subtraction. NaN means null.
"""

import math

import numpy as np
from numpy.typing import NDArray

from quantora_engine.analysis.kernels.state import KernelInput, State
from quantora_engine.analysis.registry import ResolvedSpec

F64 = NDArray[np.float64]
_NAN = math.nan


def _arr(v: list[float]) -> F64:
    return np.array(v, dtype=np.float64)


def _ema_state(state: State | None) -> tuple[int, float, float]:
    if state is None:
        return 0, 0.0, _NAN
    return int(state["count"]), float(state["sum"]), float(state["value"])


def _ema_run(
    xs: list[float], n: int, count: int, total: float, value: float
) -> tuple[list[float], int, float, float]:
    """EMA seeded with the SMA of the first n values, then alpha = 2 / (n + 1)."""
    a = 2.0 / (n + 1)
    out = [_NAN] * len(xs)
    for i, x in enumerate(xs):
        if count < n:
            total = total + x
            count += 1
            if count == n:
                value = total / n
                out[i] = value
        else:
            value = value + a * (x - value)
            out[i] = value
    return out, count, total, value


def ema(rs: ResolvedSpec, x: KernelInput, state: State | None) -> tuple[dict[str, F64], State]:
    n = int(rs.params["n"])
    count, total, value = _ema_state(state)
    out, count, total, value = _ema_run(x.close.tolist(), n, count, total, value)
    return {"value": _arr(out)}, {"count": count, "sum": total, "value": value}


def rsi(rs: ResolvedSpec, x: KernelInput, state: State | None) -> tuple[dict[str, F64], State]:
    """Wilder RSI: the first n changes seed the averages; 100 when no losses and some gain."""
    n = int(rs.params["n"])
    s = state or {}
    prev = float(s.get("prev_close", _NAN))
    count = int(s.get("count", 0))
    ag = float(s.get("avg_gain", 0.0))
    al = float(s.get("avg_loss", 0.0))
    sg = float(s.get("seed_gain", 0.0))
    sl_ = float(s.get("seed_loss", 0.0))
    xs = x.close.tolist()
    out = [_NAN] * len(xs)
    nm1 = n - 1
    for i, c in enumerate(xs):
        if prev == prev:  # not NaN: there is a change to account for
            d = c - prev
            g = d if d > 0.0 else 0.0
            ls = -d if d < 0.0 else 0.0
            if count < n:
                sg = sg + g
                sl_ = sl_ + ls
                count += 1
                if count == n:
                    ag = sg / n
                    al = sl_ / n
                else:
                    prev = c
                    continue
            else:
                ag = (ag * nm1 + g) / n
                al = (al * nm1 + ls) / n
            if al == 0.0:
                out[i] = 100.0 if ag > 0.0 else _NAN
            else:
                out[i] = 100.0 - 100.0 / (1.0 + ag / al)
        prev = c
    new: State = {
        "prev_close": prev,
        "count": count,
        "avg_gain": ag,
        "avg_loss": al,
        "seed_gain": sg,
        "seed_loss": sl_,
    }
    return {"value": _arr(out)}, new


def macd(rs: ResolvedSpec, x: KernelInput, state: State | None) -> tuple[dict[str, F64], State]:
    fast = int(rs.params["fast"])
    slow = int(rs.params["slow"])
    sig = int(rs.params["signal"])
    s = state or {}
    fc, ft, fv = _ema_state(s.get("fast"))
    sc, st_, sv = _ema_state(s.get("slow"))
    gc, gt, gv = _ema_state(s.get("signal"))
    xs = x.close.tolist()
    m = len(xs)
    fo, fc, ft, fv = _ema_run(xs, fast, fc, ft, fv)
    so, sc, st_, sv = _ema_run(xs, slow, sc, st_, sv)
    line = [_NAN] * m
    for i in range(m):
        if so[i] == so[i]:  # slow is valid (and, as fast < slow, so is fast)
            line[i] = fo[i] - so[i]
    # The signal line runs over the valid macd values only, in order.
    valid = [i for i in range(m) if line[i] == line[i]]
    sig_vals, gc, gt, gv = _ema_run([line[i] for i in valid], sig, gc, gt, gv)
    signal = [_NAN] * m
    hist = [_NAN] * m
    for j, i in enumerate(valid):
        signal[i] = sig_vals[j]
        if sig_vals[j] == sig_vals[j]:
            hist[i] = line[i] - sig_vals[j]
    new: State = {
        "fast": {"count": fc, "sum": ft, "value": fv},
        "slow": {"count": sc, "sum": st_, "value": sv},
        "signal": {"count": gc, "sum": gt, "value": gv},
    }
    return {"macd": _arr(line), "signal": _arr(signal), "hist": _arr(hist)}, new


def atr(rs: ResolvedSpec, x: KernelInput, state: State | None) -> tuple[dict[str, F64], State]:
    """Wilder smoothing of the true range, seeded by the mean of the first n true ranges."""
    n = int(rs.params["n"])
    s = state or {}
    prev = float(s.get("prev_close", _NAN))
    count = int(s.get("count", 0))
    value = float(s.get("value", _NAN))
    seed = float(s.get("seed_sum", 0.0))
    hs = x.high.tolist()
    ls = x.low.tolist()
    cs = x.close.tolist()
    out = [_NAN] * len(cs)
    nm1 = n - 1
    for i in range(len(cs)):
        h = hs[i]
        lo = ls[i]
        tr = h - lo
        if prev == prev:
            t2 = abs(h - prev)
            t3 = abs(lo - prev)
            if t2 > tr:
                tr = t2
            if t3 > tr:
                tr = t3
        prev = cs[i]
        if count < n:
            seed = seed + tr
            count += 1
            if count == n:
                value = seed / n
                out[i] = value
        else:
            value = (value * nm1 + tr) / n
            out[i] = value
    new: State = {"prev_close": prev, "count": count, "value": value, "seed_sum": seed}
    return {"value": _arr(out)}, new


def obv(rs: ResolvedSpec, x: KernelInput, state: State | None) -> tuple[dict[str, F64], State]:
    """Cumulative signed volume; restarts at 0 on the first bar after a missing-volume bar."""
    s = state or {}
    value = float(s.get("value", 0.0))
    prev = float(s.get("prev_close", _NAN))
    after_missing = bool(s.get("after_missing", False))
    cs = x.close.tolist()
    vs = x.volume.tolist()
    miss = x.volume_missing.tolist()
    out = [_NAN] * len(cs)
    restart = [0.0] * len(cs)
    for i, c in enumerate(cs):
        if miss[i]:
            after_missing = True
            prev = c
            continue
        if after_missing:
            value = 0.0
            restart[i] = 1.0
            after_missing = False
        elif prev == prev:
            if c > prev:
                value = value + vs[i]
            elif c < prev:
                value = value - vs[i]
        prev = c
        out[i] = value
    new: State = {"value": value, "prev_close": prev, "after_missing": after_missing}
    return {"value": _arr(out), "restart": _arr(restart)}, new


def vwap(rs: ResolvedSpec, x: KernelInput, state: State | None) -> tuple[dict[str, F64], State]:
    """Anchored VWAP over typical price; resets when the anchor changes."""
    s = state or {}
    anchor = s.get("anchor")
    cum_pv = float(s.get("cum_pv", 0.0))
    cum_v = float(s.get("cum_v", 0.0))
    hs = x.high.tolist()
    ls = x.low.tolist()
    cs = x.close.tolist()
    vs = x.volume.tolist()
    miss = x.volume_missing.tolist()
    an = x.anchor.tolist()
    out = [_NAN] * len(cs)
    for i in range(len(cs)):
        if an[i] != anchor:
            anchor = an[i]
            cum_pv = 0.0
            cum_v = 0.0
        if miss[i]:
            continue
        v = vs[i]
        cum_pv = cum_pv + (hs[i] + ls[i] + cs[i]) / 3.0 * v
        cum_v = cum_v + v
        if cum_v != 0.0:
            out[i] = cum_pv / cum_v
    new: State = {"anchor": anchor, "cum_pv": cum_pv, "cum_v": cum_v}
    return {"value": _arr(out)}, new
