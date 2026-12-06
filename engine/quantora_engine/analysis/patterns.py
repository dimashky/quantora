"""Chart patterns over one bounded bar read (`POST /analysis/patterns`).

Pure numpy, stateless and not cached. Everything here describes past price; nothing is a
forecast. The names are fixed numeric rules (also returned as `rules`):

- Pivots come from the `swing` indicator (window k). A pivot is known k bars after its own bar;
  a pattern is known at the confirmation bar of its last pivot, and nothing after that bar is
  used to find it. The ATR is Wilder ATR(14) at that bar.
- Double top / bottom: two consecutive pivot highs (lows) within 0.5 ATR of each other, 10 to
  120 bars apart, with an opposite pivot between them at least 1.5 ATR beyond the lower top
  (higher bottom). Its price is the neckline. Confirmed by the first close through the neckline
  after the second pivot is known.
- Head and shoulders / inverse: five consecutive alternating pivots (high, low, high, low, high;
  the reverse for the inverse), the shoulders within 0.5 ATR of each other and the head at least
  1 ATR beyond both. The neckline runs through the two troughs (peaks). Confirmed by the first
  close through the neckline's value at that bar. At most 2000 bars from the first to the last
  pivot.
- Range: the longest run of N bars (20 to 200) ending at the last bar whose high-low span is at
  most 4 times its mean ATR, with at least two pivot highs within 0.5 ATR of the highest high and
  two pivot lows within 0.5 ATR of the lowest low (pivots known at the last bar).
- Channel: a least-squares line through the closes of the last N bars (N 30 to 200 step 10, the
  longest passing), parallel lines through the highest and lowest residual, only when R^2 is at
  least 0.6.
- A bar belongs to at most one detection of a kind (greedy in order of when each became known).
- Confirmation is searched for 60 bars after a pattern is known. Range and channel are
  "confirmed" by the first close at least 1 ATR beyond their edge (a breakout), on either side.
- Outcome of a confirmed detection, measured from the close of the confirming bar, in ATR at
  that bar, over the next `horizon` bars: `followed` when the close first moved 1 ATR in the
  pattern's direction (the breakout side for range and channel), `opposed` when it first moved
  1 ATR the other way, `neither` when neither happened. A window that runs past the data is
  `pending` and counted in no history bucket.
- History: every detection of the kind in the window, including those not shown.

Any number that is undefined is null.
"""

import math
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Literal

import numpy as np
from numpy.typing import NDArray
from pydantic import BaseModel

from quantora_engine.analysis.kernels import run_kernel
from quantora_engine.analysis.levels import Pivot
from quantora_engine.analysis.registry import Spec, validate_specs
from quantora_engine.analysis.stats import StatBars, kernel_input

F64 = NDArray[np.float64]
DEFINITIONS_VERSION = "2d.2"
ATR_PERIOD = 14

Kind = Literal[
    "double_top", "double_bottom", "head_shoulders", "inverse_head_shoulders", "range", "channel"
]
KINDS: tuple[Kind, ...] = (
    "double_top",
    "double_bottom",
    "head_shoulders",
    "inverse_head_shoulders",
    "range",
    "channel",
)
Status = Literal["confirmed", "unconfirmed", "pending"]
Direction = Literal["down", "up", "either"]
Outcome = Literal["followed", "opposed", "neither", "pending"]

MAX_DETECTIONS = 40
SMALL_SAMPLE = 20
SAME_ATR = 0.5  # tops, bottoms and shoulders within this many ATR
MIN_SEP, MAX_SEP = 10, 120  # bars between the two tops of a double top
DIP_ATR = 1.5
HEAD_ATR = 1.0
MAX_SPAN = 2000  # bars from the first to the last pivot of a head and shoulders
CONFIRM_WINDOW = 60  # bars after a pattern is known in which a confirmation is searched
MOVE_ATR = 1.0  # the move that settles a breakout or an outcome
RANGE_MIN_N, RANGE_MAX_N, RANGE_ATR, EDGE_ATR, RANGE_STRIDE = 20, 200, 4.0, 0.5, 5
CHANNEL_NS = tuple(range(30, 201, 10))
CHANNEL_R2, CHANNEL_STRIDE = 0.6, 10

RULES: dict[str, str] = {
    "double_top": (
        "Two consecutive pivot highs within 0.5 ATR of each other, 10 to 120 bars apart, with a "
        "pivot low between them (the lowest one counts) at least 1.5 ATR below the lower top. "
        "Confirmed by the first close below that low, looked for during the 60 bars after the "
        "second top is known."
    ),
    "double_bottom": (
        "Two consecutive pivot lows within 0.5 ATR of each other, 10 to 120 bars apart, with a "
        "pivot high between them (the highest one counts) at least 1.5 ATR above the higher "
        "bottom. Confirmed by the first close above that high, looked for during the 60 bars "
        "after the second bottom is known."
    ),
    "head_shoulders": (
        "Five consecutive pivots (high, low, high, low, high): the shoulders within 0.5 ATR of "
        "each other and the head at least 1 ATR above both. The neckline runs through the two "
        "lows. Confirmed by the first close below the neckline, looked for during the 60 bars "
        "after the right shoulder is known."
    ),
    "inverse_head_shoulders": (
        "Five consecutive pivots (low, high, low, high, low): the shoulders within 0.5 ATR of "
        "each other and the head at least 1 ATR below both. The neckline runs through the two "
        "highs. Confirmed by the first close above the neckline, looked for during the 60 bars "
        "after the right shoulder is known."
    ),
    "range": (
        "The longest run of 20 to 200 bars ending at the last bar whose high-low span is at "
        "most 4 times its mean ATR, with at least two pivot highs within 0.5 ATR of the top "
        "and two pivot lows within 0.5 ATR of the bottom. Confirmed by the first close 1 ATR "
        "beyond either edge, looked for during the 60 bars after the run ends."
    ),
    "channel": (
        "A least-squares line through the closes of the last 30 to 200 bars (the longest that "
        "passes) with R-squared of at least 0.6, and parallel lines through the highest and "
        "lowest residual. Confirmed by the first close 1 ATR beyond either parallel line, "
        "looked for during the 60 bars after the run ends."
    ),
}

NOTES = [
    "Pivots are confirmed k bars after the pivot bar, so a pattern is only known that much later.",
    "Patterns are descriptions of past price, not predictions; their names are fixed numeric "
    "rules, not a judgement of shape.",
    "History counts earlier detections of the same kind in this window: whether the close moved "
    "1 ATR with the pattern's direction before moving 1 ATR against it within the horizon. "
    "Small counts are weak evidence.",
    "Results depend on the chosen source, adjustment and sessions.",
]


class Point(BaseModel):
    ts: int
    price: float
    role: str


class Neckline(BaseModel):
    ts0: int
    price0: float
    ts1: int
    price1: float


class Detection(BaseModel):
    id: str
    kind: Kind
    start_ts: int
    end_ts: int
    confirmed_ts: int | None
    status: Status
    direction: Direction
    points: list[Point]
    neckline: Neckline | None
    outcome: Outcome | None
    favourable_atr: float | None
    adverse_atr: float | None
    detail: dict[str, float | int | None]


class HistoryRow(BaseModel):
    kind: Kind
    count: int
    classified: int
    followed: int
    opposed: int
    neither: int
    pending: int
    median_favourable_atr: float | None
    median_adverse_atr: float | None
    small_sample: bool


@dataclass(frozen=True)
class PatternsCore:
    detections: list[Detection]
    history: list[HistoryRow]


def is_small_sample(count: int) -> bool:
    return count < SMALL_SAMPLE


@dataclass
class _Cand:
    """A pattern as found, before its confirmation and outcome are looked up."""

    kind: Kind
    start_bar: int
    end_bar: int
    known: int  # the first bar at which the pattern could have been seen
    direction: Direction
    points: list[tuple[int, float, str]]
    neckline: tuple[int, float, int, float] | None
    detail: dict[str, float | int | None] = field(default_factory=dict)
    # side of a close through the pattern's edge at bar j: -1 down, +1 up, 0 none
    cross: Callable[[int], int] = field(default=lambda _j: 0)


def _atr_at(atr: F64, i: int) -> float:
    return float(atr[i]) if 0 <= i < len(atr) else math.nan


# --- double top / bottom ---------------------------------------------------------------------


def _double(
    kind: Kind,
    peaks: list[Pivot],
    troughs: list[Pivot],
    m: float,
    atr: F64,
    close: F64,
) -> list[_Cand]:
    """`m` is +1 for a top and -1 for a bottom: prices are compared as m * price."""
    out: list[_Cand] = []
    trough_bars = np.array([t.bar for t in troughs], dtype=np.int64)
    for a, b in zip(peaks, peaks[1:], strict=False):
        if not MIN_SEP <= b.bar - a.bar <= MAX_SEP:
            continue
        scale = _atr_at(atr, b.conf)
        if not math.isfinite(scale) or abs(a.price - b.price) > SAME_ATR * scale:
            continue
        lo = int(np.searchsorted(trough_bars, a.bar, side="right"))
        hi = int(np.searchsorted(trough_bars, b.bar, side="left"))
        if hi <= lo:
            continue
        t = min(troughs[lo:hi], key=lambda q: m * q.price)
        if min(m * a.price, m * b.price) - m * t.price < DIP_ATR * scale:
            continue
        level = t.price
        roles = ("first_top", "dip", "second_top") if m > 0 else (
            "first_bottom", "rally", "second_bottom"
        )  # fmt: skip

        def cross(j: int, level: float = level, m: float = m) -> int:
            return -int(m) if m * (float(close[j]) - level) < 0 else 0

        out.append(
            _Cand(
                kind=kind,
                start_bar=a.bar,
                end_bar=b.bar,
                known=b.conf,
                direction="down" if m > 0 else "up",
                points=[
                    (a.bar, a.price, roles[0]),
                    (t.bar, t.price, roles[1]),
                    (b.bar, b.price, roles[2]),
                ],
                neckline=(a.bar, level, b.bar, level),
                detail={
                    "neckline_price": level,
                    "height_atr": (min(m * a.price, m * b.price) - m * level) / scale,
                },
                cross=cross,
            )  # fmt: skip
        )
    return out


# --- head and shoulders ----------------------------------------------------------------------


def _head_shoulders(
    kind: Kind,
    highs: list[Pivot],
    lows: list[Pivot],
    m: float,
    atr: F64,
    close: F64,
) -> list[_Cand]:
    """`m` is +1 for head and shoulders, -1 for the inverse."""
    merged = sorted(
        [(p.bar, 1, p) for p in highs] + [(p.bar, 0, p) for p in lows], key=lambda r: (r[0], r[1])
    )
    seq = [(side, p) for _, side, p in merged]
    peak_side = 1 if m > 0 else 0
    out: list[_Cand] = []
    for i in range(len(seq) - 4):
        win = seq[i : i + 5]
        if [s for s, _ in win] != [peak_side, 1 - peak_side, peak_side, 1 - peak_side, peak_side]:
            continue
        p0, t1, hd, t2, p4 = (p for _, p in win)
        if p4.bar - p0.bar > MAX_SPAN:
            continue
        scale = _atr_at(atr, p4.conf)
        if not math.isfinite(scale):
            continue
        if abs(p0.price - p4.price) > SAME_ATR * scale:
            continue
        if m * hd.price - max(m * p0.price, m * p4.price) < HEAD_ATR * scale:
            continue
        slope = (t2.price - t1.price) / (t2.bar - t1.bar)

        def cross(j: int, t1: Pivot = t1, slope: float = slope, m: float = m) -> int:
            line = t1.price + slope * (j - t1.bar)
            return -int(m) if m * (float(close[j]) - line) < 0 else 0

        roles = ("left_shoulder", "left_trough", "head", "right_trough", "right_shoulder")
        out.append(
            _Cand(
                kind=kind,
                start_bar=p0.bar,
                end_bar=p4.bar,
                known=p4.conf,
                direction="down" if m > 0 else "up",
                points=[
                    (p.bar, p.price, r) for p, r in zip((p0, t1, hd, t2, p4), roles, strict=True)
                ],
                neckline=(t1.bar, t1.price, t2.bar, t2.price),
                detail={"height_atr": (m * hd.price - m * (t1.price + t2.price) / 2) / scale},
                cross=cross,
            )  # fmt: skip
        )
    return out


def _non_overlapping(cands: list[_Cand]) -> list[_Cand]:
    """Greedy in the order the patterns became known: a bar is in at most one detection."""
    kept: list[_Cand] = []
    last_end = -1
    for c in sorted(cands, key=lambda c: (c.known, c.start_bar)):
        if c.start_bar > last_end:
            kept.append(c)
            last_end = c.end_bar
    return kept


# --- range and channel -----------------------------------------------------------------------


@dataclass(frozen=True)
class _Prep:
    high: F64
    low: F64
    close: F64
    atr: F64
    k: int
    hi_bars: NDArray[np.int64]
    hi_price: F64
    lo_bars: NDArray[np.int64]
    lo_price: F64
    atr_sum: F64  # prefix sums of the ATR (undefined counted as 0)
    atr_bad: NDArray[np.int64]  # prefix counts of undefined ATR values
    y: F64  # centred closes
    level: float  # mean absolute close: the price scale of the window
    p_y: F64
    p_yy: F64
    p_xy: F64
    p_x: F64
    p_xx: F64


def _prep(bars: StatBars, atr: F64, highs: list[Pivot], lows: list[Pivot], k: int) -> _Prep:
    n = len(bars.close)
    x = np.arange(n, dtype=np.float64)
    y = bars.close - float(np.mean(bars.close))
    ok = np.isfinite(atr)

    def pref(v: F64) -> F64:
        return np.concatenate([[0.0], np.cumsum(v)])

    return _Prep(
        high=bars.high, low=bars.low, close=bars.close, atr=atr, k=k,
        hi_bars=np.array([p.bar for p in highs], dtype=np.int64),
        hi_price=np.array([p.price for p in highs], dtype=np.float64),
        lo_bars=np.array([p.bar for p in lows], dtype=np.int64),
        lo_price=np.array([p.price for p in lows], dtype=np.float64),
        atr_sum=pref(np.where(ok, atr, 0.0)),
        atr_bad=np.concatenate([[0], np.cumsum(~ok)]).astype(np.int64),
        y=y, level=float(np.mean(np.abs(bars.close))), p_y=pref(y), p_yy=pref(y * y),
        p_xy=pref(x * y), p_x=pref(x), p_xx=pref(x * x),
    )  # fmt: skip


def _range_at(pp: _Prep, e: int, wmax: int) -> tuple[int, float, float, float] | None:
    """(N, top, bottom, mean ATR) of the longest passing range ending at bar e, or None."""
    wmax = min(wmax, RANGE_MAX_N, e + 1)
    if wmax < RANGE_MIN_N:
        return None
    ns = np.arange(RANGE_MIN_N, wmax + 1)
    seg_h = np.maximum.accumulate(pp.high[e - wmax + 1 : e + 1][::-1])[ns - 1]
    seg_l = np.minimum.accumulate(pp.low[e - wmax + 1 : e + 1][::-1])[ns - 1]
    lo_i = e + 1 - ns
    bad = pp.atr_bad[e + 1] - pp.atr_bad[lo_i]
    mean_atr = (pp.atr_sum[e + 1] - pp.atr_sum[lo_i]) / ns
    with np.errstate(divide="ignore", invalid="ignore"):
        ratio = (seg_h - seg_l) / mean_atr
    passing = np.flatnonzero((bad == 0) & (mean_atr > 0) & (ratio <= RANGE_ATR))
    for idx in passing[::-1]:
        n_ = int(ns[idx])
        top, bottom, ma = float(seg_h[idx]), float(seg_l[idx]), float(mean_atr[idx])
        s = e - n_ + 1
        known_hi = int(np.searchsorted(pp.hi_bars, e - pp.k, side="right"))
        sel = (pp.hi_bars[:known_hi] >= s) & (pp.hi_price[:known_hi] >= top - EDGE_ATR * ma)
        known_lo = int(np.searchsorted(pp.lo_bars, e - pp.k, side="right"))
        sel_l = (pp.lo_bars[:known_lo] >= s) & (pp.lo_price[:known_lo] <= bottom + EDGE_ATR * ma)
        if int(sel.sum()) >= 2 and int(sel_l.sum()) >= 2:
            return n_, top, bottom, ma
    return None


def _fit(pp: _Prep, s: int, e: int) -> tuple[float, float] | None:
    """(R^2, slope per bar) of the least-squares line through the closes s..e, or None."""
    n_ = e - s + 1
    sx = pp.p_x[e + 1] - pp.p_x[s]
    sxx = pp.p_xx[e + 1] - pp.p_xx[s]
    sy = pp.p_y[e + 1] - pp.p_y[s]
    syy = pp.p_yy[e + 1] - pp.p_yy[s]
    sxy = pp.p_xy[e + 1] - pp.p_xy[s]
    vx = sxx - sx * sx / n_
    vy = syy - sy * sy / n_
    # constant window: the variance is rounding noise next to the price scale (scale-free)
    if vx <= 0.0 or vy <= 1e-12 * max(syy, n_ * pp.level * pp.level):
        return None
    cov = sxy - sx * sy / n_
    return (cov * cov) / (vx * vy), cov / vx


def _channel_at(pp: _Prep, e: int, wmax: int) -> tuple[int, float, float] | None:
    """(N, R^2, slope) of the longest passing channel ending at bar e, or None."""
    for n_ in reversed(CHANNEL_NS):
        if n_ > wmax or n_ > e + 1:
            continue
        fit = _fit(pp, e - n_ + 1, e)
        if fit is not None and fit[0] >= CHANNEL_R2:
            return n_, fit[0], fit[1]
    return None


def _scan(
    n: int,
    stride: int,
    max_n: int,
    longest: Callable[[int, int], int | None],
    holds: Callable[[int, int], bool],
) -> list[tuple[int, int]]:
    """Non-overlapping (start, end) spans over the whole window, on an absolute grid of end
    bars (so appending bars never moves an earlier span). At a grid bar the longest passing
    run opens a span; the span is then extended on the grid while the same rule holds."""
    spans: list[tuple[int, int]] = []
    last_end = -1
    e = stride - 1
    while e < n:
        s = longest(e, e - last_end)
        if s is None:
            e += stride
            continue
        end = e
        while end + stride < n and end + stride - s + 1 <= max_n and holds(s, end + stride):
            end += stride
        spans.append((s, end))
        last_end = end
        e = end + stride
    return spans


def _range_cand(pp: _Prep, s: int, e: int) -> _Cand | None:
    found = _range_at_span(pp, s, e)
    if found is None:
        return None
    top, bottom, ma = found

    def cross(j: int) -> int:
        a = _atr_at(pp.atr, j)
        if not math.isfinite(a):
            return 0
        c = float(pp.close[j])
        if c >= top + MOVE_ATR * a:
            return 1
        if c <= bottom - MOVE_ATR * a:
            return -1
        return 0

    return _Cand(
        kind="range", start_bar=s, end_bar=e, known=e, direction="either",
        points=[(s, top, "upper_start"), (e, top, "upper_end"),
                (s, bottom, "lower_start"), (e, bottom, "lower_end")],
        neckline=None,
        detail={"n": e - s + 1, "height_atr": (top - bottom) / ma, "mean_atr": ma},
        cross=cross,
    )  # fmt: skip


def _range_at_span(pp: _Prep, s: int, e: int) -> tuple[float, float, float] | None:
    r = _range_at(pp, e, e - s + 1)
    if r is None or r[0] != e - s + 1:
        return None
    return r[1], r[2], r[3]


def _channel_cand(pp: _Prep, s: int, e: int) -> _Cand | None:
    fit = _fit(pp, s, e)
    if fit is None or fit[0] < CHANNEL_R2:
        return None
    r2, slope = fit
    xs = np.arange(s, e + 1, dtype=np.float64)
    ys = pp.close[s : e + 1]
    line = np.polyfit(xs, ys, 1)
    resid = ys - np.polyval(line, xs)
    up, dn = float(resid.max()), float(resid.min())
    icpt = float(line[1])
    slope = float(line[0])
    atr_e = _atr_at(pp.atr, e)
    if not math.isfinite(atr_e):
        return None

    def at(j: int, off: float) -> float:
        return slope * j + icpt + off

    def cross(j: int) -> int:
        a = _atr_at(pp.atr, j)
        if not math.isfinite(a):
            return 0
        c = float(pp.close[j])
        if c >= at(j, up) + MOVE_ATR * a:
            return 1
        if c <= at(j, dn) - MOVE_ATR * a:
            return -1
        return 0

    return _Cand(
        kind="channel", start_bar=s, end_bar=e, known=e, direction="either",
        points=[(s, at(s, up), "upper_start"), (e, at(e, up), "upper_end"),
                (s, at(s, dn), "lower_start"), (e, at(e, dn), "lower_end"),
                (s, at(s, 0.0), "middle_start"), (e, at(e, 0.0), "middle_end")],
        neckline=None,
        detail={"n": e - s + 1, "r2": r2, "slope_atr_per_bar": slope / atr_e},
        cross=cross,
    )  # fmt: skip


# --- confirmation, outcome, history ----------------------------------------------------------


def _finish(c: _Cand, ts: NDArray[np.int64], close: F64, atr: F64, horizon: int) -> Detection:
    n = len(close)
    conf: int | None = None
    side = 0
    for j in range(c.known + 1, min(n - 1, c.known + CONFIRM_WINDOW) + 1):
        side = c.cross(j)
        if side != 0:
            conf = j
            break
    status: Status
    if conf is not None:
        status = "confirmed"
    elif c.known + CONFIRM_WINDOW > n - 1:
        status = "pending"
    else:
        status = "unconfirmed"
    outcome: Outcome | None = None
    fav: float | None = None
    adv: float | None = None
    if conf is not None:
        scale = _atr_at(atr, conf)
        if not math.isfinite(scale):
            scale = _atr_at(atr, c.known)
        if conf + horizon > n - 1:
            outcome = "pending"
        else:
            moves = side * (close[conf + 1 : conf + horizon + 1] - close[conf]) / scale
            fav = max(0.0, float(moves.max()))
            adv = max(0.0, float((-moves).max()))
            hit = np.flatnonzero((moves >= MOVE_ATR) | (moves <= -MOVE_ATR))
            if len(hit) == 0:
                outcome = "neither"
            else:
                outcome = "followed" if moves[hit[0]] >= MOVE_ATR else "opposed"
    start_ts, end_ts = int(ts[c.start_bar]), int(ts[c.end_bar])
    neck = None
    if c.neckline is not None:
        b0, p0, b1, p1 = c.neckline
        neck = Neckline(ts0=int(ts[b0]), price0=p0, ts1=int(ts[b1]), price1=p1)
    detail = dict(c.detail)
    if c.kind in ("range", "channel"):
        detail["breakout"] = side if conf is not None else None
    return Detection(
        id=f"{c.kind}:{start_ts}:{end_ts}",
        kind=c.kind,
        start_ts=start_ts,
        end_ts=end_ts,
        confirmed_ts=int(ts[conf]) if conf is not None else None,
        status=status,
        direction=c.direction,
        points=[Point(ts=int(ts[b]), price=float(p), role=r) for b, p, r in c.points],
        neckline=neck,
        outcome=outcome,
        favourable_atr=fav,
        adverse_atr=adv,
        detail=detail,
    )


def _median(values: list[float]) -> float | None:
    return float(np.median(values)) if values else None


def _history(kind: Kind, dets: list[Detection]) -> HistoryRow:
    classified = [d for d in dets if d.outcome in ("followed", "opposed", "neither")]
    count_of = {
        o: sum(1 for d in dets if d.outcome == o)
        for o in ("followed", "opposed", "neither", "pending")
    }
    fav = [d.favourable_atr for d in classified if d.favourable_atr is not None]
    adv = [d.adverse_atr for d in classified if d.adverse_atr is not None]
    return HistoryRow(
        kind=kind,
        count=len(dets),
        classified=len(classified),
        followed=count_of["followed"],
        opposed=count_of["opposed"],
        neither=count_of["neither"],
        pending=count_of["pending"],
        median_favourable_atr=_median(fav),
        median_adverse_atr=_median(adv),
        small_sample=is_small_sample(len(classified)),
    )


def compute_patterns(
    bars: StatBars, *, tf: str, k: int, kinds: list[Kind], horizon: int
) -> PatternsCore:
    count = len(bars.close)
    wanted = [kd for kd in KINDS if kd in kinds]
    if count < 2 * k + 1 or not wanted:
        return PatternsCore([], [])
    x = kernel_input(bars)
    rs = validate_specs(
        [Spec(id="swing", params={"k": k}), Spec(id="atr", params={"n": ATR_PERIOD})], tf=tf
    )
    swing_out, _ = run_kernel(rs[0], x, None)
    atr = run_kernel(rs[1], x, None)[0]["value"].copy()
    atr[~(atr > 0.0)] = np.nan  # undefined or zero: no scale to measure in
    if not np.isfinite(atr).any():
        return PatternsCore([], [])
    pivots: dict[str, list[Pivot]] = {}
    for name in ("high", "low"):
        idx = np.flatnonzero(np.isfinite(swing_out[name]))
        pivots[name] = [Pivot(float(swing_out[name][i]), int(i) - k, int(i)) for i in idx]
    highs, lows = pivots["high"], pivots["low"]
    close, ts = bars.close, bars.ts

    every: dict[Kind, list[Detection]] = {}  # all detections (the history)
    shown: list[Detection] = []
    for kind in wanted:
        if kind in ("range", "channel"):
            pp = _prep(bars, atr, highs, lows, k)
            past, current = _scan_kind(kind, pp, ts, horizon)
            every[kind] = past + current
            shown += current
            continue
        cands: list[_Cand] = []
        if kind == "double_top":
            cands = _double(kind, highs, lows, 1.0, atr, close)
        elif kind == "double_bottom":
            cands = _double(kind, lows, highs, -1.0, atr, close)
        elif kind == "head_shoulders":
            cands = _head_shoulders(kind, highs, lows, 1.0, atr, close)
        else:
            cands = _head_shoulders(kind, highs, lows, -1.0, atr, close)
        every[kind] = [_finish(c, ts, close, atr, horizon) for c in _non_overlapping(cands)]
        shown += every[kind]
    shown.sort(key=lambda d: (d.end_ts, d.start_ts), reverse=True)
    return PatternsCore(
        detections=shown[:MAX_DETECTIONS], history=[_history(kd, every[kd]) for kd in wanted]
    )


def _scan_kind(
    kind: Kind, pp: _Prep, ts: NDArray[np.int64], horizon: int
) -> tuple[list[Detection], list[Detection]]:
    """(earlier detections over the whole window, the one ending at the last bar or [])."""
    n = len(pp.close)

    def range_start(e: int, w: int) -> int | None:
        r = _range_at(pp, e, w)
        return None if r is None else e - r[0] + 1

    def range_holds(s: int, e: int) -> bool:
        return _range_at_span(pp, s, e) is not None

    def channel_start(e: int, w: int) -> int | None:
        r = _channel_at(pp, e, w)
        return None if r is None else e - r[0] + 1

    def channel_holds(s: int, e: int) -> bool:
        fit = _fit(pp, s, e)
        return fit is not None and fit[0] >= CHANNEL_R2

    def build(s: int, e: int) -> _Cand | None:
        return _range_cand(pp, s, e) if kind == "range" else _channel_cand(pp, s, e)

    if kind == "range":
        spans = _scan(n, RANGE_STRIDE, RANGE_MAX_N, range_start, range_holds)
        cur_start = range_start(n - 1, n)
    else:
        spans = _scan(n, CHANNEL_STRIDE, CHANNEL_NS[-1], channel_start, channel_holds)
        cur_start = channel_start(n - 1, n)
    cur_cand = build(cur_start, n - 1) if cur_start is not None else None
    past: list[Detection] = []
    for s, e in spans:
        if cur_cand is not None and e >= cur_cand.start_bar:
            continue  # this is the current one
        c = build(s, e)
        if c is not None:
            past.append(_finish(c, ts, pp.close, pp.atr, horizon))
    current = [_finish(cur_cand, ts, pp.close, pp.atr, horizon)] if cur_cand is not None else []
    return past, current
