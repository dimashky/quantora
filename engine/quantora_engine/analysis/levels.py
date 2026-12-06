"""Support and resistance levels over one bounded bar read (`POST /analysis/levels`).

Pure numpy, stateless and not cached. Everything here describes past price; nothing is a
forecast. Definitions (also repeated in the evidence notes):

- Pivots come from the `swing` indicator (window k). A pivot is only known k bars after its own
  bar, so it carries two positions: the pivot bar (its timestamp and price) and the bar that
  confirmed it (pivot bar + k).
- Highs and lows are pooled and sorted by price. A new cluster starts when the next price is
  further than `tolerance_atr` x ATR(14) from the open cluster's running mean. The ATR is read
  at the latest-confirmed pivot of the open cluster; where it is still warming up, the first
  valid ATR of the window stands in.
- A cluster with fewer than `min_touches` pivots is dropped. A level's price is the cluster
  mean, its band the lowest to highest pivot price.
- `side` compares the last close with the band: `support` below it, `resistance` above it,
  `at` inside it (edges included).
- History counts only bars after the level's second pivot was confirmed. A test is a bar whose
  range meets the band after a bar whose range did not. Within the next 10 bars, the first
  close at least one ATR (at that bar) beyond the band settles it: on the side price came from
  is `held`, on the other side `broke`. A test with neither is counted in `tests` only.
- At most 12 levels, nearest the last close first (distance from the band, in ATR).

Any number that is undefined is null.
"""

import math
from dataclasses import dataclass
from typing import Literal

import numpy as np
from numpy.typing import NDArray
from pydantic import BaseModel

from quantora_engine.analysis.kernels import run_kernel
from quantora_engine.analysis.registry import Spec, validate_specs
from quantora_engine.analysis.stats import StatBars, kernel_input

F64 = NDArray[np.float64]
DEFINITIONS_VERSION = "2d.1"
MAX_LEVELS = 12
HORIZON = 10  # bars within which a test is settled
ATR_PERIOD = 14

NOTES = [
    "Pivots are confirmed k bars after the pivot bar, so a level is only known that much later.",
    "Levels describe where price turned in the past; they are not predictions.",
    "A level's history counts tests that held or broke within 10 bars; small counts are weak "
    "evidence.",
    "Results depend on the chosen source, adjustment and sessions.",
]


Side = Literal["support", "resistance", "at"]


class Level(BaseModel):
    price: float
    band_low: float
    band_high: float
    touches: int
    first_ts: int
    last_ts: int
    side: Side
    tests: int
    held: int
    broke: int


class PivotCounts(BaseModel):
    highs: int
    lows: int


@dataclass(frozen=True)
class LevelsCore:
    levels: list[Level]
    pivots: PivotCounts


@dataclass(frozen=True)
class Pivot:
    price: float
    bar: int  # index of the pivot bar
    conf: int  # index of the confirmation bar


@dataclass(frozen=True)
class Cluster:
    pivots: list[Pivot]

    @property
    def price(self) -> float:
        return float(np.mean([p.price for p in self.pivots]))

    @property
    def band(self) -> tuple[float, float]:
        prices = [p.price for p in self.pivots]
        return min(prices), max(prices)


def _first_valid(atr: F64) -> float:
    ok = atr[np.isfinite(atr)]
    return float(ok[0]) if len(ok) else math.nan


def cluster_pivots(pivots: list[Pivot], atr: F64, tolerance_atr: float) -> list[Cluster]:
    """Greedy clustering of pooled pivots by price (see the module notes)."""
    fallback = _first_valid(atr)
    out: list[Cluster] = []
    open_: list[Pivot] = []
    total = 0.0
    for p in sorted(pivots, key=lambda q: (q.price, q.conf)):
        if open_:
            ref = float(atr[max(q.conf for q in open_)])
            ref = ref if math.isfinite(ref) else fallback
            if not math.isfinite(ref) or abs(p.price - total / len(open_)) > tolerance_atr * ref:
                out.append(Cluster(open_))
                open_, total = [], 0.0
        open_.append(p)
        total += p.price
    if open_:
        out.append(Cluster(open_))
    return out


def level_history(
    high: F64, low: F64, close: F64, atr: F64, band: tuple[float, float], start: int
) -> tuple[int, int, int]:
    """(tests, held, broke) over the bars after index `start` (the confirmation bar of the
    level's second pivot). Bars up to `start` are only used to know whether price was already
    in contact."""
    lo_b, hi_b = band
    n = len(close)
    tests = held = broke = 0

    def touching(i: int) -> bool:
        return bool(low[i] <= hi_b and high[i] >= lo_b)

    prev = touching(start)
    for b in range(start + 1, n):
        now = touching(b)
        if now and not prev:
            tests += 1
            from_above = bool(close[b - 1] > hi_b)
            for c in range(b + 1, min(n, b + HORIZON + 1)):
                a = float(atr[c])
                if not math.isfinite(a):
                    continue
                up = bool(close[c] >= hi_b + a)
                down = bool(close[c] <= lo_b - a)
                if up or down:
                    if up == from_above:
                        held += 1
                    else:
                        broke += 1
                    break
        prev = now
    return tests, held, broke


def _pivots_of(out: dict[str, F64], k: int) -> tuple[list[Pivot], int, int]:
    found: list[Pivot] = []
    counts = []
    for name in ("high", "low"):
        idx = np.flatnonzero(np.isfinite(out[name]))
        counts.append(len(idx))
        found += [Pivot(float(out[name][i]), int(i) - k, int(i)) for i in idx]
    return found, counts[0], counts[1]


def _side(last: float, band: tuple[float, float]) -> Side:
    if last > band[1]:
        return "support"
    if last < band[0]:
        return "resistance"
    return "at"


def compute_levels(
    bars: StatBars, *, tf: str, k: int, tolerance_atr: float, min_touches: int
) -> LevelsCore:
    count = len(bars.close)
    if count < 2 * k + 1:
        return LevelsCore([], PivotCounts(highs=0, lows=0))
    x = kernel_input(bars)
    rs = validate_specs(
        [Spec(id="swing", params={"k": k}), Spec(id="atr", params={"n": ATR_PERIOD})], tf=tf
    )
    swing_out, _ = run_kernel(rs[0], x, None)
    atr = run_kernel(rs[1], x, None)[0]["value"]
    pivots, n_high, n_low = _pivots_of(swing_out, k)
    counts = PivotCounts(highs=n_high, lows=n_low)
    if not pivots or not np.isfinite(atr).any():
        return LevelsCore([], counts)
    last = float(bars.close[-1])
    last_atr = float(atr[np.isfinite(atr)][-1])
    scale = last_atr if last_atr > 0.0 else 1.0  # ranking only
    ranked: list[tuple[float, float, Cluster]] = []
    for cl in cluster_pivots(pivots, atr, tolerance_atr):
        if len(cl.pivots) < max(min_touches, 1):
            continue
        band = cl.band
        gap = max(band[0] - last, last - band[1], 0.0)
        ranked.append((gap / scale, abs(cl.price - last) / scale, cl))
    ranked.sort(key=lambda r: (r[0], r[1]))
    levels: list[Level] = []
    for _, _, cl in ranked[:MAX_LEVELS]:  # history is the costly part: only for the kept ones
        band = cl.band
        confs = sorted(p.conf for p in cl.pivots)
        start = confs[min(1, len(confs) - 1)]  # the second pivot's confirmation
        tests, held, broke = level_history(bars.high, bars.low, bars.close, atr, band, start)
        levels.append(
            Level(
                price=cl.price,
                band_low=band[0],
                band_high=band[1],
                touches=len(cl.pivots),
                first_ts=int(bars.ts[min(p.bar for p in cl.pivots)]),
                last_ts=int(bars.ts[max(p.bar for p in cl.pivots)]),
                side=_side(last, band),
                tests=tests,
                held=held,
                broke=broke,
            )  # fmt: skip
        )
    return LevelsCore(levels, counts)
