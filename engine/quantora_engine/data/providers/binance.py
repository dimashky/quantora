"""Binance spot adapter: klines and the symbol list, over the public keyless endpoints."""

import time
from collections.abc import AsyncIterator, Callable
from datetime import date
from decimal import Decimal, InvalidOperation
from typing import Any

import pyarrow as pa

from quantora_engine.core.errors import ProviderError
from quantora_engine.data.bars import BAR_SCHEMA
from quantora_engine.data.providers.base import (
    PROVIDER_TF,
    TF_MS,
    BarPage,
    Capabilities,
    CorporateAction,
    LiveCandle,
    LiveUpdate,
    bar_end_ms,
    final_cutoff,
)
from quantora_engine.data.symbols import SymbolRef
from quantora_engine.net.gateway import EgressGateway
from quantora_engine.net.ratelimit import WeightTracker

PRIMARY_HOST = "data-api.binance.vision"
FALLBACK_HOST = "api.binance.com"
MAX_PAGE = 1000
KLINES_WEIGHT = 2
EXCHANGE_INFO_WEIGHT = 20
WEIGHT_LIMIT_PER_MIN = 6000
QUOTES = frozenset({"USDT", "USDC", "BTC"})
_FALLBACK_STATUSES = frozenset({451, 403})
_FALLBACK_CODES = frozenset({"provider.network_error", "provider.unavailable"})


def _now_ms() -> int:
    return int(time.time() * 1000)


def _precision(tick_size: str) -> int | None:
    try:
        exponent = Decimal(tick_size).normalize().as_tuple().exponent
    except (InvalidOperation, ValueError, TypeError):
        return None
    return max(0, -exponent) if isinstance(exponent, int) else None


class BinanceProvider:
    id = "binance"

    def __init__(
        self,
        gateway: EgressGateway,
        *,
        now_ms: Callable[[], int] = _now_ms,
        weights: WeightTracker | None = None,
    ) -> None:
        self._gw = gateway
        self._now_ms = now_ms
        self.weights = weights or WeightTracker(WEIGHT_LIMIT_PER_MIN, sleep=gateway.sleep)
        # Moves to the fallback when the primary fails, and back if the fallback refuses
        # this user (451/403: e.g. api.binance.com from the US), so a transient primary
        # outage can't leave every later request on a host that will never answer.
        self._host = PRIMARY_HOST

    def capabilities(self) -> Capabilities:
        return Capabilities(
            timeframes=tuple(PROVIDER_TF),
            asset_classes=("crypto",),
            earliest=date(2017, 7, 14),
            volume_scope="single_venue",
            has_turnover=True,
            delay_ms=0,
        )

    def rate_state(self) -> tuple[int, int]:
        """(weight used this minute, the per-minute limit)."""
        return self.weights.used, self.weights.limit

    async def ping(self) -> None:
        """Connection test: the keyless ping endpoint (weight 1), through the gateway."""
        await self._get("ping", {}, 1)

    # -- requests ----------------------------------------------------------

    async def _get(self, path: str, params: dict[str, Any], weight: int) -> Any:
        while True:
            host = self._host
            await self.weights.acquire(weight)
            try:
                resp = await self._gw.request(
                    "GET", f"https://{host}/api/v3/{path}", provider=self.id, params=params
                )
            except ProviderError as exc:
                if host == PRIMARY_HOST and exc.code in _FALLBACK_CODES:
                    self._host = FALLBACK_HOST
                    continue
                raise
            self.weights.observe(resp.headers)
            if resp.status_code in _FALLBACK_STATUSES:
                if host == PRIMARY_HOST:
                    self._host = FALLBACK_HOST
                    continue
                self._host = PRIMARY_HOST  # the next request tries the primary again
            if resp.status_code != 200:
                raise ProviderError(
                    "provider.rejected",
                    f"Binance rejected the request (HTTP {resp.status_code}).",
                    "Try again later; if it keeps happening, the symbol may no longer exist.",
                )
            try:
                return resp.json()
            except ValueError as exc:
                raise _bad_response() from exc

    # -- symbols -----------------------------------------------------------

    async def list_symbols(self) -> list[SymbolRef]:
        data = await self._get("exchangeInfo", {}, EXCHANGE_INFO_WEIGHT)
        refs: list[SymbolRef] = []
        try:
            for s in data["symbols"]:
                if s["status"] != "TRADING" or s["quoteAsset"] not in QUOTES:
                    continue
                tick = next(
                    (f["tickSize"] for f in s["filters"] if f["filterType"] == "PRICE_FILTER"),
                    None,
                )
                refs.append(
                    SymbolRef(
                        provider=self.id,
                        provider_symbol=s["symbol"],
                        symbol=s["symbol"],
                        name=f"{s['baseAsset']}/{s['quoteAsset']}",
                        asset_class="crypto",
                        exchange="BINANCE",
                        currency=s["quoteAsset"],
                        base_asset=s["baseAsset"],
                        quote_asset=s["quoteAsset"],
                        tz="UTC",
                        price_precision=_precision(tick) if tick is not None else None,
                    )
                )
        except (KeyError, TypeError) as exc:
            raise _bad_response() from exc
        return refs

    # -- bars --------------------------------------------------------------

    async def live_candle(self, ref: SymbolRef, tf: str) -> LiveUpdate:
        """The two newest UTC klines, outside the stored-bar ingestion path."""
        raw = await self._get(
            "klines",
            {"symbol": ref.provider_symbol, "interval": PROVIDER_TF[tf], "limit": 2},
            KLINES_WEIGHT,
        )
        now = self._now_ms()
        try:
            candles = sorted(
                (
                    LiveCandle(
                        ts=int(row[0]), end_ts=int(row[6]) + 1,
                        open=float(row[1]), high=float(row[2]),
                        low=float(row[3]), close=float(row[4]),
                    )
                    for row in raw
                ),
                key=lambda candle: candle.ts,
            )  # fmt: skip
        except (IndexError, KeyError, TypeError, ValueError) as exc:
            raise _bad_response() from exc
        closed = next((c.ts for c in reversed(candles) if c.end_ts <= now), None)
        candle = next((c for c in reversed(candles) if c.ts <= now < c.end_ts), None)
        latest = next((c for c in reversed(candles) if c.ts <= now), None)
        return LiveUpdate(candle, latest.close if latest else None, closed_ts=closed)

    async def fetch_bars(
        self,
        ref: SymbolRef,
        tf: str,
        start_ms: int,
        end_ms: int,
        *,
        page_limit: int | None = None,
    ) -> AsyncIterator[BarPage]:
        if tf not in PROVIDER_TF:
            raise ProviderError(
                "provider.unsupported_timeframe",
                f"{tf} bars aren't available from this provider.",
                "Choose another timeframe.",
            )
        interval = PROVIDER_TF[tf]
        limit = max(1, min(MAX_PAGE, page_limit or MAX_PAGE))
        now = self._now_ms()
        # Last open time wanted: before end_ms (exclusive) and only finished bars.
        last_open = min(end_ms - 1, final_cutoff(now, TF_MS[tf], self.capabilities().delay_ms))
        start = start_ms
        previous_last: int | None = None
        while start <= last_open:
            raw = await self._get(
                "klines",
                {
                    "symbol": ref.provider_symbol,
                    "interval": interval,
                    "startTime": start,
                    "endTime": last_open,
                    "limit": limit,
                },
                KLINES_WEIGHT,
            )
            if not raw:
                return
            try:
                newest = int(raw[-1][0])
                if previous_last is not None and newest <= previous_last:
                    return  # the server repeated itself
                previous_last = newest
                finished = [
                    r
                    for r in raw
                    if bar_end_ms(int(r[0]), tf) <= now - self.capabilities().delay_ms
                ]
                table = _to_table(finished)
            except (IndexError, KeyError, TypeError, ValueError) as exc:
                raise _bad_response() from exc
            start = bar_end_ms(newest, tf)
            done = len(finished) < len(raw) or start > last_open
            if table.num_rows:
                yield BarPage(table, None if done else start)
            if done:
                return

    async def fetch_corporate_actions(
        self, ref: SymbolRef, start: date, end: date
    ) -> list[CorporateAction]:
        return []


def _bad_response() -> ProviderError:
    return ProviderError(
        "provider.bad_response",
        "Binance sent data Quantora couldn't read.",
        "Try again later.",
    )


def _to_table(rows: list[list[Any]]) -> pa.Table:
    ts = pa.array([int(r[0]) for r in rows], pa.int64()).cast(pa.timestamp("ms", tz="UTC"))
    columns = [
        ts,
        pa.array([float(r[1]) for r in rows], pa.float64()),
        pa.array([float(r[2]) for r in rows], pa.float64()),
        pa.array([float(r[3]) for r in rows], pa.float64()),
        pa.array([float(r[4]) for r in rows], pa.float64()),
        pa.array([float(r[5]) for r in rows], pa.float64()),
        pa.array([float(r[7]) for r in rows], pa.float64()),
        pa.array([int(r[8]) for r in rows], pa.int64()),
        pa.nulls(len(rows), pa.float64()),
        pa.array(["na"] * len(rows), pa.string()),
    ]
    return pa.Table.from_arrays(columns, schema=BAR_SCHEMA)
