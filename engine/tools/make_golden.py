"""Generate the golden indicator fixtures (run once; NOT part of CI or the project's dependencies).

    cd engine && uv run --no-project --with pandas --with numpy python tools/make_golden.py

Provenance: written independently of quantora_engine from the textbook definitions in the Phase 2A
design (section 6), using pandas ewm/rolling idioms. It imports only pandas and numpy.
Generated 2026-12-06 with python 3.12.4, pandas 3.1.2, numpy 2.5.5.
Phase 2B group A (stoch, willr, roc, cci) added the same day from design section 4, with the same
environment; the earlier columns regenerated bit-identical. Group B (cmf, mfi, hv) likewise.
Group C (adx, supertrend, keltner, ad) likewise: ADX uses Wilder's sum form (S - S/n + x) rather
than the kernel's mean form; supertrend is a hand-written band-carry loop over the pandas ATR.
Group E (stochrsi, ichimoku) likewise: stochrsi is pandas rolling min/max/mean over the pandas
RSI above; ichimoku is pandas rolling max/min midpoints (unshifted, chikou = close).
"""

from datetime import UTC, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd

HERE = Path(__file__).resolve().parent
OUT = HERE.parent / "tests" / "analysis" / "fixtures"
NY = ZoneInfo("America/New_York")
N_BARS = 400
MISSING_AT = (120, 260)  # volume missing (stored as 0)
ZERO_AT = 200  # a genuine zero-volume bar


def make_input() -> pd.DataFrame:
    """Equity-like 30m regular-session bars (13 per day), spanning a DST change."""
    rng = np.random.default_rng(20261205)
    stamps: list[int] = []
    anchors: list[int] = []
    day = datetime(2024, 3, 4, tzinfo=NY)
    while len(stamps) < N_BARS:
        if day.weekday() < 5:
            for k in range(13):
                t = day.replace(hour=9, minute=30) + pd.Timedelta(minutes=30 * k)
                t = datetime(t.year, t.month, t.day, t.hour, t.minute, tzinfo=NY)
                stamps.append(int(t.astimezone(UTC).timestamp() * 1000))
                anchors.append((day.date() - datetime(1970, 1, 1).date()).days)
        day = day + pd.Timedelta(days=1)
        day = datetime(day.year, day.month, day.day, tzinfo=NY)
    ts = np.array(stamps[:N_BARS], dtype=np.int64)
    anchor = np.array(anchors[:N_BARS], dtype=np.int64)

    close = 100.0 * np.exp(np.cumsum(rng.normal(0.0, 0.004, N_BARS)))
    open_ = np.concatenate([[100.0], close[:-1]])
    spread_up = np.abs(rng.normal(0.0, 0.002, N_BARS)) * close
    spread_dn = np.abs(rng.normal(0.0, 0.002, N_BARS)) * close
    high = np.maximum(open_, close) + spread_up
    low = np.minimum(open_, close) - spread_dn
    volume = np.round(rng.lognormal(10.0, 0.5, N_BARS))
    missing = np.zeros(N_BARS, dtype=bool)
    missing[list(MISSING_AT)] = True
    volume[missing] = 0.0
    volume[ZERO_AT] = 0.0
    return pd.DataFrame(
        {
            "ts": ts,
            "open": open_,
            "high": high,
            "low": low,
            "close": close,
            "volume": volume,
            "volume_missing": missing.astype(int),
            "anchor": anchor,
        }
    )


def seeded_ewm(values: pd.Series, n: int, alpha: float) -> pd.Series:
    """Recursive smoothing seeded with the mean of the first n valid values."""
    valid = values.dropna()
    out = pd.Series(np.nan, index=values.index)
    if len(valid) < n:
        return out
    y = valid.copy()
    y.iloc[: n - 1] = np.nan
    y.iloc[n - 1] = valid.iloc[:n].mean()
    out.loc[valid.index] = y.ewm(alpha=alpha, adjust=False).mean()
    return out


def ema(s: pd.Series, n: int) -> pd.Series:
    return seeded_ewm(s, n, 2.0 / (n + 1))


def wilder(s: pd.Series, n: int) -> pd.Series:
    return seeded_ewm(s, n, 1.0 / n)


def expected(d: pd.DataFrame) -> pd.DataFrame:
    close, high, low = d["close"], d["high"], d["low"]
    vol = d["volume"].astype(float)
    miss = d["volume_missing"].astype(bool)
    out: dict[str, pd.Series] = {}

    out["sma.value"] = close.rolling(50).mean()
    out["ema.value"] = ema(close, 20)

    mid = close.rolling(20).mean()
    sd = close.rolling(20).std(ddof=0)
    out["bbands.mid"] = mid
    out["bbands.upper"] = mid + 2.0 * sd
    out["bbands.lower"] = mid - 2.0 * sd

    chg = close.diff()
    gain = chg.clip(lower=0.0)
    loss = (-chg).clip(lower=0.0)
    gain.iloc[0] = np.nan
    loss.iloc[0] = np.nan
    ag, al = wilder(gain, 14), wilder(loss, 14)
    rsi = 100.0 - 100.0 / (1.0 + ag / al)
    rsi[(al == 0.0) & (ag > 0.0)] = 100.0
    out["rsi.value"] = rsi

    line = ema(close, 12) - ema(close, 26)
    signal = ema(line, 9)
    out["macd.macd"] = line
    out["macd.signal"] = signal
    out["macd.hist"] = line - signal

    prev = close.shift(1)
    tr = pd.concat([high - low, (high - prev).abs(), (low - prev).abs()], axis=1).max(axis=1)
    tr.iloc[0] = high.iloc[0] - low.iloc[0]  # first TR is high-low
    out["atr.value"] = wilder(tr, 14)

    # OBV: cumulative +/-volume by close direction; restarts at 0 after a missing-volume bar.
    obv = [np.nan] * len(d)
    restart = [0.0] * len(d)
    total, last_close, after_missing = 0.0, np.nan, False
    for i in range(len(d)):
        c = float(close.iloc[i])
        if miss.iloc[i]:
            after_missing, last_close = True, c
            continue
        if after_missing:
            total, restart[i], after_missing = 0.0, 1.0, False
        elif not np.isnan(last_close):
            total += float(vol.iloc[i]) * float(np.sign(c - last_close))
        last_close = c
        obv[i] = total
    out["obv.value"] = pd.Series(obv, index=d.index)
    out["obv.restart"] = pd.Series(restart, index=d.index)

    # VWAP: cumulative sum(typical price * volume) / sum(volume), reset per session anchor.
    typical = (high + low + close) / 3.0
    pv = (typical * vol).where(~miss, 0.0)
    v = vol.where(~miss, 0.0)
    vw = pv.groupby(d["anchor"]).cumsum() / v.groupby(d["anchor"]).cumsum()
    out["vwap.value"] = vw.where(~miss)

    # Relative volume: volume / mean of the previous 20 valid volumes (missing bars excluded).
    valid = vol[~miss]
    base = valid.rolling(20).mean().shift(1)
    rv = (valid / base).reindex(d.index)
    out["relvol.value"] = rv.where(~miss)

    # Phase 2B group A, defaults from the Phase 2B design (section 4): pandas rolling idioms.
    hh14, ll14 = high.rolling(14).max(), low.rolling(14).min()
    raw = 100.0 * (close - ll14) / (hh14 - ll14)
    pct_k = raw.rolling(3).mean()
    out["stoch.k"] = pct_k
    out["stoch.d"] = pct_k.rolling(3).mean()
    out["willr.value"] = -100.0 * (hh14 - close) / (hh14 - ll14)
    out["roc.value"] = 100.0 * (close / close.shift(12) - 1.0)
    tp = (high + low + close) / 3.0
    # Per-window means (not pandas' running-sum rolling mean, whose drift is amplified by the
    # cancellation in TP - mean).
    dev = tp.rolling(20).apply(lambda w: float(w[-1] - w.mean()), raw=True)
    mad = tp.rolling(20).apply(lambda w: float(np.abs(w - w.mean()).mean()), raw=True)
    out["cci.value"] = dev / (0.015 * mad)

    # Phase 2B group B. Windows are rebuilt per bar (np.sum over the window) rather than using
    # pandas' running sums, whose drift would show in the cancellation-heavy cases.
    clv = ((close - low) - (high - close)) / (high - low)
    clv = clv.where(high > low, 0.0)
    cmf = pd.Series(np.nan, index=d.index)
    mfi = pd.Series(np.nan, index=d.index)
    rmf = tp * vol
    for i in range(len(d)):
        if i >= 19 and not miss.iloc[i - 19 : i + 1].any():
            tot = float(vol.iloc[i - 19 : i + 1].sum())
            if tot > 0.0:
                cmf.iloc[i] = float((clv * vol).iloc[i - 19 : i + 1].sum()) / tot
        if i >= 14 and not miss.iloc[i - 14 : i + 1].any():
            pos = neg = 0.0
            for j in range(i - 13, i + 1):
                step = tp.iloc[j] - tp.iloc[j - 1]
                if step > 0.0:
                    pos += float(rmf.iloc[j])
                elif step < 0.0:
                    neg += float(rmf.iloc[j])
            if neg == 0.0 and pos > 0.0:
                mfi.iloc[i] = 100.0
            elif neg > 0.0:
                mfi.iloc[i] = 100.0 - 100.0 / (1.0 + pos / neg)
    out["cmf.value"] = cmf
    out["mfi.value"] = mfi
    # Historical volatility: sample stdev of 20 log returns, annualised with 252 bars/year.
    ret = np.log(close).diff()
    out["hv.value"] = ret.rolling(20).apply(lambda w: float(np.std(w, ddof=1)), raw=True) * (
        np.sqrt(252.0) * 100.0
    )

    # Phase 2B group C. ADX: Wilder sums (S <- S - S/n + x), DI = 100 * DM / TR, DX, then ADX
    # seeded by the mean of the first n DX values.
    n_adx = 14
    up, dn = high.diff(), -low.diff()
    pdm = up.where((up > dn) & (up > 0.0), 0.0)
    mdm = dn.where((dn > up) & (dn > 0.0), 0.0)
    tr_c = pd.concat([high - low, (high - prev).abs(), (low - prev).abs()], axis=1).max(axis=1)
    sums = {}
    for name, ser in (("tr", tr_c), ("p", pdm), ("m", mdm)):
        acc = [np.nan] * len(d)
        acc[n_adx] = float(ser.iloc[1 : n_adx + 1].sum())
        for i in range(n_adx + 1, len(d)):
            acc[i] = acc[i - 1] - acc[i - 1] / n_adx + float(ser.iloc[i])
        sums[name] = pd.Series(acc, index=d.index)
    pdi = 100.0 * sums["p"] / sums["tr"]
    mdi = 100.0 * sums["m"] / sums["tr"]
    dx = 100.0 * (pdi - mdi).abs() / (pdi + mdi)
    adx = pd.Series(np.nan, index=d.index)
    adx.iloc[2 * n_adx - 1] = float(dx.iloc[n_adx : 2 * n_adx].mean())
    for i in range(2 * n_adx, len(d)):
        adx.iloc[i] = (adx.iloc[i - 1] * (n_adx - 1) + dx.iloc[i]) / n_adx
    out["adx.adx"], out["adx.plus_di"], out["adx.minus_di"] = adx, pdi, mdi

    # Supertrend(10, 3.0): ATR as above (Wilder, SMA-seeded), standard final-band carry.
    atr10 = wilder(tr, 10)
    st_val = [np.nan] * len(d)
    st_dir = [np.nan] * len(d)
    fu = fl = np.nan
    cur = 0
    for i in range(len(d)):
        if np.isnan(atr10.iloc[i]):
            continue
        hl2 = (high.iloc[i] + low.iloc[i]) / 2.0
        bu, bl = hl2 + 3.0 * atr10.iloc[i], hl2 - 3.0 * atr10.iloc[i]
        if cur == 0:
            fu, fl, cur = bu, bl, 1
        else:
            pcl = close.iloc[i - 1]
            fu = bu if (bu < fu or pcl > fu) else fu
            fl = bl if (bl > fl or pcl < fl) else fl
            if cur == 1 and close.iloc[i] < fl:
                cur = -1
            elif cur == -1 and close.iloc[i] > fu:
                cur = 1
        st_val[i] = fl if cur == 1 else fu
        st_dir[i] = float(cur)
    out["supertrend.value"] = pd.Series(st_val, index=d.index)
    out["supertrend.direction"] = pd.Series(st_dir, index=d.index)

    # Keltner(20, 10, 2.0): EMA(close) +/- 2 * ATR(10); null until both exist.
    k_mid, k_atr = ema(close, 20), wilder(tr, 10)
    k_ok = k_mid.notna() & k_atr.notna()
    out["keltner.mid"] = k_mid.where(k_ok)
    out["keltner.upper"] = (k_mid + 2.0 * k_atr).where(k_ok)
    out["keltner.lower"] = (k_mid - 2.0 * k_atr).where(k_ok)

    # Accumulation/distribution: cumulative CLV * volume; restarts at 0 after a missing bar
    # (the restart bar adds its own contribution), flagged in ad.restart.
    ad = [np.nan] * len(d)
    ad_restart = [0.0] * len(d)
    run, after = 0.0, False
    for i in range(len(d)):
        if miss.iloc[i]:
            after = True
            continue
        if after:
            run, ad_restart[i], after = 0.0, 1.0, False
        run += float(clv.iloc[i]) * float(vol.iloc[i])
        ad[i] = run
    out["ad.value"] = pd.Series(ad, index=d.index)
    out["ad.restart"] = pd.Series(ad_restart, index=d.index)

    # Phase 2B group E. Stochastic RSI(14, 14, 3, 3) over the RSI computed above; 0 / 0 (a flat
    # RSI window) is NaN, and rolling windows holding a NaN stay NaN.
    r_lo, r_hi = rsi.rolling(14).min(), rsi.rolling(14).max()
    srsi_raw = 100.0 * (rsi - r_lo) / (r_hi - r_lo)
    srsi_k = srsi_raw.rolling(3).mean()
    out["stochrsi.k"] = srsi_k
    out["stochrsi.d"] = srsi_k.rolling(3).mean()

    # Ichimoku(9, 26, 52): midpoints of rolling high/low, all unshifted; chikou is the close.
    def mid(n: int) -> pd.Series:
        return (high.rolling(n).max() + low.rolling(n).min()) / 2.0

    tenkan, kijun = mid(9), mid(26)
    out["ichimoku.tenkan"] = tenkan
    out["ichimoku.kijun"] = kijun
    out["ichimoku.senkou_a"] = (tenkan + kijun) / 2.0
    out["ichimoku.senkou_b"] = mid(52)
    out["ichimoku.chikou"] = close

    return pd.DataFrame(out)


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    d = make_input()
    e = expected(d)
    d.to_csv(OUT / "golden_input.csv", index=False, float_format="%.17g")
    e.to_csv(OUT / "golden_expected.csv", index=False, float_format="%.17g")
    print(f"wrote {len(d)} bars, {e.shape[1]} expected columns to {OUT}")


if __name__ == "__main__":
    main()
