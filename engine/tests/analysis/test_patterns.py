"""Pattern detection on hand-built series.

Every series here is a piecewise-linear close path with a fixed wick on both sides. While the
close moves at most `wick` per bar, the true range is exactly `2 * wick`, so the ATR is exactly
`2 * wick` once it is defined (from bar 13). With wick 1 one ATR is 2.0 in price, which makes the
numeric rules of the patterns checkable by hand. Expected results below are worked out on paper
(comments show the arithmetic), never taken from the code under test.
"""

import json
import math
from typing import Any

import numpy as np
import pytest

from quantora_engine.analysis import patterns as pt
from quantora_engine.analysis.stats import StatBars

DAY = 86_400_000
ATR = 2.0  # wick 1


def path(points: list[tuple[int, float]], *, wick: float = 1.0) -> StatBars:
    """Closes interpolated linearly between (bar, close) waypoints; high/low = close +/- wick."""
    close: list[float] = [points[0][1]]
    for (b0, c0), (b1, c1) in zip(points, points[1:], strict=False):
        assert b1 > b0
        for j in range(1, b1 - b0 + 1):
            close.append(c1 if j == b1 - b0 else c0 + (c1 - c0) * j / (b1 - b0))
    c = np.array(close)
    assert np.abs(np.diff(c)).max() <= wick + 1e-9, "step too large: the ATR would not be 2*wick"
    m = len(c)
    return StatBars(
        ts=np.arange(m, dtype=np.int64) * DAY,
        high=c + wick,
        low=c - wick,
        close=c,
        volume=np.full(m, 1000.0),
        volume_missing=np.zeros(m, dtype=np.bool_),
    )


def mirror(bars: StatBars, total: float = 300.0) -> StatBars:
    return StatBars(
        ts=bars.ts,
        high=total - bars.low,
        low=total - bars.high,
        close=total - bars.close,
        volume=bars.volume,
        volume_missing=bars.volume_missing,
    )


def run(bars: StatBars, kinds: list[str], **kw: Any) -> pt.PatternsCore:
    args: dict[str, Any] = {"k": 2, "horizon": 20} | kw
    return pt.compute_patterns(bars, tf="1D", kinds=kinds, **args)  # type: ignore[arg-type]


def ts(i: int) -> int:
    return i * DAY


# --- double top ------------------------------------------------------------------------------
# Wick 1: a pivot high is close + 1, a pivot low is close - 1.
# top1 close 119 (pivot 120) at bar 35; dip close 116 (pivot low 115) at bar 41;
# top2 close 119.4 (pivot 120.4) at bar 50. Tops differ by 0.4 = 0.2 ATR (<= 0.5), are 15 bars
# apart, and the dip is 120 - 115 = 5 = 2.5 ATR below the lower top (>= 1.5). Neckline 115.
# After top2 the close falls 0.9 a bar: bar 54 = 115.8, bar 55 = 114.9, the first close below
# 115, so the pattern confirms at bar 55 (the second top is known at bar 50 + 2 = 52).

BASE_TOP = [(0, 100.0), (15, 100.0), (35, 119.0), (41, 116.0), (50, 119.4), (55, 114.9)]


def double_top(tail: list[tuple[int, float]]) -> StatBars:
    return path(BASE_TOP + tail)


FOLLOWED = [(66, 105.0), (90, 105.0)]  # keeps falling 0.9 a bar to 105, then flat


def test_double_top_detected_on_synthetic_series() -> None:
    res = run(double_top(FOLLOWED), ["double_top"])
    assert len(res.detections) == 1
    d = res.detections[0]
    assert d.kind == "double_top" and d.direction == "down"
    assert [(p.ts, p.price, p.role) for p in d.points] == [
        (ts(35), pytest.approx(120.0), "first_top"),
        (ts(41), pytest.approx(115.0), "dip"),
        (ts(50), pytest.approx(120.4), "second_top"),
    ]
    assert (d.start_ts, d.end_ts) == (ts(35), ts(50))
    assert d.status == "confirmed" and d.confirmed_ts == ts(55)
    assert d.neckline is not None
    assert (d.neckline.ts0, d.neckline.price0) == (ts(35), pytest.approx(115.0))
    assert (d.neckline.ts1, d.neckline.price1) == (ts(50), pytest.approx(115.0))
    assert d.id == f"double_top:{ts(35)}:{ts(50)}"


def test_double_bottom_detected() -> None:
    res = run(mirror(double_top(FOLLOWED)), ["double_bottom"])
    assert len(res.detections) == 1
    d = res.detections[0]
    assert d.kind == "double_bottom" and d.direction == "up"
    assert [(p.ts, p.price, p.role) for p in d.points] == [
        (ts(35), pytest.approx(180.0), "first_bottom"),  # 300 - 120
        (ts(41), pytest.approx(185.0), "rally"),  # 300 - 115
        (ts(50), pytest.approx(179.6), "second_bottom"),  # 300 - 120.4
    ]
    assert d.status == "confirmed" and d.confirmed_ts == ts(55)
    assert res.detections[0].outcome == "followed"


def test_double_top_near_miss_not_detected() -> None:
    # tops 0.6 ATR apart: second pivot 120 + 1.2 = 121.2 (close 120.2); everything else as base
    apart = path(
        [(0, 100.0), (15, 100.0), (35, 119.0), (41, 116.0), (50, 120.2), (55, 115.7)]
        + [(66, 105.0), (90, 105.0)]
    )
    assert run(apart, ["double_top"]).detections == []
    # dip 1.4 ATR: lower top pivot 120, dip pivot low 117.2 (close 118.2), 120 - 117.2 = 2.8
    shallow = path(
        [(0, 100.0), (15, 100.0), (35, 119.0), (41, 118.2), (50, 119.4), (55, 114.9)]
        + [(66, 105.0), (90, 105.0)]
    )
    assert run(shallow, ["double_top"]).detections == []
    # the same shapes with the numbers inside the rules are found (sanity of the builders)
    assert len(run(double_top(FOLLOWED), ["double_top"]).detections) == 1


def test_double_top_separation_bounds() -> None:
    # top2 only 8 bars after top1 (< 10), dip bar between
    close = path(
        [(0, 100.0), (15, 100.0), (35, 119.0), (38, 116.0), (43, 119.4), (48, 114.9)]
        + [(60, 105.0), (90, 105.0)]
    )
    assert run(close, ["double_top"]).detections == []


# --- head and shoulders ----------------------------------------------------------------------
# pivots (wick 1): left shoulder 120 (close 119, bar 30), left trough 112 (close 113, bar 40),
# head 126 (close 125, bar 52), right trough 112.5 (close 113.5, bar 64), right shoulder 120.6
# (close 119.6, bar 76). Shoulders differ by 0.6 = 0.3 ATR; the head is 126 - 120.6 = 5.4 above
# the higher shoulder (2.7 ATR). Neckline through (40, 112) and (64, 112.5):
# value(j) = 112 + 0.5 * (j - 40) / 24. After the right shoulder the close falls 0.8 a bar:
# bar 84 = 113.2 (neckline 112.9167, above it), bar 85 = 112.4 (neckline 112.9375), so the
# first close through the neckline is bar 85 (the shoulder is known at bar 78).


def hs_path(
    rs_close: float = 119.6,
    head_close: float = 125.0,
    tail: list[tuple[int, float]] | None = None,
) -> StatBars:
    fall_end = rs_close - 16.0  # 0.8 a bar over 20 bars
    return path(
        [
            (0, 100.0), (10, 100.0), (30, 119.0), (40, 113.0), (52, head_close),
            (64, 113.5), (76, rs_close), (96, fall_end),
        ]
        + (tail or [])
    )  # fmt: skip


def test_head_shoulders_detected() -> None:
    res = run(hs_path(), ["head_shoulders"])
    assert len(res.detections) == 1
    d = res.detections[0]
    assert d.kind == "head_shoulders" and d.direction == "down"
    assert [(p.ts, p.price, p.role) for p in d.points] == [
        (ts(30), pytest.approx(120.0), "left_shoulder"),
        (ts(40), pytest.approx(112.0), "left_trough"),
        (ts(52), pytest.approx(126.0), "head"),
        (ts(64), pytest.approx(112.5), "right_trough"),
        (ts(76), pytest.approx(120.6), "right_shoulder"),
    ]
    assert d.neckline is not None
    assert (d.neckline.ts0, d.neckline.price0) == (ts(40), pytest.approx(112.0))
    assert (d.neckline.ts1, d.neckline.price1) == (ts(64), pytest.approx(112.5))
    assert d.status == "confirmed" and d.confirmed_ts == ts(85)


def test_inverse_head_shoulders_detected() -> None:
    res = run(mirror(hs_path()), ["inverse_head_shoulders"])
    assert len(res.detections) == 1
    d = res.detections[0]
    assert d.kind == "inverse_head_shoulders" and d.direction == "up"
    assert [(p.ts, p.price) for p in d.points] == [
        (ts(30), pytest.approx(180.0)),  # 300 - 120
        (ts(40), pytest.approx(188.0)),  # 300 - 112
        (ts(52), pytest.approx(174.0)),  # 300 - 126
        (ts(64), pytest.approx(187.5)),  # 300 - 112.5
        (ts(76), pytest.approx(179.4)),  # 300 - 120.6
    ]
    assert d.status == "confirmed" and d.confirmed_ts == ts(85)


def test_head_shoulders_near_misses_not_detected() -> None:
    # shoulders 0.6 ATR apart: right shoulder pivot 121.2 (close 120.2) vs left 120
    assert run(hs_path(rs_close=120.2), ["head_shoulders"]).detections == []
    # head 0.9 ATR above the higher shoulder: shoulders 120 and 120.6, head 122.4 (close 121.4)
    assert run(hs_path(head_close=121.4), ["head_shoulders"]).detections == []
    # head exactly in the rules is found with the same builder
    assert len(run(hs_path(head_close=123.0), ["head_shoulders"]).detections) == 1


# --- confirmation, outcomes ------------------------------------------------------------------


def test_confirmation_uses_close_through_level() -> None:
    bars = double_top(FOLLOWED)
    # bar 53 has a wick (low 114.9) below the neckline 115 but its close (116.7) is above it
    low = bars.low.copy()
    low[53] = 114.9
    wicked = StatBars(bars.ts, bars.high, low, bars.close, bars.volume, bars.volume_missing)
    d = run(wicked, ["double_top"]).detections[0]
    assert d.confirmed_ts == ts(55)  # not bar 53
    # a close exactly on the level is not a break: shift the whole path so bar 55 closes at 115
    flat_end = path(BASE_TOP[:-1] + [(55, 115.0), (56, 115.0), (57, 114.0), (90, 114.0)])
    d2 = run(flat_end, ["double_top"]).detections[0]
    assert d2.confirmed_ts == ts(57)


def test_unconfirmed_pattern_has_null_confirmed_ts() -> None:
    # the price stays above the neckline for good: 60 bars after the second top is known
    # (bar 52) the window closes, so the pattern is unconfirmed; with fewer bars it is pending
    stays = path(
        [(0, 100.0), (15, 100.0), (35, 119.0), (41, 116.0), (50, 119.4), (60, 118.0), (140, 118.0)]
    )
    d = run(stays, ["double_top"]).detections[0]
    assert d.status == "unconfirmed" and d.confirmed_ts is None
    assert d.outcome is None and d.favourable_atr is None and d.adverse_atr is None
    short = path(
        [(0, 100.0), (15, 100.0), (35, 119.0), (41, 116.0), (50, 119.4), (60, 118.0), (80, 118.0)]
    )
    d = run(short, ["double_top"]).detections[0]
    assert d.status == "pending" and d.confirmed_ts is None and d.outcome is None
    # a pattern that is known at the last bar has no later bars to confirm it
    cut = path([(0, 100.0), (15, 100.0), (35, 119.0), (41, 116.0), (50, 119.4), (52, 118.0)])
    d = run(cut, ["double_top"]).detections[0]
    assert d.status == "pending" and d.confirmed_ts is None


def test_outcome_followed_opposed_neither_hand_cases() -> None:
    # c0 = 114.9 (bar 55), one ATR = 2.0, horizon 20 bars (bars 56..75)
    # followed: falls to 105 at bar 66 and stays: favourable 114.9 - 105 = 9.9 = 4.95 ATR,
    # adverse 0 (the close never gets above c0); the first 1 ATR move is down (bar 57: 113.1 is
    # 1.8 below, bar 58: 112.2 is 2.7 below)
    d = run(double_top(FOLLOWED), ["double_top"]).detections[0]
    assert d.outcome == "followed"
    assert d.favourable_atr == pytest.approx(4.95) and d.adverse_atr == pytest.approx(0.0)
    # opposed: rises 1 a bar for 10 bars (to 124.9) then flat: adverse 10 / 2 = 5 ATR, first
    # 1 ATR move is up (bar 57 = 116.9 is 2.0 above)
    d = run(double_top([(65, 124.9), (90, 124.9)]), ["double_top"]).detections[0]
    assert d.outcome == "opposed"
    assert d.adverse_atr == pytest.approx(5.0) and d.favourable_atr == pytest.approx(0.0)
    # neither: flat at 114.9: no 1 ATR move either way inside the window
    d = run(double_top([(90, 114.9)]), ["double_top"]).detections[0]
    assert d.outcome == "neither"
    assert d.favourable_atr == pytest.approx(0.0) and d.adverse_atr == pytest.approx(0.0)
    # order matters: down 3 over 3 bars (bar 57 is 2.0 below: the favourable 1 ATR move comes
    # first), then up 8 over 8 bars (to 119.9, 5.0 above c0 = 2.5 ATR adverse)
    d = run(double_top([(58, 111.9), (66, 119.9), (90, 119.9)]), ["double_top"]).detections[0]
    assert d.outcome == "followed"
    assert d.favourable_atr == pytest.approx(1.5) and d.adverse_atr == pytest.approx(2.5)
    # a move of 0.9 ATR (1.8) either way is not enough: neither
    d = run(double_top([(58, 113.1), (90, 113.1)]), ["double_top"]).detections[0]
    assert d.outcome == "neither"
    assert d.favourable_atr == pytest.approx(0.9)


def test_outcome_pending_when_window_runs_past_data() -> None:
    # confirmed at bar 55; the window is bars 56..75; data ends at bar 70
    d = run(double_top([(66, 105.0), (70, 105.0)]), ["double_top"]).detections[0]
    assert d.status == "confirmed" and d.confirmed_ts == ts(55)
    assert d.outcome == "pending"
    assert d.favourable_atr is None and d.adverse_atr is None
    # one more bar than the window needs: bar 75 is the last window bar, so it is classified
    d = run(double_top([(66, 105.0), (75, 105.0)]), ["double_top"]).detections[0]
    assert d.outcome == "followed"
    # one bar short
    d = run(double_top([(66, 105.0), (74, 105.0)]), ["double_top"]).detections[0]
    assert d.outcome == "pending"


def test_later_bars_do_not_change_earlier_detection() -> None:
    base = double_top(FOLLOWED)  # 91 bars
    more = path(BASE_TOP + FOLLOWED + [(110, 120.0), (135, 100.0)])
    assert len(more.close) > len(base.close)
    a = run(base, ["double_top"]).detections
    b = run(more, ["double_top"]).detections
    first = next(d for d in b if d.id == a[0].id)
    assert first.points == a[0].points and first.confirmed_ts == a[0].confirmed_ts
    assert first.neckline == a[0].neckline and first.status == a[0].status
    # head and shoulders too
    h0 = run(hs_path(), ["head_shoulders"]).detections[0]
    longer = hs_path(tail=[(126, 130.0), (170, 90.0)])
    h1 = next(d for d in run(longer, ["head_shoulders"]).detections if d.id == h0.id)
    assert h1.points == h0.points and h1.confirmed_ts == h0.confirmed_ts


def test_overlap_rule_one_detection_per_pivots() -> None:
    # three equal tops (pivot 120) with two dips (pivot 115): the pairs (1,2) and (2,3) share
    # the middle top, so only the earlier pair is reported
    triple = path(
        [(0, 100.0), (15, 100.0), (35, 119.0), (41, 116.0), (50, 119.0), (56, 116.0),
         (65, 119.0), (80, 105.0), (105, 105.0)]
    )  # fmt: skip
    dets = run(triple, ["double_top"]).detections
    assert len(dets) == 1
    assert (dets[0].start_ts, dets[0].end_ts) == (ts(35), ts(50))
    assert run(triple, ["double_top"]).history[0].count == 1


# --- range -----------------------------------------------------------------------------------
# Closes zigzag between 100 and `top` every 7 bars; wick 1 -> highs reach top + 1, lows 99, and
# the ATR is 2.0 (legs move < 1 a bar). Range height (top + 1) - 99; mean ATR 2.0.
# top 105.8: height 7.8 -> 3.9 ATR (passes); top 106.2: 8.2 -> 4.1 ATR (fails).


def zig(top: float, legs: int = 10) -> StatBars:
    pts = [(0, 100.0)]
    for i in range(1, legs + 1):
        pts.append((7 * i, top if i % 2 == 1 else 100.0))
    return path(pts)


def test_range_detected_and_4_1_atr_not() -> None:
    bars = zig(105.8)  # 71 bars; the ATR is defined from bar 13, so the window is bars 13..70
    res = run(bars, ["range"])
    assert len(res.detections) == 1
    d = res.detections[0]
    assert d.kind == "range" and d.direction == "either"
    assert d.end_ts == ts(70) and d.start_ts == ts(13)
    assert d.detail["n"] == 58
    assert d.detail["height_atr"] == pytest.approx(3.9)
    roles = {p.role: p for p in d.points}
    assert roles["upper_start"].price == pytest.approx(106.8)
    assert roles["lower_end"].price == pytest.approx(99.0)
    assert (roles["upper_start"].ts, roles["upper_end"].ts) == (ts(13), ts(70))
    assert d.confirmed_ts is None and d.status == "pending" and d.outcome is None
    assert run(zig(106.2), ["range"]).detections == []


def test_range_needs_two_pivots_at_each_edge() -> None:
    # three legs only: 100 -> 105.8 -> 100 -> 105.8 has two pivot highs? (legs 1 and 3, the last
    # unconfirmed with k = 2 only if it is within 2 bars of the end). A single swing is no range.
    one_swing = path([(0, 100.0), (20, 100.0), (27, 105.8), (34, 100.0), (60, 100.0)])
    assert run(one_swing, ["range"]).detections == []


# --- channel ---------------------------------------------------------------------------------
# wick 2 -> ATR 4.0 (the close moves at most 2 a bar). Closes: 0.25 * i plus a triangle wave
# (period 12, amplitude A) over exactly 30 bars. R^2 comes from an independent np.polyfit.


def chan(amp: float, n: int = 60) -> tuple[StatBars, float, float]:
    base = 0.25 * np.arange(n)
    phase = np.arange(n) % 12
    wave = np.where(phase < 6, phase, 12 - phase) / 6.0 * 2.0 * amp - amp
    c = 100.0 + base + wave
    ref = np.polyfit(np.arange(n), c, 1)
    resid = c - np.polyval(ref, np.arange(n))
    r2 = 1.0 - float((resid**2).sum() / ((c - c.mean()) ** 2).sum())
    bars = StatBars(
        ts=np.arange(n, dtype=np.int64) * DAY,
        high=c + 2.0,
        low=c - 2.0,
        close=c,
        volume=np.full(n, 1000.0),
        volume_missing=np.zeros(n, dtype=np.bool_),
    )
    assert np.abs(np.diff(c)).max() <= 2.0
    return bars, r2, float(ref[0])


def amp_for(target: float) -> float:
    lo, hi = 0.0, 4.0
    for _ in range(60):
        mid = (lo + hi) / 2
        if chan(mid)[1] > target:
            lo = mid
        else:
            hi = mid
    return (lo + hi) / 2


def test_channel_detected_and_r2_084_not() -> None:
    bars, r2, slope = chan(amp_for(0.9))
    assert 0.89 < r2 < 0.91
    res = run(bars, ["channel"])
    assert len(res.detections) == 1
    d = res.detections[0]
    assert d.kind == "channel" and d.direction == "either"
    assert d.detail["n"] == 60
    assert d.detail["r2"] == pytest.approx(r2, abs=1e-6)
    assert d.detail["slope_atr_per_bar"] == pytest.approx(slope / 4.0, abs=1e-6)
    roles = {p.role: p for p in d.points}
    assert {"upper_start", "upper_end", "lower_start", "lower_end"} <= set(roles)
    # parallel lines through the highest and lowest residual of the closes
    c = bars.close
    fit = np.polyfit(np.arange(60), c, 1)
    resid = c - np.polyval(fit, np.arange(60))
    upper_end = np.polyval(fit, 59) + resid.max()
    lower_end = np.polyval(fit, 59) + resid.min()
    assert roles["upper_end"].price == pytest.approx(upper_end)
    assert roles["lower_end"].price == pytest.approx(lower_end)
    below, r2_below, _ = chan(amp_for(0.84))
    assert 0.835 < r2_below < 0.845
    assert run(below, ["channel"]).detections == []


# --- history, strictness, degenerate inputs --------------------------------------------------


def unit(b0: int, p0: float) -> list[tuple[int, float]]:
    """The base double top shifted to start flat at close p0 on bar b0 (break at b0 + 55)."""
    return [
        (b0, p0), (b0 + 15, p0), (b0 + 35, p0 + 19.0), (b0 + 41, p0 + 16.0),
        (b0 + 50, p0 + 19.4), (b0 + 55, p0 + 14.9),
    ]  # fmt: skip


def chain() -> StatBars:
    """Two double tops one after the other, each worked out by hand like the base case.

    Unit A (bars 0..90, base 100): the followed tail, so favourable 4.95 ATR, adverse 0.
    Unit B (bars 90..180, base 105): after its break (bar 145, close 119.9) the close climbs
    1 a bar for 10 bars, so adverse 10 / 2 = 5 ATR, favourable 0: opposed. Its pivots are far
    from unit A's (tops 125 and 125.4 against 120 and 120.4), so no extra pair forms.
    """
    pts = unit(0, 100.0) + [(66, 105.0), (90, 105.0)]
    pts += unit(90, 105.0)[1:] + [(155, 129.9), (180, 129.9)]
    return path(sorted(dict.fromkeys(pts)))


def test_history_counts_sum_and_small_sample_flag() -> None:
    bars = chain()
    res = run(bars, ["double_top"])
    row = res.history[0]
    assert row.kind == "double_top" and row.count == 2
    # unit A: followed (its window, bars 56..75, lies inside the data), unit B: opposed
    assert (row.followed, row.opposed, row.neither, row.pending) == (1, 1, 0, 0)
    assert row.classified == row.followed + row.opposed + row.neither == 2
    assert row.small_sample is True  # 2 < 20
    assert row.median_favourable_atr == pytest.approx((4.95 + 0.0) / 2)
    assert row.median_adverse_atr == pytest.approx((0.0 + 5.0) / 2)
    # exactly 20 detections is no longer a small sample
    assert pt.is_small_sample(19) is True and pt.is_small_sample(20) is False
    # a kind that was not asked for has no row; an asked-for kind without detections has zeros
    both = run(bars, ["double_top", "head_shoulders"])
    assert [r.kind for r in both.history] == ["double_top", "head_shoulders"]
    hs = both.history[1]
    assert (hs.count, hs.classified, hs.median_favourable_atr, hs.small_sample) == (
        0, 0, None, True,
    )  # fmt: skip


def test_flat_short_and_empty_windows_return_empty_lists() -> None:
    kinds = list(pt.KINDS)
    # empty and shorter than 2k + 1: nothing to analyse
    empty = StatBars(
        ts=np.array([], dtype=np.int64), high=np.array([]), low=np.array([]),
        close=np.array([]), volume=np.array([]), volume_missing=np.array([], dtype=np.bool_),
    )  # fmt: skip
    for bars in (empty, path([(0, 100.0), (3, 100.0)])):
        res = run(bars, kinds, k=5)
        assert res.detections == [] and res.history == []
    # a flat series with no wicks has no usable ATR: nothing to analyse
    flat0 = path([(0, 100.0), (60, 100.0)], wick=0.0)
    res = run(flat0, kinds)
    assert res.detections == [] and res.history == []
    # a flat series with wicks has an ATR but no pivots: no detections, zero counts
    flat = path([(0, 100.0), (80, 100.0)])
    res = run(flat, kinds)
    assert res.detections == []
    assert [r.kind for r in res.history] == kinds and all(r.count == 0 for r in res.history)


def test_patterns_json_strict() -> None:
    results = [
        run(double_top(FOLLOWED), list(pt.KINDS)),
        run(hs_path(), list(pt.KINDS)),
        run(zig(105.8), list(pt.KINDS)),
        run(chan(amp_for(0.65))[0], list(pt.KINDS)),
        run(path([(0, 100.0), (3, 100.0)]), list(pt.KINDS), k=5),
    ]
    for res in results:
        text = json.dumps(
            {
                "d": [d.model_dump(mode="json") for d in res.detections],
                "h": [h.model_dump(mode="json") for h in res.history],
            },
            allow_nan=False,
        )
        json.loads(text)
        for d in res.detections:
            nums = [p.price for p in d.points] + [v for v in d.detail.values() if v is not None]
            assert all(math.isfinite(x) for x in nums)


def test_detections_capped_at_40_most_recent_first() -> None:
    # 45 double tops in a row, each unit 90 bars, each starting 5 above the last (so the tops
    # of neighbouring units are more than 0.5 ATR apart and no extra pair forms)
    pts: list[tuple[int, float]] = []
    for i in range(45):
        p0 = 100.0 + 5.0 * i
        pts += unit(90 * i, p0) + [(90 * i + 66, p0 + 5.0)]
    pts.append((90 * 45, 100.0 + 5.0 * 45))
    res = run(path(sorted(dict.fromkeys(pts))), ["double_top"])
    assert len(res.detections) == 40
    ends = [d.end_ts for d in res.detections]
    assert ends == sorted(ends, reverse=True)
    assert res.history[0].count == 45  # the history counts every detection, not only 40


def test_range_history_counts_earlier_range_and_its_breakout() -> None:
    # range 1: zigzag 100..105.8 (highs to 106.8) over bars 0..70, then a climb of 1 a bar to
    # 130 at bar 100: bar 78 closes 108 and bar 79 closes 109, the first close 2.0 (1 ATR) above
    # the top 106.8 is bar 79 (108.8 or more). Then range 2: zigzag 130..135.8 over bars
    # 100..170. Range 2 ends at the last bar and is the one shown.
    pts: list[tuple[int, float]] = [(0, 100.0)]
    for i in range(1, 11):
        pts.append((7 * i, 105.8 if i % 2 == 1 else 100.0))
    pts.append((100, 130.0))
    for i in range(1, 11):
        pts.append((100 + 7 * i, 135.8 if i % 2 == 1 else 130.0))
    res = run(path(pts), ["range"])
    assert [d.end_ts for d in res.detections] == [ts(170)]
    row = res.history[0]
    # range 1 broke out upward at bar 79 (close 109.0 >= 106.8 + 2) and the close then rose by
    # far more than 1 ATR in the next 20 bars: followed. Range 2 has no later bars.
    assert row.count == 2 and (row.followed, row.opposed, row.neither) == (1, 0, 0)
    assert row.classified == 1 and row.pending == 0
    assert row.small_sample is True


# --- final review fixes ----------------------------------------------------------------------


def test_double_bottom_rally_rule_and_height() -> None:
    # The mirror of the double top near misses: a rally of 1.4 ATR (pivot 120 -> 117.2 mirrored)
    # is not a double bottom, tops 0.6 ATR apart neither
    apart = path(
        [(0, 100.0), (15, 100.0), (35, 119.0), (41, 116.0), (50, 120.2), (55, 115.7)]
        + [(66, 105.0), (90, 105.0)]
    )
    shallow = path(
        [(0, 100.0), (15, 100.0), (35, 119.0), (41, 118.2), (50, 119.4), (55, 114.9)]
        + [(66, 105.0), (90, 105.0)]
    )
    assert run(mirror(apart), ["double_bottom"]).detections == []
    assert run(mirror(shallow), ["double_bottom"]).detections == []
    # a rally of 1.6 ATR is found, as is the same dip on the top side: pivot 120 and dip close
    # 118.0 (pivot low 117.0 -> 3.0 below the lower top = 1.5 ATR is the edge, so use 117.8:
    # pivot 116.8, 3.2 = 1.6 ATR)
    ok = path(
        [(0, 100.0), (15, 100.0), (35, 119.0), (41, 117.8), (50, 119.4), (55, 114.9)]
        + [(66, 105.0), (90, 105.0)]
    )
    for bars, kind in ((ok, "double_top"), (mirror(ok), "double_bottom")):
        dets = run(bars, [kind]).detections
        assert len(dets) == 1
        assert dets[0].detail["height_atr"] == pytest.approx(1.6)
    # height is the depth of the dip below the lower top in ATR: (120 - 115) / 2 = 2.5
    for bars, kind in (
        (double_top(FOLLOWED), "double_top"),
        (mirror(double_top(FOLLOWED)), "double_bottom"),
    ):
        assert run(bars, [kind]).detections[0].detail["height_atr"] == pytest.approx(2.5)


def test_channel_is_scale_free() -> None:
    bars, _, _ = chan(amp_for(0.9))
    base = run(bars, ["channel"]).detections
    assert len(base) == 1
    for factor in (1e-5, 1e-7, 1e-9):
        small = StatBars(
            bars.ts, bars.high * factor, bars.low * factor, bars.close * factor,
            bars.volume, bars.volume_missing,
        )  # fmt: skip
        got = run(small, ["channel"]).detections
        assert len(got) == 1
        assert got[0].detail["n"] == base[0].detail["n"]
        assert got[0].detail["r2"] == pytest.approx(base[0].detail["r2"], abs=1e-6)
        assert got[0].detail["slope_atr_per_bar"] == pytest.approx(
            base[0].detail["slope_atr_per_bar"], abs=1e-6
        )
    # a constant-close window is still no channel at any scale
    for factor in (1.0, 1e-7):
        flat = path([(0, 100.0), (60, 100.0)])
        flat = StatBars(
            flat.ts, flat.high * factor, flat.low * factor, flat.close * factor,
            flat.volume, flat.volume_missing,
        )  # fmt: skip
        assert run(flat, ["channel"]).detections == []


def test_small_sample_is_based_on_classified_not_count() -> None:
    pts: list[tuple[int, float]] = []
    for i in range(45):
        p0 = 100.0 + 5.0 * i
        pts += unit(90 * i, p0) + [(90 * i + 66, p0 + 5.0)]
    pts.append((90 * 45, 100.0 + 5.0 * 45))
    res = run(path(sorted(dict.fromkeys(pts))), ["double_top"])
    full = pt._history("double_top", res.detections + [])  # 40 shown of 45
    assert full.count == 40 and full.classified == 40 and full.small_sample is False
    stripped = [
        d.model_copy(update={"outcome": None, "favourable_atr": None, "adverse_atr": None})
        if i >= 15
        else d
        for i, d in enumerate(res.detections)
    ]
    row = pt._history("double_top", stripped)
    assert row.count == 40 and row.classified == 15 and row.small_sample is True


def test_rule_texts_state_the_confirmation_window() -> None:
    for kind in pt.KINDS:
        assert "60 bars" in pt.RULES[kind], kind
    assert "lowest" in pt.RULES["double_top"] and "highest" in pt.RULES["double_bottom"]


# --- triangles, wedges, flags and pennants (2D.3) ---------------------------------------------
# Wick 3, so one ATR is 6 and a pivot high is close + 3, a pivot low close - 3. Each shape is
# given by its pivots (bar, pivot price); the closes zig-zag through them with steps of at most
# 3 (so the ATR stays exactly 6). Lines run through the pivot prices; a close through a line is
# a close beyond that price.

W3 = 3.0
TREND = list(pt.TREND_KINDS)


def shape(
    highs: list[tuple[int, float]],
    lows: list[tuple[int, float]],
    tail: list[tuple[int, float]],
    lead: list[tuple[int, float]] | None = None,
) -> StatBars:
    way = sorted(
        [(b, p - W3) for b, p in highs] + [(b, p + W3) for b, p in lows],
    )
    first = way[0][0]
    start = lead or [(0, 110.0), (first - 8, 110.0)]
    return path(start + way + [t for t in tail if t[0] > way[-1][0]], wick=W3)


def trend_kinds(bars: StatBars, k: int = 2) -> list[str]:
    res = run(bars, TREND, k=k)
    return sorted(d.kind for d in res.detections)


# Ascending triangle: highs at 20, 34, 48 all 120 (flat); lows at 27, 41, 55 are 102, 107, 112
# (rising 5 per 14 bars). Start (bar 20): upper 120, lower 102 - 2.5 = 99.5, width 20.5. Last
# pivot bar 55 (known at 57), span 35: width 120 - 112 = 8, which is 0.39 of 20.5 (<= 0.6).
# The upper line moves 0, the lower 5/14 * 35 = 12.5 = 0.61 of the start width. The path then
# climbs 1 a bar from (55, 115): bar 60 closes at 120 exactly (not through), bar 61 at 121.
ASC_H = [(20, 120.0), (34, 120.0), (48, 120.0)]
ASC_L = [(27, 102.0), (41, 107.0), (55, 112.0)]
ASC_UP = [(65, 125.0), (90, 150.0)]


def ascending(highs: list[tuple[int, float]] | None = None, tail: list | None = None) -> StatBars:  # type: ignore[type-arg]
    return shape(highs or ASC_H, ASC_L, [(55, 115.0)] + (tail or ASC_UP))


def test_ascending_triangle_detected_and_confirmed_by_a_close_through_the_top() -> None:
    res = run(ascending(), TREND)
    assert [d.kind for d in res.detections] == ["ascending_triangle"]
    d = res.detections[0]
    assert d.direction == "up" and d.status == "confirmed" and d.neckline is None
    assert d.start_ts == ts(20) and d.end_ts == ts(55)
    assert d.confirmed_ts == ts(61)  # bar 60 is exactly on the line: not through it
    assert {p.role: (p.ts, p.price) for p in d.points} == {
        "upper_start": (ts(20), pytest.approx(120.0)),
        "upper_end": (ts(55), pytest.approx(120.0)),
        "lower_start": (ts(20), pytest.approx(99.5)),
        "lower_end": (ts(55), pytest.approx(112.0)),
    }
    assert d.detail["start_width_atr"] == pytest.approx(20.5 / 6.0)
    assert d.detail["end_width_atr"] == pytest.approx(8.0 / 6.0)
    assert d.detail["upper_move_atr"] == pytest.approx(0.0, abs=1e-9)
    assert d.detail["lower_move_atr"] == pytest.approx(12.5 / 6.0)
    assert d.outcome == "followed" and d.favourable_atr is not None
    assert "ascending_triangle" in res.history[0].kind or res.history[0].kind in TREND


def test_descending_triangle_is_the_mirror_and_breaks_down() -> None:
    res = run(mirror(ascending()), TREND)
    assert [d.kind for d in res.detections] == ["descending_triangle"]
    d = res.detections[0]
    assert d.direction == "down" and d.status == "confirmed" and d.confirmed_ts == ts(61)


def test_ascending_triangle_near_misses() -> None:
    # the middle high is 124.4 (LS miss 2.93 <= 3 = 0.5 ATR): still found; 124.6 (3.07): not
    near = [(20, 120.0), (34, 124.4), (48, 120.0)]
    assert "ascending_triangle" in trend_kinds(ascending(near))
    far = [(20, 120.0), (34, 124.6), (48, 120.0)]
    assert trend_kinds(ascending(far)) == []
    # a tilted top (120, 122, 124: moves 0.24 of the start width, more than 0.15) is no flat top
    tilted = [(20, 120.0), (34, 122.0), (48, 124.0)]
    assert "ascending_triangle" not in trend_kinds(ascending(tilted))
    # lows rising too slowly: the width at the last pivot stays above 0.6 of the start
    slow = shape(ASC_H, [(27, 102.0), (41, 104.0), (55, 106.0)], [(55, 109.0)] + ASC_UP)
    assert trend_kinds(slow) == []


def test_triangle_is_unconfirmed_when_the_other_line_breaks_first() -> None:
    # rises to 118 (so bar 55 is a pivot), then falls 2.25 a bar: bar 60 closes at 111.3 against a
    # lower line of 113.8, through it before any close above 120
    down_first = [(58, 118.0), (66, 100.0), (72, 100.0), (84, 130.0), (100, 130.0)]
    res = run(ascending(tail=down_first), ["ascending_triangle"])
    assert len(res.detections) == 1
    d = res.detections[0]
    assert d.status == "unconfirmed" and d.confirmed_ts is None and d.outcome is None


def test_triangle_pending_until_60_bars_pass() -> None:
    bars = shape(ASC_H, ASC_L, [(55, 115.0), (59, 115.0)])  # known at 57, data ends at 59
    res = run(bars, ["ascending_triangle"])
    assert [d.status for d in res.detections] == ["pending"]


# Symmetrical triangle: highs 126, 122, 118 at 20, 34, 48 (falling 4 per 14), lows 100, 103, 106
# at 27, 41, 55 (rising 3 per 14). Start width 126 - (100 - 1.5) = 27.5; at bar 55 the upper line
# is 116 and the lower 106: width 10 (0.36 of the start). Upper moves -10 (-0.36 of the start
# width), lower +7.5 (+0.27). The lines meet at bar 20 + 27.5 / 0.5 = 75. The path climbs 2 a bar
# from (55, 109): bar 58 closes at 115 against an upper line of 115.14, bar 59 at 117 against
# 114.86, the first close through it.
SYM_H = [(20, 126.0), (34, 122.0), (48, 118.0)]
SYM_L = [(27, 100.0), (41, 103.0), (55, 106.0)]
SYM_UP = [(65, 129.0), (90, 150.0)]


def symmetrical(tail: list[tuple[int, float]]) -> StatBars:
    return shape(SYM_H, SYM_L, [(55, 109.0)] + tail)


def test_symmetrical_triangle_records_the_breakout_side() -> None:
    up = run(symmetrical(SYM_UP), TREND)
    assert [d.kind for d in up.detections] == ["symmetrical_triangle"]
    d = up.detections[0]
    assert d.direction == "either" and d.status == "confirmed"
    assert d.confirmed_ts == ts(59) and d.detail["breakout"] == 1
    assert d.detail["upper_move_atr"] == pytest.approx(-10.0 / 6.0)
    assert d.detail["lower_move_atr"] == pytest.approx(7.5 / 6.0)
    down = run(mirror(symmetrical(SYM_UP)), TREND)
    assert [d.kind for d in down.detections] == ["symmetrical_triangle"]
    assert down.detections[0].detail["breakout"] == -1


def test_symmetrical_triangle_needs_both_lines_to_slope() -> None:
    # a flat top and a rising bottom is an ascending triangle, not a symmetrical one
    assert "symmetrical_triangle" not in trend_kinds(ascending())


def test_no_confirmation_after_the_lines_meet() -> None:
    # stays inside the lines (110.4 at bar 74: lines 110.07 and 110.57) past their meeting at 75
    inside = [(62, 110.4), (80, 110.4), (90, 130.0)]
    res = run(symmetrical(inside), ["symmetrical_triangle"])
    assert [d.status for d in res.detections] == ["unconfirmed"]


# Rising wedge: lows 90, 98, 106 at 20, 34, 48 (+8 per 14), highs 116, 119, 122 at 27, 41, 55
# (+3 per 14). Start width (bar 20) 116 - 1.5 - 90 = 24.5; at bar 55 the upper line is 122 and
# the lower 110: width 12 (0.49 of the start). Upper moves +7.5 (0.31 of the start width), lower
# +20 (0.82); they meet at bar 20 + 24.5 / (5/14) = 88.6. From the last pivot (55, close 119) the
# close falls 3 a bar: bar 58 closes at 110 against a lower line of 111.7, the first bar after
# the pivot is known (57) whose close is through it.
RW_L = [(20, 90.0), (34, 98.0), (48, 106.0)]
RW_H = [(27, 116.0), (41, 119.0), (55, 122.0)]


def rising_wedge() -> StatBars:
    return shape(RW_H, RW_L, [(55, 119.0), (65, 89.0), (80, 89.0)])


def test_rising_wedge_and_its_mirror_the_falling_wedge() -> None:
    res = run(rising_wedge(), TREND)
    assert [d.kind for d in res.detections] == ["rising_wedge"]
    d = res.detections[0]
    assert d.direction == "down" and d.status == "confirmed" and d.confirmed_ts == ts(58)
    assert d.detail["upper_move_atr"] == pytest.approx(7.5 / 6.0)
    assert d.detail["lower_move_atr"] == pytest.approx(20.0 / 6.0)
    mir = run(mirror(rising_wedge()), TREND)
    assert [d.kind for d in mir.detections] == ["falling_wedge"]
    assert mir.detections[0].direction == "up" and mir.detections[0].confirmed_ts == ts(58)


def test_wedge_near_miss_parallel_lines_are_no_wedge() -> None:
    # both lines rise 3 per 14: a rising channel, not converging
    par = shape(RW_H, [(20, 90.0), (34, 93.0), (48, 96.0)], [(55, 119.0), (65, 89.0)])
    assert trend_kinds(par) == []


# Flag: the close rises 3 a bar from 100 (bar 8) to 142 (bar 22): a pole of 42 = 7 ATR. Highs
# 145, 142, 139 at 22, 32, 42 and lows 130, 127, 124 at 27, 37, 47: both lines fall 3 per 10
# bars, start width 145 - (130 + 1.5) - ... = 13.5 (2.25 ATR, under half the pole), the same at
# bar 47. The path then rises 2 a bar from (47, 127): bar 51 closes at 135 against an upper line
# of 145 - 0.3 * 29 = 136.3 and bar 52 at 137 against 136.0, the first close through it.
POLE = [(0, 100.0), (8, 100.0)]
FLAG_H = [(22, 145.0), (32, 142.0), (42, 139.0)]
FLAG_L = [(27, 130.0), (37, 127.0), (47, 124.0)]


def pole_shape(highs: list[tuple[int, float]], lows: list[tuple[int, float]], top: float = 142.0,
               tail: list[tuple[int, float]] | None = None) -> StatBars:  # fmt: skip
    first = [(22, top)]
    way = sorted([(b, p - W3) for b, p in highs[1:]] + [(b, p + W3) for b, p in lows])
    return path(POLE + first + way + [t for t in (tail or []) if t[0] > way[-1][0]], wick=W3)


def test_flag_after_a_pole_and_confirmed_by_a_close_through_the_top() -> None:
    bars = pole_shape(FLAG_H, FLAG_L, tail=[(47, 127.0), (60, 153.0), (80, 153.0)])
    res = run(bars, TREND)
    assert [d.kind for d in res.detections] == ["flag"]
    d = res.detections[0]
    assert d.direction == "up" and d.status == "confirmed"
    assert d.detail["pole_atr"] == pytest.approx(7.0)
    assert d.confirmed_ts == ts(52)
    roles = {p.role: p.ts for p in d.points}
    assert roles["pole_start"] == ts(8) and roles["pole_end"] == ts(22)
    down = run(mirror(bars), TREND)
    assert [x.kind for x in down.detections] == ["flag"]
    assert down.detections[0].direction == "down"


def test_flag_near_misses() -> None:
    tail = [(47, 127.0), (60, 153.0), (80, 153.0)]
    # a pole of 21 (3.5 ATR) is not sharp enough
    assert trend_kinds(pole_shape(FLAG_H, FLAG_L, top=121.0, tail=tail)) == []
    # the lines drift with the pole instead of against it
    up_h = [(22, 145.0), (32, 148.0), (42, 151.0)]
    up_l = [(27, 130.0), (37, 133.0), (47, 136.0)]
    assert trend_kinds(pole_shape(up_h, up_l, tail=[(47, 139.0), (80, 139.0)])) == []


# Pennant: the same pole, highs 145, 143, 141 (falling) and lows 128, 130.5, 133 (rising): start
# width 145 - (128 - 1.25) = 18.25 (under half of 42), at bar 47 it is 140 - 133 = 7 (0.38).
PEN_H = [(22, 145.0), (32, 143.0), (42, 141.0)]
PEN_L = [(27, 128.0), (37, 130.5), (47, 133.0)]


def test_pennant_is_a_flag_whose_lines_meet() -> None:
    bars = pole_shape(PEN_H, PEN_L, tail=[(47, 136.0), (60, 162.0), (80, 162.0)])
    res = run(bars, TREND)
    assert [d.kind for d in res.detections] == ["pennant"]
    d = res.detections[0]
    assert d.direction == "up" and d.status == "confirmed" and d.confirmed_ts == ts(50)
    assert d.detail["end_width_atr"] == pytest.approx(7.0 / 6.0)


def test_later_bars_do_not_change_a_trend_detection() -> None:
    full = run(ascending(), ["ascending_triangle"]).detections[0]
    cut = shape(ASC_H, ASC_L, [(55, 115.0), (58, 115.0)])  # ends the bar after it is known
    early = run(cut, ["ascending_triangle"]).detections[0]
    assert early.id == full.id and early.points == full.points
    assert early.status == "pending" and early.confirmed_ts is None


def test_history_counts_trend_detections() -> None:
    res = run(ascending(), ["ascending_triangle", "flag"])
    rows = {h.kind: h for h in res.history}
    assert rows["ascending_triangle"].count == 1 and rows["ascending_triangle"].followed == 1
    assert rows["flag"].count == 0


# --- random-walk false-positive rates --------------------------------------------------------


def random_walk(seed: int, n: int = 20_000) -> StatBars:
    rng = np.random.default_rng(seed)
    close = 100.0 * np.exp(np.cumsum(rng.normal(0.0, 0.004, n)))
    open_ = np.concatenate([[100.0], close[:-1]])
    wick = np.abs(rng.normal(0.0, 0.002, (2, n))) * close
    return StatBars(
        ts=np.arange(n, dtype=np.int64) * DAY,
        high=np.maximum(open_, close) + wick[0],
        low=np.minimum(open_, close) - wick[1],
        close=close,
        volume=np.full(n, 1000.0),
        volume_missing=np.zeros(n, dtype=np.bool_),
    )


def test_random_walk_false_positive_rates_are_bounded() -> None:
    """On seeded random walks (20,000 bars, k=5) the channel covers about 12% of the bars (the
    2D.2 rule covered about 87%) and each new shape appears at most about once per 1,000 bars.
    Measured on seeds 0 to 4 (see docs/ANALYSIS.md): the bounds below are looser than those."""
    n = 20_000
    cover = []
    dens: dict[str, list[float]] = {k: [] for k in TREND}
    for seed in range(5):
        found = pt.detect_all(
            random_walk(seed), tf="1D", k=5, kinds=["channel", *TREND], horizon=20
        )
        assert found is not None
        every, _ = found
        cover.append(sum((d.end_ts - d.start_ts) // DAY + 1 for d in every["channel"]) / n)
        for kind in TREND:
            dens[kind].append(len(every[kind]) * 1000.0 / n)
    assert max(cover) <= 0.2, cover
    assert float(np.mean(cover)) <= 0.16, cover
    for kind, v in dens.items():
        assert float(np.mean(v)) <= 1.0, (kind, v)
    assert sum(float(np.mean(v)) for v in dens.values()) <= 3.0
