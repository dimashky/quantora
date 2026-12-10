from datetime import datetime

from quantora_engine.data.live_iex import IexCandle, equity_window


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


def test_iex_open_candle_uses_trade_order_and_retracts_cancelled_high() -> None:
    now = ms("2026-12-10T09:30:12-05:00")
    window = equity_window(now, "5m", "regular")
    assert window is not None
    state = IexCandle()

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
    state = IexCandle()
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
    state = IexCandle()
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
