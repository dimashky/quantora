"""Recursive and anchored kernels: pure-Python loops over float lists (ruling R1).

Each kernel is a fixed-order scalar recurrence whose whole state is a few floats, so a run
split at any bar and resumed from the carried state is bit-identical to one run. Sums are
accumulated in order and never maintained by running subtraction. NaN means null.
"""

import math

import numpy as np
from numpy.typing import NDArray

from quantora_engine.analysis.kernels.rolling import _floats, _roll, _tail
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


def _rsi_run(xs: list[float], n: int, state: State | None) -> tuple[list[float], State]:
    """Wilder RSI: the first n changes seed the averages; 100 when no losses and some gain."""
    s = state or {}
    prev = float(s.get("prev_close", _NAN))
    count = int(s.get("count", 0))
    ag = float(s.get("avg_gain", 0.0))
    al = float(s.get("avg_loss", 0.0))
    sg = float(s.get("seed_gain", 0.0))
    sl_ = float(s.get("seed_loss", 0.0))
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
    return out, new


def rsi(rs: ResolvedSpec, x: KernelInput, state: State | None) -> tuple[dict[str, F64], State]:
    """Wilder RSI: the first n changes seed the averages; 100 when no losses and some gain."""
    out, new = _rsi_run(x.close.tolist(), int(rs.params["n"]), state)
    return {"value": _arr(out)}, new


def stochrsi(rs: ResolvedSpec, x: KernelInput, state: State | None) -> tuple[dict[str, F64], State]:
    """Stochastic RSI: (RSI - min) / (max - min) * 100 over `stoch` RSI values, then %K = SMA(k)
    and %D = SMA(d) of %K. A flat RSI window (max == min), or any null RSI in it, gives null,
    and so does every smoothing window containing that null.
    """
    n_rsi = int(rs.params["rsi"])
    n_st = int(rs.params["stoch"])
    k = int(rs.params["k"])
    d = int(rs.params["d"])
    s = state or {}
    r_out, r_state = _rsi_run(x.close.tolist(), n_rsi, s.get("rsi"))
    r = _arr(r_out)
    rows, keep_r = _roll(r, _tail(s, "tail_rsi"), n_st)
    hi = rows.max(axis=-1)
    lo = rows.min(axis=-1)
    span = hi - lo
    with np.errstate(invalid="ignore", divide="ignore"):
        raw = np.where(span > 0.0, 100.0 * (r - lo) / span, np.nan)
    rows_r, keep_raw = _roll(raw, _tail(s, "tail_raw"), k)
    pct_k = rows_r.mean(axis=-1)
    rows_k, keep_k = _roll(pct_k, _tail(s, "tail_k"), d)
    pct_d = rows_k.mean(axis=-1)
    new: State = {
        "rsi": r_state,
        "tail_rsi": _floats(keep_r),
        "tail_raw": _floats(keep_raw),
        "tail_k": _floats(keep_k),
    }
    return {"k": pct_k, "d": pct_d}, new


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


def _atr_state(state: State | None) -> tuple[float, int, float, float]:
    s = state or {}
    return (
        float(s.get("prev_close", _NAN)),
        int(s.get("count", 0)),
        float(s.get("value", _NAN)),
        float(s.get("seed_sum", 0.0)),
    )


def _atr_run(
    hs: list[float],
    ls: list[float],
    cs: list[float],
    n: int,
    st_: tuple[float, int, float, float],
) -> tuple[list[float], State]:
    """Wilder smoothing of the true range, seeded by the mean of the first n true ranges."""
    prev, count, value, seed = st_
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
    return out, {"prev_close": prev, "count": count, "value": value, "seed_sum": seed}


def atr(rs: ResolvedSpec, x: KernelInput, state: State | None) -> tuple[dict[str, F64], State]:
    """Wilder smoothing of the true range, seeded by the mean of the first n true ranges."""
    n = int(rs.params["n"])
    out, new = _atr_run(x.high.tolist(), x.low.tolist(), x.close.tolist(), n, _atr_state(state))
    return {"value": _arr(out)}, new


def adx(rs: ResolvedSpec, x: KernelInput, state: State | None) -> tuple[dict[str, F64], State]:
    """Wilder ADX. The first n bar-to-bar changes seed the smoothed +DM, -DM and true range
    (their means), so the DIs start on bar n; ADX is the Wilder average seeded by the mean of the
    first n DX values, so it starts on bar 2n - 1. DI and DX are undefined (null) while the
    smoothed true range is 0, and an undefined DX is left out of the ADX seed and recursion.
    """
    n = int(rs.params["n"])
    s = state or {}
    ph = float(s.get("prev_high", _NAN))
    pl = float(s.get("prev_low", _NAN))
    pc = float(s.get("prev_close", _NAN))
    count = int(s.get("count", 0))
    a_tr = float(s.get("seed_tr", 0.0))
    a_p = float(s.get("seed_pdm", 0.0))
    a_m = float(s.get("seed_mdm", 0.0))
    s_tr = float(s.get("sm_tr", 0.0))
    s_p = float(s.get("sm_pdm", 0.0))
    s_m = float(s.get("sm_mdm", 0.0))
    dxc = int(s.get("dx_count", 0))
    dxs = float(s.get("dx_sum", 0.0))
    adx_v = float(s.get("adx", _NAN))
    hs = x.high.tolist()
    ls = x.low.tolist()
    cs = x.close.tolist()
    m = len(cs)
    o_adx = [_NAN] * m
    o_p = [_NAN] * m
    o_m = [_NAN] * m
    nm1 = n - 1
    for i in range(m):
        h = hs[i]
        lo = ls[i]
        c = cs[i]
        if pc == pc:  # there is a previous bar to compare with
            tr = h - lo
            t2 = abs(h - pc)
            t3 = abs(lo - pc)
            if t2 > tr:
                tr = t2
            if t3 > tr:
                tr = t3
            up = h - ph
            dn = pl - lo
            pdm = up if (up > dn and up > 0.0) else 0.0
            mdm = dn if (dn > up and dn > 0.0) else 0.0
            ready = False
            if count < n:
                a_tr = a_tr + tr
                a_p = a_p + pdm
                a_m = a_m + mdm
                count += 1
                if count == n:
                    s_tr = a_tr / n
                    s_p = a_p / n
                    s_m = a_m / n
                    ready = True
            else:
                s_tr = (s_tr * nm1 + tr) / n
                s_p = (s_p * nm1 + pdm) / n
                s_m = (s_m * nm1 + mdm) / n
                ready = True
            if ready and s_tr > 0.0:
                pdi = 100.0 * s_p / s_tr
                mdi = 100.0 * s_m / s_tr
                o_p[i] = pdi
                o_m[i] = mdi
                tot = pdi + mdi
                dx = 100.0 * abs(pdi - mdi) / tot if tot > 0.0 else 0.0
                if dxc < n:
                    dxs = dxs + dx
                    dxc += 1
                    if dxc == n:
                        adx_v = dxs / n
                        o_adx[i] = adx_v
                else:
                    adx_v = (adx_v * nm1 + dx) / n
                    o_adx[i] = adx_v
        ph = h
        pl = lo
        pc = c
    new: State = {
        "prev_high": ph,
        "prev_low": pl,
        "prev_close": pc,
        "count": count,
        "seed_tr": a_tr,
        "seed_pdm": a_p,
        "seed_mdm": a_m,
        "sm_tr": s_tr,
        "sm_pdm": s_p,
        "sm_mdm": s_m,
        "dx_count": dxc,
        "dx_sum": dxs,
        "adx": adx_v,
    }
    return {"adx": _arr(o_adx), "plus_di": _arr(o_p), "minus_di": _arr(o_m)}, new


def supertrend(
    rs: ResolvedSpec, x: KernelInput, state: State | None
) -> tuple[dict[str, F64], State]:
    """Supertrend over a Wilder ATR(n): bands hl2 -/+ mult*ATR with the standard final-band carry.

    The first bar with an ATR starts in an up-trend; afterwards the trend flips up when the close
    is above the final upper band and down when it is below the final lower band. `direction`
    is +1 / -1 (a float column, not a flag).
    """
    n = int(rs.params["n"])
    mult = float(rs.params["mult"])
    s = state or {}
    fu = float(s.get("final_upper", _NAN))
    fl = float(s.get("final_lower", _NAN))
    pc = float(s.get("prev_close", _NAN))
    direction = float(s.get("direction", _NAN))
    hs = x.high.tolist()
    ls = x.low.tolist()
    cs = x.close.tolist()
    atrs, atr_new = _atr_run(hs, ls, cs, n, _atr_state(s.get("atr")))
    m = len(cs)
    val = [_NAN] * m
    dirs = [_NAN] * m
    for i in range(m):
        a = atrs[i]
        c = cs[i]
        if a == a:
            mid = (hs[i] + ls[i]) / 2.0
            bu = mid + mult * a
            bl = mid - mult * a
            if direction != direction:  # first bar with an ATR
                fu = bu
                fl = bl
                direction = 1.0
            else:
                fu = bu if (bu < fu or pc > fu) else fu
                fl = bl if (bl > fl or pc < fl) else fl
                if direction > 0.0:
                    if c < fl:
                        direction = -1.0
                elif c > fu:
                    direction = 1.0
            val[i] = fl if direction > 0.0 else fu
            dirs[i] = direction
        pc = c
    new: State = {
        "atr": atr_new,
        "final_upper": fu,
        "final_lower": fl,
        "prev_close": pc,
        "direction": direction,
    }
    return {"value": _arr(val), "direction": _arr(dirs)}, new


def keltner(rs: ResolvedSpec, x: KernelInput, state: State | None) -> tuple[dict[str, F64], State]:
    """EMA(close) +/- mult * Wilder ATR; null until both are valid."""
    ne = int(rs.params["ema"])
    na = int(rs.params["atr"])
    mult = float(rs.params["mult"])
    s = state or {}
    cnt, tot, val = _ema_state(s.get("ema"))
    cs = x.close.tolist()
    mids, cnt, tot, val = _ema_run(cs, ne, cnt, tot, val)
    atrs, atr_new = _atr_run(x.high.tolist(), x.low.tolist(), cs, na, _atr_state(s.get("atr")))
    m = len(cs)
    mid = [_NAN] * m
    up = [_NAN] * m
    lo = [_NAN] * m
    for i in range(m):
        if mids[i] == mids[i] and atrs[i] == atrs[i]:
            band = mult * atrs[i]
            mid[i] = mids[i]
            up[i] = mids[i] + band
            lo[i] = mids[i] - band
    new: State = {"ema": {"count": cnt, "sum": tot, "value": val}, "atr": atr_new}
    return {"mid": _arr(mid), "upper": _arr(up), "lower": _arr(lo)}, new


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


def ad(rs: ResolvedSpec, x: KernelInput, state: State | None) -> tuple[dict[str, F64], State]:
    """Accumulation/distribution: running sum of CLV * volume (CLV = 0 when high == low).

    Restarts at 0 on the first bar after a missing-volume bar, exactly as `obv` does; that bar
    then adds its own CLV * volume and carries `restart = 1`.
    """
    s = state or {}
    value = float(s.get("value", 0.0))
    after_missing = bool(s.get("after_missing", False))
    hs = x.high.tolist()
    ls = x.low.tolist()
    cs = x.close.tolist()
    vs = x.volume.tolist()
    miss = x.volume_missing.tolist()
    out = [_NAN] * len(cs)
    restart = [0.0] * len(cs)
    for i, c in enumerate(cs):
        if miss[i]:
            after_missing = True
            continue
        if after_missing:
            value = 0.0
            restart[i] = 1.0
            after_missing = False
        rng = hs[i] - ls[i]
        clv = ((c - ls[i]) - (hs[i] - c)) / rng if hs[i] > ls[i] else 0.0
        value = value + clv * vs[i]
        out[i] = value
    new: State = {"value": value, "after_missing": after_missing}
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
