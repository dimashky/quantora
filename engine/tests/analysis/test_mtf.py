import numpy as np
import pytest

from quantora_engine.analysis import mtf
from quantora_engine.analysis.mtf import MtfSeries, TimeframeSummary, agreement, summarize
from quantora_engine.analysis.stats import StatBars

DAY = 86_400_000


def bars_of(
    close: list[float] | np.ndarray,
    *,
    wick: float = 0.5,
    missing: bool = False,
    volume: float = 1000.0,
) -> StatBars:
    c = np.asarray(close, dtype=float)
    m = len(c)
    return StatBars(
        ts=np.arange(m, dtype=np.int64) * DAY,
        high=c + wick,
        low=c - wick,
        close=c,
        volume=np.full(m, volume),
        volume_missing=np.full(m, missing, dtype=np.bool_),
    )


def series(close: list[float] | np.ndarray, tf: str = "1D", **kw: object) -> MtfSeries:
    return MtfSeries(tf=tf, source="alpaca", bars=bars_of(close, **kw), flagged_bars=0,  # type: ignore[arg-type]
                     provisional=False)  # fmt: skip


def row(tf: str, trend: str | None) -> TimeframeSummary:
    return TimeframeSummary(
        tf=tf, source="alpaca", last_ts=0, bars_used=100, trend=trend,
        close_vs_sma50_pct=None, sma50_slope_pct_10=None, adx=None, rsi=None, rsi_zone=None,
        atr_pct=None, atr_percentile=None, range_position=None, rel_volume=None,
        flagged_bars=0, provisional=False,
    )  # fmt: skip


def test_mtf_trend_rules_hand_cases() -> None:
    f = mtf.classify_trend
    assert f(101.0, 100.0, 0.2) == "up"
    assert f(99.0, 100.0, -0.2) == "down"
    # slope exactly at the boundary is flat
    assert f(101.0, 100.0, 0.1) == "flat"
    assert f(99.0, 100.0, -0.1) == "flat"
    assert f(101.0, 100.0, 0.1001) == "up"
    assert f(99.0, 100.0, -0.1001) == "down"
    # rising average but close below it (or the reverse) is flat
    assert f(99.0, 100.0, 0.5) == "flat"
    assert f(101.0, 100.0, -0.5) == "flat"
    assert f(100.0, 100.0, 0.5) == "flat"  # close equal to the average


def test_mtf_trend_from_series_matches_plain_loop() -> None:
    rng = np.random.default_rng(2)
    for drift in (0.5, -0.5, 0.0):
        close = 200 + drift * np.arange(120) + rng.normal(0, 0.05, 120)
        got = summarize(series(close))
        last50 = float(sum(close[-50:]) / 50)
        prev50 = float(sum(close[-60:-10]) / 50)
        assert got.close_vs_sma50_pct == pytest.approx((close[-1] / last50 - 1) * 100)
        assert got.sma50_slope_pct_10 == pytest.approx((last50 / prev50 - 1) * 100)
        assert got.trend == {0.5: "up", -0.5: "down", 0.0: "flat"}[drift]
    flat = summarize(series([100.0] * 120))
    assert flat.trend == "flat" and flat.sma50_slope_pct_10 == 0.0


def test_mtf_short_timeframe_has_null_trend_and_is_listed() -> None:
    got = summarize(series(list(np.linspace(100, 110, 30))))
    assert got.bars_used == 30 and got.trend is None
    assert got.sma50_slope_pct_10 is None and got.close_vs_sma50_pct is None
    assert got.range_position is None  # fewer than 100 bars
    assert got.rsi is not None  # indicators that are defined still are
    # 59 bars: SMA(50) exists but 60 are needed for the 10-bar change
    mid = summarize(series(list(np.linspace(100, 110, 59))))
    assert mid.trend is None and mid.close_vs_sma50_pct is not None
    assert summarize(series(list(np.linspace(100, 110, 60)))).trend == "up"


def test_mtf_indicator_numbers_match_plain_loops() -> None:
    rng = np.random.default_rng(9)
    close = 100 + np.cumsum(rng.normal(0, 1.0, 150))
    b = bars_of(close, wick=0.7)
    got = summarize(MtfSeries("1D", "alpaca", b, 3, True))
    assert got.flagged_bars == 3 and got.provisional and got.last_ts == int(b.ts[-1])
    # Wilder ATR(14) by hand-rolled loop
    tr = [float(b.high[0] - b.low[0])]
    for i in range(1, 150):
        tr.append(
            max(
                b.high[i] - b.low[i],
                abs(b.high[i] - close[i - 1]),
                abs(b.low[i] - close[i - 1]),
            )
        )
    atr = [sum(tr[:14]) / 14]
    for i in range(14, 150):
        atr.append((atr[-1] * 13 + tr[i]) / 14)
    assert got.atr_pct == pytest.approx(atr[-1] / close[-1] * 100, rel=1e-9)
    assert got.atr_percentile == pytest.approx(100 * sum(a <= atr[-1] for a in atr) / len(atr))
    hh, ll = max(b.high[-100:]), min(b.low[-100:])
    assert got.range_position == pytest.approx((close[-1] - ll) / (hh - ll))
    assert got.rel_volume == pytest.approx(1.0)  # constant volume


def test_mtf_rsi_zones() -> None:
    assert summarize(series(list(np.arange(100.0, 200.0)))).rsi_zone == "overbought"
    assert summarize(series(list(np.arange(200.0, 100.0, -1.0)))).rsi_zone == "oversold"
    wave = 100 + np.sin(np.arange(150) / 3.0)
    assert summarize(series(wave)).rsi_zone == "neutral"


def test_mtf_zero_range_and_flat_have_null_range_position() -> None:
    got = summarize(series([100.0] * 120, wick=0.0))
    assert got.range_position is None
    assert got.atr_pct == 0.0 and got.atr_percentile == 100.0


def test_mtf_missing_volume_rel_volume_null() -> None:
    got = summarize(series(list(np.linspace(100, 120, 120)), missing=True))
    assert got.rel_volume is None


def test_mtf_agreement_sentences_from_numbers() -> None:
    assert agreement([row("1D", "up"), row("1h", "up"), row("5m", "up")]) == [
        "1D, 1h and 5m trends agree: up"
    ]
    assert agreement([row("1D", "up"), row("1h", "up")]) == ["1D and 1h trends agree: up"]
    assert agreement([row("1D", "up"), row("1h", "down")]) == ["1D trend is up; 1h trend is down"]
    assert agreement([row("1D", "up"), row("1h", "up"), row("5m", "down")]) == [
        "1D and 1h trends are up; 5m trend is down"
    ]
    assert agreement([row("1D", "flat"), row("1h", "flat")]) == ["1D, 1h: trend is flat on all"]
    assert agreement([row("1D", "up"), row("1h", "flat")]) == ["1D trend is up; 1h trend is flat"]
    assert agreement([row("1D", None), row("5m", None)]) == [
        "No timeframe has enough data to state a trend"
    ]
    assert agreement([]) == ["No timeframe has enough data to state a trend"]
    assert agreement([row("1D", "down"), row("5m", None)]) == [
        "Only 1D has enough data to state a trend: down",
        "5m has too few bars to state a trend",
    ]
    assert agreement([row("1D", "up"), row("1h", None), row("5m", None)]) == [
        "Only 1D has enough data to state a trend: up",
        "1h and 5m have too few bars to state a trend",
    ]


def test_mtf_single_timeframe_instrument() -> None:
    rows = [summarize(series(list(np.linspace(100, 160, 120))))]
    assert rows[0].trend == "up"
    assert agreement(rows) == ["Only 1D has enough data to state a trend: up"]


def test_mtf_sentences_never_forecast_or_score() -> None:
    sentences = []
    for combo in ([("up", "down")], [("flat", None)], [("up", "up")]):
        for a, b in combo:
            sentences += agreement([row("1D", a), row("1h", b)])
    for s in sentences:
        assert not any(w in s.lower() for w in ("will", "score", "bias", "bullish", "bearish"))
