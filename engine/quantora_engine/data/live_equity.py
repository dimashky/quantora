"""In-memory IEX and overnight SIP previews. The SIP sync writes equity history."""

import asyncio
import json
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import datetime, timedelta
from datetime import time as local_time
from math import isfinite
from typing import Any, Literal

from websockets.asyncio.client import ClientConnection

from quantora_engine.core.errors import ProviderError
from quantora_engine.data.calendar import NY, SessionCalendar
from quantora_engine.data.providers.alpaca import DELAY_MS, AlpacaProvider
from quantora_engine.data.providers.base import TF_MS, LiveCandle, LiveUpdate
from quantora_engine.data.symbols import SymbolRef
from quantora_engine.net.gateway import AlpacaStreamFeed

MINUTE = 60_000
Sessions = Literal["regular", "all"]
_LONG = frozenset({"1D", "1W", "1M"})
_DERIVED = frozenset({"1h", "4h"})

# Price-eligible stock minute trade conditions by tape from Alpaca's aggregation table.
# A trade with multiple conditions must be eligible under all of them.
_PRICE_CONDITIONS = {
    "A": frozenset(" EFKLOTX56"),
    "B": frozenset(" EFKLOTX56"),
    "C": frozenset("@ABDFKLOTXY56"),
}


@dataclass(frozen=True)
class EquityWindow:
    ts: int
    end_ts: int
    day_ts: int
    session_start: int
    session_end: int
    data_start: int


def _feed_time(now: int, feed: AlpacaStreamFeed) -> int:
    return now - DELAY_MS if feed == "delayed_sip" else now


def equity_window(
    now: int, tf: str, sessions: Sessions, feed: AlpacaStreamFeed = "iex"
) -> EquityWindow | None:
    clock_ms = _feed_time(now, feed)
    clock = datetime.fromtimestamp(clock_ms / 1000, NY)
    calendar = SessionCalendar.get()
    effective = "regular" if tf in _DERIVED else ("all" if tf in _LONG else sessions)
    trade_date = clock.date()
    if feed == "delayed_sip":
        bounds = calendar.overnight_bounds(clock_ms) if effective == "all" else None
        if bounds is None:
            return None
        session_start, session_end = bounds
        trade_date = datetime.fromtimestamp(session_end / 1000, NY).date()
    else:
        tag = calendar.session_of(clock_ms)
        if tag in ("closed", "overnight") or (effective == "regular" and tag != "regular"):
            return None
        regular = calendar.regular_bounds(trade_date)
        if regular is None:
            return None
        regular_open, regular_end = regular
        if effective == "regular":
            session_start, session_end = regular_open, regular_end
        else:
            # IEX opens at 08:00 and trades until an hour after its core session.
            session_start = int(datetime.combine(trade_date, local_time(8), NY).timestamp() * 1000)
            session_end = regular_end + TF_MS["1h"]
            if not session_start <= clock_ms < session_end:
                return None
    day = datetime.combine(trade_date, local_time.min, NY)
    day_ts = int(day.timestamp() * 1000)
    if tf in _LONG:
        start = day
        end = day + timedelta(days=1)
        if tf == "1W":
            start = day - timedelta(days=day.weekday())
            end = start + timedelta(days=7)
        elif tf == "1M":
            start = day.replace(day=1)
            end = (start + timedelta(days=32)).replace(day=1)
        return EquityWindow(
            int(start.timestamp() * 1000), int(end.timestamp() * 1000),
            day_ts, session_start, session_end, session_start,
        )  # fmt: skip
    start_ts = session_start + (clock_ms - session_start) // TF_MS[tf] * TF_MS[tf]
    return EquityWindow(
        start_ts,
        min(start_ts + TF_MS[tf], session_end),
        day_ts,
        session_start,
        session_end,
        start_ts,
    )


def _ns(stamp: str) -> int:
    # Alpaca timestamps are UTC RFC 3339. Preserve sub-millisecond ordering of trades.
    seconds, dot, fraction = stamp.removesuffix("Z").partition(".")
    ts = datetime.fromisoformat(seconds + "+00:00")
    return int(ts.timestamp()) * 1_000_000_000 + (int(fraction.ljust(9, "0")) if dot else 0)


@dataclass(frozen=True)
class Trade:
    ns: int
    price: float
    tape: str
    conditions: tuple[str, ...]

    @property
    def ts(self) -> int:
        return self.ns // 1_000_000

    @property
    def eligible(self) -> bool:
        allowed = _PRICE_CONDITIONS.get(self.tape, frozenset())
        return (
            isfinite(self.price) and self.price > 0 and bool(self.conditions)
            and all(code in allowed for code in self.conditions)
        )  # fmt: skip


class EquityCandle:
    """Merge the feed's minute bars with trades in uncovered minutes."""

    def __init__(self) -> None:
        self.minutes: dict[int, LiveCandle] = {}
        self.days: list[LiveCandle] = []
        self.trades: dict[tuple[str, int], Trade] = {}

    def seed(
        self,
        minutes: list[dict[str, Any]],
        days: list[dict[str, Any]],
        trades: list[dict[str, Any]],
        minute: int,
    ) -> None:
        for row in minutes:
            if _ns(row["t"]) // 1_000_000 < minute:
                self.apply({**row, "T": "b"})
        self.days = [self._bar(row) for row in days]
        for row in trades:
            self.apply({**row, "T": "t"})

    @staticmethod
    def _bar(row: dict[str, Any]) -> LiveCandle:
        ts = _ns(row["t"]) // 1_000_000
        return LiveCandle(ts, ts + MINUTE, row["o"], row["h"], row["l"], row["c"])

    def apply(self, message: dict[str, Any]) -> None:
        kind = message.get("T")
        if kind in ("b", "u"):
            bar = self._bar(message)
            self.minutes[bar.ts] = bar
        elif kind == "t":
            self.trades[(message["x"], message["i"])] = Trade(
                _ns(message["t"]), float(message["p"]), message["z"], tuple(message["c"])
            )
        elif kind == "x":
            self.trades.pop((message["x"], message["i"]), None)
        elif kind == "c":
            original = self.trades.pop((message["x"], message["oi"]), None)
            if original is not None:
                self.trades[(message["x"], message["ci"])] = Trade(
                    original.ns, float(message["cp"]), message["z"], tuple(message["cc"])
                )

    def snapshot(self, window: EquityWindow, now: int) -> LiveUpdate:
        start = window.data_start
        end = min(window.end_ts, window.session_end)
        quotes = sorted(
            (trade.ns, key, trade)
            for key, trade in self.trades.items()
            if window.session_start <= trade.ts < window.session_end
            and trade.ts <= now
            and trade.eligible
        )
        # Retain a few recent quotes so the price survives an empty candle or cancellation.
        quote_keys = {key for _, key, _ in quotes[-8:]}
        price_floor = max(window.session_start, now // MINUTE * MINUTE - MINUTE)
        last_minute = max(
            (
                bar
                for bar in self.minutes.values()
                if window.session_start <= bar.ts and bar.end_ts <= min(window.session_end, now)
            ),
            key=lambda bar: bar.ts,
            default=None,
        )
        self.minutes = {
            ts: bar for ts, bar in self.minutes.items() if ts >= start or bar is last_minute
        }
        self.trades = {
            key: trade
            for key, trade in self.trades.items()
            if key in quote_keys
            or (
                trade.ts >= min(start, price_floor)
                and (trade.ts >= price_floor or trade.ts // MINUTE * MINUTE not in self.minutes)
            )
        }
        by_minute: dict[int, list[float]] = {}
        for _, _, trade in quotes:
            if not start <= trade.ts < end:
                continue
            minute = trade.ts // MINUTE * MINUTE
            if minute not in self.minutes:
                by_minute.setdefault(minute, []).append(trade.price)
        bars = [bar for bar in self.days if window.ts <= bar.ts < window.day_ts]
        bars.extend(bar for ts, bar in self.minutes.items() if start <= ts < end and ts <= now)
        bars.extend(
            LiveCandle(ts, ts + MINUTE, p[0], max(p), min(p), p[-1]) for ts, p in by_minute.items()
        )
        last = quotes[-1][2] if quotes else None
        candle = None
        if bars:
            bars.sort(key=lambda bar: bar.ts)
            candle = LiveCandle(
                window.ts, window.end_ts, bars[0].open, max(b.high for b in bars),
                min(b.low for b in bars), bars[-1].close,
            )  # fmt: skip
        if last is not None and (
            last_minute is None
            or last.ts >= last_minute.end_ts
            or (last.ts >= last_minute.ts and last.price == last_minute.close)
        ):
            return LiveUpdate(candle, last.price, last.ts)
        return LiveUpdate(candle, last_minute.close if last_minute else None)


def _frames(payload: str | bytes) -> list[dict[str, Any]]:
    data = json.loads(payload)
    if not isinstance(data, list) or any(not isinstance(row, dict) for row in data):
        raise ValueError("unexpected Alpaca stock frame")
    for row in data:
        if row.get("T") == "error":
            code = row.get("code")
            reason = (
                "provider.stock_feed_rejected"
                if code in (400, 401, 402, 405, 409, 410)
                else ("provider.iex_busy" if code == 406 else "provider.unavailable")
            )
            raise ProviderError(reason, "Alpaca could not continue stock preview updates.")
    return data


async def _subscribe(socket: ClientConnection, symbol: str) -> None:
    async with asyncio.timeout(5):
        while not any(
            row.get("T") == "success" and row.get("msg") == "authenticated"
            for row in _frames(await socket.recv())
        ):
            pass
        await socket.send(
            json.dumps(
                {
                    "action": "subscribe",
                    "trades": [symbol],
                    "bars": [symbol],
                    "updatedBars": [symbol],
                }
            )
        )
        while not any(
            row.get("T") == "subscription" and symbol in row.get("trades", [])
            for row in _frames(await socket.recv())
        ):
            pass


def _now() -> int:
    return time.time_ns() // 1_000_000


async def stream_equity(
    provider: AlpacaProvider,
    ref: SymbolRef,
    tf: str,
    sessions: Sessions,
    feed: AlpacaStreamFeed,
    window: EquityWindow,
    emit: Callable[[LiveUpdate], Awaitable[None]],
) -> None:
    """Publish the current bucket on its feed's clock until that session ends."""
    state = EquityCandle()
    async with provider.preview_stream(feed) as socket:
        await _subscribe(socket, ref.provider_symbol)
        now = _feed_time(_now(), feed)
        minute = now // MINUTE * MINUTE
        # Subscribe first. The stream buffers trades while REST fills the start of the bucket.
        minutes = await provider.preview_bars(ref, feed, "1Min", window.data_start, minute)
        days = []
        if tf in _LONG:
            days = await provider.preview_bars(
                ref, feed, "1Day", window.ts, min(window.day_ts, window.session_start) - 1
            )
        trades = await provider.preview_trades(ref, feed, minute, now)
        latest = await provider.preview_latest_trade(ref, feed)
        if latest is not None:
            trades.append(latest)
        state.seed(minutes, days, trades, minute)
        last_emit = 0.0
        next_tick = 0.0
        last: LiveUpdate | None = None
        while True:
            clock = _now()
            now = _feed_time(clock, feed)
            if now >= window.session_end:
                return
            if now >= window.end_ts:
                next_window = await asyncio.to_thread(equity_window, clock, tf, sessions, feed)
                if next_window is None:
                    return
                window = next_window
            tick = time.monotonic()
            if tick >= next_tick:
                next_tick = tick + 0.25
                update = state.snapshot(window, now)
                if update != last or tick - last_emit >= 5:
                    await emit(update)
                    last, last_emit = update, tick
            try:
                payload = await asyncio.wait_for(socket.recv(), timeout=0.25)
            except TimeoutError:
                continue
            for row in _frames(payload):
                if row.get("S") == ref.provider_symbol:
                    state.apply(row)
            if len(state.trades) > 50_000:
                raise ProviderError("provider.unavailable", "The stock preview needs to resync.")
