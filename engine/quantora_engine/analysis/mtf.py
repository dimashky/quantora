"""Multi-timeframe summary of one instrument (`POST /analysis/mtf`).

Pure numpy, stateless and not cached. Per timeframe it reads the latest 400 bars and states
numbers, never a score or a single direction:

- `trend`: `up` when the close is above SMA(50) and SMA(50) rose by more than 0.1 % over the
  last 10 bars, `down` when below and it fell by more than 0.1 %, else `flat`. Null with fewer
  than 60 bars. Exactly 0.1 % is `flat`.
- `rsi_zone`: `overbought` above 70, `oversold` below 30, else `neutral`.
- `atr_pct` is ATR(14) over the close, in percent; `atr_percentile` is the share (0 to 100) of
  the window's ATR values at or below the last one.
- `range_position` is (close - lowest low) / (highest high - lowest low) over the last 100 bars,
  null on fewer bars or a zero range.
- `rel_volume` is the last bar's volume over the mean of the previous 20 non-missing volumes.
- `agreement` is generated from the trends above and says only what the numbers say.

Any number that is undefined is null.
"""

import math
from dataclasses import dataclass
from typing import Literal

import numpy as np
from pydantic import BaseModel

from quantora_engine.analysis.evidence import EvidenceMeta
from quantora_engine.analysis.kernels import run_kernel
from quantora_engine.analysis.registry import Spec, validate_specs
from quantora_engine.analysis.stats import StatBars, kernel_input

DEFINITIONS_VERSION = "2d.1"
WINDOW_BARS = 400
MIN_TREND_BARS = 60
FLAT_BAND_PCT = 0.1
RANGE_BARS = 100

NOTES = [
    "Each timeframe reads its latest 400 bars; a timeframe with fewer than 60 bars has no trend.",
    "Trend compares the close with SMA(50) and its change over 10 bars; flat means neither.",
    "These are descriptions of past price per timeframe, not predictions and not a combined "
    "signal.",
    "Results depend on the chosen source, adjustment and sessions.",
]


Trend = Literal["up", "down", "flat"]
RsiZone = Literal["overbought", "oversold", "neutral"]


class TimeframeSummary(BaseModel):
    tf: str
    source: str
    last_ts: int | None
    bars_used: int
    trend: Trend | None
    close_vs_sma50_pct: float | None
    sma50_slope_pct_10: float | None
    adx: float | None
    rsi: float | None
    rsi_zone: RsiZone | None
    atr_pct: float | None
    atr_percentile: float | None
    range_position: float | None
    rel_volume: float | None
    flagged_bars: int
    provisional: bool


class Omitted(BaseModel):
    tf: str
    reason: Literal["no data", "no primary dataset"]


class MtfResponse(BaseModel):
    timeframes: list[TimeframeSummary]
    omitted: list[Omitted]
    agreement: list[str]
    definitions_version: str
    evidence: EvidenceMeta


@dataclass(frozen=True)
class MtfSeries:
    """One timeframe's bars plus what the response needs to know about their dataset."""

    tf: str
    source: str
    bars: StatBars
    flagged_bars: int
    provisional: bool


def _f(x: float) -> float | None:
    v = float(x)
    return v if math.isfinite(v) else None


def classify_trend(close: float, sma: float, slope_pct: float) -> Trend:
    if close > sma and slope_pct > FLAT_BAND_PCT:
        return "up"
    if close < sma and slope_pct < -FLAT_BAND_PCT:
        return "down"
    return "flat"


def summarize(series: MtfSeries) -> TimeframeSummary:
    bars, n = series.bars, len(series.bars.close)
    specs = validate_specs(
        [
            Spec(id="sma", params={"n": 50}),
            Spec(id="rsi", params={"n": 14}),
            Spec(id="atr", params={"n": 14}),
            Spec(id="adx", params={"n": 14}),
            Spec(id="relvol", params={"n": 20}),
        ],
        tf=series.tf,
    )
    x = kernel_input(bars)
    sma = run_kernel(specs[0], x, None)[0]["value"]
    rsi = run_kernel(specs[1], x, None)[0]["value"]
    atr = run_kernel(specs[2], x, None)[0]["value"]
    adx = run_kernel(specs[3], x, None)[0]["adx"]
    rel = run_kernel(specs[4], x, None)[0]["value"]
    close = float(bars.close[-1])
    sma_last = float(sma[-1])
    with np.errstate(invalid="ignore", divide="ignore"):
        vs_sma = (close / sma_last - 1.0) * 100.0 if sma_last != 0.0 else math.nan
        slope = (
            (sma_last / float(sma[-11]) - 1.0) * 100.0
            if n >= MIN_TREND_BARS and float(sma[-11]) != 0.0
            else math.nan
        )
    trend: Trend | None = None
    if n >= MIN_TREND_BARS and math.isfinite(slope) and math.isfinite(sma_last):
        trend = classify_trend(close, sma_last, slope)
    rsi_last = float(rsi[-1])
    zone: RsiZone | None = None
    if math.isfinite(rsi_last):
        zone = "overbought" if rsi_last > 70 else "oversold" if rsi_last < 30 else "neutral"
    valid_atr = atr[np.isfinite(atr)]
    atr_last = float(atr[-1])
    atr_pct = atr_last / close * 100.0 if math.isfinite(atr_last) and close != 0.0 else math.nan
    pctile = (
        float((valid_atr <= atr_last).sum()) / len(valid_atr) * 100.0
        if len(valid_atr) and math.isfinite(atr_last)
        else math.nan
    )
    pos = math.nan
    if n >= RANGE_BARS:
        hh = float(bars.high[-RANGE_BARS:].max())
        ll = float(bars.low[-RANGE_BARS:].min())
        if hh > ll:
            pos = (close - ll) / (hh - ll)
    return TimeframeSummary(
        tf=series.tf,
        source=series.source,
        last_ts=int(bars.ts[-1]),
        bars_used=n,
        trend=trend,
        close_vs_sma50_pct=_f(vs_sma),
        sma50_slope_pct_10=_f(slope),
        adx=_f(float(adx[-1])),
        rsi=_f(rsi_last),
        rsi_zone=zone,
        atr_pct=_f(atr_pct),
        atr_percentile=_f(pctile),
        range_position=_f(pos),
        rel_volume=_f(float(rel[-1])),
        flagged_bars=series.flagged_bars,
        provisional=series.provisional,
    )


def _names(tfs: list[str]) -> str:
    return tfs[0] if len(tfs) == 1 else ", ".join(tfs[:-1]) + " and " + tfs[-1]


def agreement(rows: list[TimeframeSummary]) -> list[str]:
    """Sentences about which timeframes agree on `trend`, from the rows only. Flat and null
    trends are reported as such, never merged into a direction."""
    known: list[tuple[str, str]] = [(r.tf, r.trend) for r in rows if r.trend is not None]
    unknown = [r.tf for r in rows if r.trend is None]
    out: list[str] = []
    if not known:
        out.append("No timeframe has enough data to state a trend")
    else:
        groups: dict[str, list[str]] = {}
        for tf, trend in known:
            groups.setdefault(trend, []).append(tf)
        if len(groups) == 1:
            ((trend, tfs),) = groups.items()
            if len(tfs) == 1:
                out.append(f"Only {tfs[0]} has enough data to state a trend: {trend}")
            elif trend == "flat":
                out.append(f"{', '.join(tfs)}: trend is flat on all")
            else:
                out.append(f"{_names(tfs)} trends agree: {trend}")
        else:
            parts = []
            for trend, tfs in groups.items():
                verb = "trend is" if len(tfs) == 1 else "trends are"
                parts.append(f"{_names(tfs)} {verb} {trend}")
            out.append("; ".join(parts))
    if unknown and known:
        verb = "has" if len(unknown) == 1 else "have"
        out.append(f"{_names(unknown)} {verb} too few bars to state a trend")
    return out
