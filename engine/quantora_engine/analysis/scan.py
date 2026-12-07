"""The research scanner's feature snapshot and conditions (pure; `scan_task` runs them).

A scan describes each instrument by a fixed snapshot of numbers taken from its latest 400
stored bars at one timeframe, then keeps the instruments whose numbers satisfy up to four
conditions combined with AND. Nothing is scored, ranked across features or recommended; the
results are observations on past data.

Feature definitions (every undefined number is null, and a null never satisfies a condition):

- `rel_volume`: the last bar's volume over the mean of the previous 20 non-missing volumes.
- `atr_pct`: ATR(14) over the close, in percent. `atr_percentile`: the mid-rank share (0 to 1)
  of the window's ATR(14)/close values (the last bar included): values below plus half of the
  values equal, over the values that exist. Needs 60 bars.
- `ret_1`, `ret_5`, `ret_20`: log return of the close over 1, 5 and 20 bars, in percent;
  `abs_ret_5` is its absolute value.
- `rsi`: Wilder RSI(14). `adx`: Wilder ADX(14) (needs 27 bars).
- `close_vs_sma50_pct`: the close over SMA(50), minus one, in percent.
- `dist_high_250_pct` and `dist_low_250_pct`: (close - highest high) / close and
  (close - lowest low) / close, in percent, over the latest 250 bars (fewer when fewer exist,
  at least 60). The first is at most 0, the second at least 0.
- `breakout`: +1 when the last close is above the previous 20 bars' highest high, -1 when below
  their lowest low, else 0 (the chart's breakout rule; it needs 21 bars and prices only).
- `corr_change`: Pearson correlation of the aligned log returns against the benchmark over the
  last 60 returns, minus the same over the 60 before them (2E alignment: exact open time
  intraday, session date daily, week or month above). Null without a benchmark or with fewer
  than 120 aligned returns. `abs_corr_change` is its absolute value.
- `flagged_bars`: bars of the window carrying a data-quality flag. `last_ts`: the open time of
  the last bar (epoch ms). `stale_bars`: whole bars of this timeframe between the last bar and
  the newest last bar in the universe, read under the same session filter as the features
  (calendar time over the nominal bar length, so it is approximate for equity daily bars
  across weekends and holidays).
"""

import math
from dataclasses import dataclass
from functools import lru_cache
from typing import Literal

import numpy as np
from numpy.typing import NDArray
from pydantic import BaseModel, ConfigDict

from quantora_engine.analysis.errors import BadParams
from quantora_engine.analysis.kernels import run_kernel
from quantora_engine.analysis.registry import ResolvedSpec, Spec, validate_specs
from quantora_engine.analysis.relationships import Frame, align, pearson, window_bounds
from quantora_engine.analysis.stats import StatBars, kernel_input
from quantora_engine.data.providers.base import TF_MS

F64 = NDArray[np.float64]

DEFINITIONS_VERSION = "2f"
WINDOW_BARS = 400
MIN_BARS = 60  # fewer than this and an instrument is skipped, not scanned
RANGE_BARS = 250
CORR_WINDOW = 60
MAX_UNIVERSE = 2000
MAX_CONDITIONS = 4
MAX_HITS = 500

Op = Literal[">", ">=", "<", "<=", "between"]
Timeframe = Literal["1m", "5m", "15m", "30m", "1h", "4h", "1D", "1W", "1M"]
FeatureValue = float | int | None

NOTES = [
    "Observations on the latest data; they describe the past and are not recommendations.",
    "Each instrument is described from its latest 400 stored bars at the chosen timeframe; "
    "instruments with fewer than 60 bars are skipped and listed with the reason.",
    "Conditions are combined with AND; a missing (null) value never matches.",
    "Nothing is scored or ranked across features; rows are ordered by one chosen feature, "
    "lowest first when its condition is < or <=, otherwise highest first, and at most 500 "
    "rows are kept.",
    "A scan reads local data only and never syncs; the values are as of the run time shown.",
]


class FeatureDef(BaseModel):
    id: str
    label: str
    unit: str
    needs_volume: bool
    description: str
    caveat: bool = False  # filterable, but never the default sort


def _defs() -> dict[str, FeatureDef]:
    rows: list[tuple[str, str, str, bool, str, bool]] = [
        ("rel_volume", "Relative volume", "x", True,
         "Last bar's volume over the mean of the previous 20 bars' volumes.", False),
        ("atr_pct", "ATR(14) % of close", "%", False,
         "Average true range (14) as a percentage of the close.", False),
        ("atr_percentile", "ATR percentile", "0 to 1", False,
         "Share of the latest 400 bars whose ATR(14) over close is below the last bar's "
         "(ties count half).", False),
        ("ret_1", "Return, 1 bar", "%", False, "Log return over the last bar.", False),
        ("ret_5", "Return, 5 bars", "%", False, "Log return over the last 5 bars.", False),
        ("ret_20", "Return, 20 bars", "%", False, "Log return over the last 20 bars.", False),
        ("abs_ret_5", "Size of 5-bar return", "%", False,
         "Absolute value of the 5-bar log return, whichever direction.", False),
        ("rsi", "RSI(14)", "0 to 100", False, "Wilder relative strength index over 14 bars.",
         False),
        ("close_vs_sma50_pct", "Close vs SMA(50)", "%", False,
         "How far the close is above (positive) or below (negative) its 50-bar average.", False),
        ("dist_high_250_pct", "Distance from 250-bar high", "%", False,
         "Close minus the highest high of the latest 250 bars, as a percentage of the close "
         "(0 or negative).", False),
        ("dist_low_250_pct", "Distance from 250-bar low", "%", False,
         "Close minus the lowest low of the latest 250 bars, as a percentage of the close "
         "(0 or positive).", False),
        ("breakout", "Breakout on last bar", "-1, 0 or 1", False,
         "1 when the last close is above the previous 20 bars' highest high, -1 when below "
         "their lowest low, else 0.", False),
        ("adx", "ADX(14)", "0 to 100", False, "Wilder average directional index over 14 bars.",
         False),
        ("corr_change", "Correlation change", "-2 to 2", False,
         "Correlation with the benchmark over the last 60 returns minus the 60 before. "
         "Needs a benchmark.", False),
        ("abs_corr_change", "Size of correlation change", "0 to 2", False,
         "Absolute value of the correlation change. Needs a benchmark.", False),
        ("flagged_bars", "Flagged bars", "bars", False,
         "Bars among the latest 400 that carry a data-quality flag.", True),
        ("stale_bars", "Bars behind the newest", "bars", False,
         "Whole bars between this instrument's last bar and the newest last bar in the "
         "universe (approximate for equity daily bars).", True),
        ("last_ts", "Last bar time", "epoch ms", False, "Open time of the instrument's last bar.",
         True),
    ]  # fmt: skip
    return {
        r[0]: FeatureDef(id=r[0], label=r[1], unit=r[2], needs_volume=r[3], description=r[4],
                         caveat=r[5])
        for r in rows
    }  # fmt: skip


FEATURES: dict[str, FeatureDef] = _defs()
CORR_FEATURES = ("corr_change", "abs_corr_change")


class Condition(BaseModel):
    model_config = ConfigDict(extra="forbid")

    feature: str
    op: Op
    value: float
    value2: float | None = None  # the upper end of `between`


class Universe(BaseModel):
    model_config = ConfigDict(extra="forbid")

    kind: Literal["watchlist", "all"]
    id: int | None = None  # the watchlist, for `watchlist`


class ScanBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    universe: Universe
    tf: Timeframe
    adjust: Literal["raw", "split"] = "split"
    sessions: Literal["regular", "all"] = "all"
    conditions: list[Condition]
    sort: str | None = None
    # None: follows the sort feature's condition (see `effective_sort_dir`); stored resolved.
    sort_dir: Literal["asc", "desc"] | None = None
    benchmark_id: int | None = None


@dataclass(frozen=True)
class BenchmarkFrame:
    """The benchmark's latest bars (open time and close) for the correlation features."""

    instrument_id: int
    ts: NDArray[np.int64]
    close: F64
    asset_class: str


# -- validation ---------------------------------------------------------------------------


def validate_conditions(conditions: list[Condition], benchmark_id: int | None) -> None:
    """Plain errors for an empty or oversized list, an unknown feature, a missing or reversed
    `between` bound, a value that is not a number and a correlation feature without a
    benchmark."""
    if not conditions:
        raise BadParams(
            "Add at least one condition to scan for.", "Choose a feature, an operator and a value."
        )
    if len(conditions) > MAX_CONDITIONS:
        raise BadParams(
            f"A scan takes at most four conditions; this one has {len(conditions)}.",
            "Remove a condition and run the scan again.",
        )
    for c in conditions:
        if c.feature not in FEATURES:
            raise BadParams(
                f"'{c.feature}' is not a feature the scanner knows.",
                "Pick a feature from the list the scanner offers.",
            )
        if not math.isfinite(c.value) or (c.value2 is not None and not math.isfinite(c.value2)):
            raise BadParams(
                f"The value for {FEATURES[c.feature].label} is not a number.",
                "Type a number for every condition.",
            )
        if c.op == "between":
            if c.value2 is None:
                raise BadParams(
                    f"'Between' for {FEATURES[c.feature].label} needs a second value.",
                    "Give both ends of the range.",
                )
            if c.value > c.value2:
                raise BadParams(
                    f"The first value for {FEATURES[c.feature].label} must be the lower one.",
                    "Swap the two ends of the range.",
                )
        if c.feature in CORR_FEATURES and benchmark_id is None:
            raise BadParams(
                f"{FEATURES[c.feature].label} compares an instrument with a benchmark, and no "
                "benchmark is chosen.",
                "Choose a benchmark instrument.",
            )


def validate_sort(sort: str | None, benchmark_id: int | None = None) -> None:
    if sort is not None and sort not in FEATURES:
        raise BadParams(
            f"'{sort}' is not a feature the scanner can sort by.",
            "Pick a sort feature from the list the scanner offers.",
        )
    if sort in CORR_FEATURES and benchmark_id is None:
        raise BadParams(
            f"{FEATURES[sort].label} compares an instrument with a benchmark, and no benchmark "
            "is chosen.",
            "Choose a benchmark instrument, or sort by another feature.",
        )


def check_universe_size(n: int) -> None:
    if n > MAX_UNIVERSE:
        raise BadParams(
            f"This scan would cover {n:,} instruments; the most one scan takes is 2,000.",
            "Scan a watchlist, or remove instruments you do not need.",
        )


def effective_sort(sort: str | None, conditions: list[Condition]) -> str | None:
    """The chosen sort feature, else the first condition's feature that is not a caveat
    field, else None (ordered by symbol)."""
    if sort is not None:
        return sort
    for c in conditions:
        if not FEATURES[c.feature].caveat:
            return c.feature
    return None


def effective_sort_dir(
    sort_dir: Literal["asc", "desc"] | None, sort: str | None, conditions: list[Condition]
) -> Literal["asc", "desc"]:
    """The chosen direction, else the one the question implies: ascending (most extreme
    first) when the first condition on the sort feature is `<` or `<=`, else descending. So
    the 500 rows kept are the most extreme matches either way."""
    if sort_dir is not None:
        return sort_dir
    for c in conditions:
        if c.feature == sort:
            return "asc" if c.op in ("<", "<=") else "desc"
    return "desc"


# -- evaluation ---------------------------------------------------------------------------


def _matches(v: FeatureValue, c: Condition) -> bool:
    if v is None or not math.isfinite(float(v)):
        return False
    x = float(v)
    if c.op == ">":
        return x > c.value
    if c.op == ">=":
        return x >= c.value
    if c.op == "<":
        return x < c.value
    if c.op == "<=":
        return x <= c.value
    return c.value2 is not None and c.value <= x <= c.value2


def evaluate(features: dict[str, FeatureValue], conditions: list[Condition]) -> bool:
    """True when every condition holds. A null or absent feature never matches; `between`
    includes both ends."""
    return all(_matches(features.get(c.feature), c) for c in conditions)


def sort_key(
    features: dict[str, FeatureValue],
    symbol: str,
    instrument_id: int,
    sort: str | None,
    descending: bool = True,
) -> tuple[int, float, str, int]:
    """Highest (or lowest) first, nulls last, then symbol and id (so the order is
    deterministic)."""
    v = features.get(sort) if sort is not None else None
    if v is None or not math.isfinite(float(v)):
        return (1 if sort is not None else 0, 0.0, symbol, instrument_id)
    return (0, -float(v) if descending else float(v), symbol, instrument_id)


# -- features -----------------------------------------------------------------------------


@lru_cache(maxsize=16)
def _specs(tf: str) -> tuple[ResolvedSpec, ...]:
    return tuple(
        validate_specs(
            [
                Spec(id="sma", params={"n": 50}),
                Spec(id="rsi", params={"n": 14}),
                Spec(id="atr", params={"n": 14}),
                Spec(id="adx", params={"n": 14}),
                Spec(id="relvol", params={"n": 20}),
                Spec(id="breakout", params={"n": 20}),
            ],
            tf=tf,
        )
    )


def _f(x: float) -> float | None:
    v = float(x)
    return v if math.isfinite(v) else None


def _log_return_pct(close: F64, k: int) -> float | None:
    if len(close) < k + 1 or close[-1] <= 0.0 or close[-1 - k] <= 0.0:
        return None
    return _f(100.0 * math.log(float(close[-1]) / float(close[-1 - k])))


def _corr_change(bars: StatBars, asset_class: str, tf: str, bench: BenchmarkFrame) -> float | None:
    own = Frame(0, "", bars.ts, bars.close)
    other = Frame(bench.instrument_id, "", bench.ts, bench.close)
    al = align([own, other], tf, [asset_class, bench.asset_class])
    x, y = al.returns[0], al.returns[1]
    n = len(x)
    if n < 2 * CORR_WINDOW:
        return None
    prior_b, recent_b = window_bounds(n, CORR_WINDOW)
    recent = pearson(x[recent_b[0] : recent_b[1]], y[recent_b[0] : recent_b[1]])
    prior = pearson(x[prior_b[0] : prior_b[1]], y[prior_b[0] : prior_b[1]])
    if recent is None or prior is None:
        return None
    return _f(recent - prior)


def compute_features(
    bars: StatBars,
    asset_class: str,
    tf: str,
    benchmark: BenchmarkFrame | None,
    *,
    flagged_bars: int = 0,
    newest_last_ts: int | None = None,
) -> dict[str, FeatureValue]:
    """The feature snapshot of one instrument from its latest bars (at most 400 are used).
    Pure; `benchmark` is the benchmark's latest bars (the spec's `benchmark_returns`, but the
    2E alignment needs open times, not just returns). `newest_last_ts` is the newest last
    bar in the universe, for `stale_bars`."""
    n_all = len(bars.close)
    if n_all == 0:
        raise ValueError("A scan needs at least one bar.")
    if n_all > WINDOW_BARS:
        s = slice(n_all - WINDOW_BARS, n_all)
        bars = StatBars(
            ts=bars.ts[s], high=bars.high[s], low=bars.low[s], close=bars.close[s],
            volume=bars.volume[s], volume_missing=bars.volume_missing[s],
        )  # fmt: skip
    n = len(bars.close)
    close = bars.close
    last = float(close[-1])
    x = kernel_input(bars)
    sma_s, rsi_s, atr_s, adx_s, rel_s, brk_s = _specs(tf)
    sma = run_kernel(sma_s, x, None)[0]["value"]
    rsi = run_kernel(rsi_s, x, None)[0]["value"]
    atr = run_kernel(atr_s, x, None)[0]["value"]
    adx = run_kernel(adx_s, x, None)[0]["adx"]
    rel = run_kernel(rel_s, x, None)[0]["value"]
    brk = run_kernel(brk_s, x, None)[0]["dir"]

    with np.errstate(invalid="ignore", divide="ignore"):
        atr_ratio = atr / close
    atr_pct = _f(float(atr_ratio[-1]) * 100.0)
    atr_pctile: float | None = None
    if n >= MIN_BARS and atr_pct is not None:
        vals = atr_ratio[np.isfinite(atr_ratio)]
        atr_pctile = _f(
            (float((vals < atr_ratio[-1]).sum()) + 0.5 * float((vals == atr_ratio[-1]).sum()))
            / len(vals)
        )
    sma_last = float(sma[-1])
    vs_sma = (
        _f((last / sma_last - 1.0) * 100.0) if sma_last != 0.0 and math.isfinite(sma_last) else None
    )
    dist_high = dist_low = None
    if n >= MIN_BARS and last != 0.0:
        window = slice(max(0, n - RANGE_BARS), n)
        dist_high = _f((last - float(bars.high[window].max())) / last * 100.0)
        dist_low = _f((last - float(bars.low[window].min())) / last * 100.0)
    brk_last = float(brk[-1])
    ret_5 = _log_return_pct(close, 5)
    corr: float | None = None
    if benchmark is not None:
        corr = _corr_change(bars, asset_class, tf, benchmark)
    last_ts = int(bars.ts[-1])
    stale = None if newest_last_ts is None else max(0, (newest_last_ts - last_ts) // TF_MS[tf])
    return {
        "rel_volume": _f(float(rel[-1])),
        "atr_pct": atr_pct,
        "atr_percentile": atr_pctile,
        "ret_1": _log_return_pct(close, 1),
        "ret_5": ret_5,
        "ret_20": _log_return_pct(close, 20),
        "abs_ret_5": None if ret_5 is None else abs(ret_5),
        "rsi": _f(float(rsi[-1])),
        "close_vs_sma50_pct": vs_sma,
        "dist_high_250_pct": dist_high,
        "dist_low_250_pct": dist_low,
        "breakout": int(brk_last) if math.isfinite(brk_last) else None,
        "adx": _f(float(adx[-1])),
        "corr_change": corr,
        "abs_corr_change": None if corr is None else abs(corr),
        "flagged_bars": int(flagged_bars),
        "stale_bars": stale,
        "last_ts": last_ts,
    }
