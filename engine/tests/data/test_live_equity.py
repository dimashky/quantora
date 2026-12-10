from datetime import datetime

from quantora_engine.data.live_equity import EquityCandle, equity_window


def ms(stamp: str) -> int:
    return int(datetime.fromisoformat(stamp).timestamp() * 1000)


def test_early_close_caps_the_regular_four_hour_bucket() -> None:
    now = ms("2026-11-27T12:59:00-05:00")
    window = equity_window(now, "4h", "all")
    assert window is not None
    assert window.ts == ms("2026-11-27T09:30:00-05:00")
    assert window.end_ts == ms("2026-11-27T13:00:00-05:00")
    assert equity_window(window.end_ts, "4h", "all") is None
    assert equity_window(ms("2026-12-25T10:00:00-05:00"), "1m", "all") is None
    assert equity_window(ms("2026-12-24T13:59:00-05:00"), "1m", "all") is not None
    assert equity_window(ms("2026-12-24T14:00:00-05:00"), "1m", "all") is None


def test_overnight_sip_follows_delayed_trade_time_and_trade_date() -> None:
    evening = ms("2026-12-06T21:00:00-05:00")
    assert equity_window(evening, "1m", "all") is None
    assert equity_window(evening + 14 * 60_000, "1m", "all", "delayed_sip") is None
    current = evening + 21 * 60_000
    window = equity_window(current, "5m", "all", "delayed_sip")
    assert window is not None
    assert (window.ts, window.end_ts) == (evening + 5 * 60_000, evening + 10 * 60_000)
    assert equity_window(current, "5m", "regular", "delayed_sip") is None
    daily = equity_window(current, "1D", "all", "delayed_sip")
    assert daily is not None
    assert daily.ts == ms("2026-12-07T00:00:00-05:00")
    assert daily.data_start == evening
    cutoff = ms("2026-12-07T04:15:00-05:00")
    assert equity_window(cutoff - 1, "1m", "all", "delayed_sip") is not None
    assert equity_window(cutoff, "1m", "all", "delayed_sip") is None


def test_iex_open_candle_uses_trade_order_and_retracts_cancelled_high() -> None:
    now = ms("2026-12-10T09:30:12-05:00")
    window = equity_window(now, "5m", "regular")
    assert window is not None
    state = EquityCandle()

    def trade(trade_id: int, second: str, price: int, condition: str = "@") -> None:
        state.apply(
            {
                "T": "t", "i": trade_id, "t": f"2026-12-10T14:30:{second}Z",
                "x": "V", "z": "C", "p": price, "c": [condition],
            }
        )  # fmt: skip

    trade(2, "10.002", 105)
    trade(1, "10.001", 100)
    trade(3, "11", 900, "I")
    preview = state.snapshot(window, now)
    assert preview.candle is not None
    assert (preview.candle.open, preview.candle.high, preview.price) == (100, 105, 105)
    state.apply({"T": "x", "i": 2, "x": "V"})
    preview = state.snapshot(window, now)
    assert preview.candle is not None
    assert (preview.candle.high, preview.price) == (100, 100)


def test_last_iex_price_stays_visible_in_a_new_minute_without_trades() -> None:
    now = ms("2026-12-10T09:36:00-05:00")
    window = equity_window(now, "1m", "regular")
    assert window is not None
    state = EquityCandle()
    state.apply(
        {
            "T": "t",
            "x": "V",
            "z": "C",
            "i": 1,
            "p": 123,
            "c": ["@"],
            "t": "2026-12-10T14:30:15Z",
        }
    )
    preview = state.snapshot(window, now)
    assert preview.candle is None
    assert preview.price == 123
    assert preview.price_ts == ms("2026-12-10T09:30:15-05:00")


def test_revised_iex_minute_close_wins_over_an_earlier_trade_in_that_minute() -> None:
    now = ms("2026-12-10T09:31:32-05:00")
    window = equity_window(now, "5m", "regular")
    assert window is not None
    state = EquityCandle()
    state.apply(
        {
            "T": "t",
            "x": "V",
            "z": "C",
            "i": 1,
            "p": 100,
            "c": ["@"],
            "t": "2026-12-10T14:30:10Z",
        }
    )
    state.apply(
        {
            "T": "u",
            "t": "2026-12-10T14:30:00Z",
            "o": 100,
            "h": 105,
            "l": 99,
            "c": 105,
        }
    )
    preview = state.snapshot(window, now)
    assert preview.candle is not None
    assert preview.candle.close == 105
    assert preview.price == 105
