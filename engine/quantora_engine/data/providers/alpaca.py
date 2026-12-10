"""Alpaca adapter: US-equity SIP bars, the asset list and splits (needs the user's own key).

Daily and longer bars are keyed to the session date at 00:00 America/New_York, tagged
`regular`. Bars of 30 minutes or less take their session from the exchange calendar; a bar
outside every window is tagged 'na' and passed through, since the adapter never drops or fixes
bad data (the quality checks flag it). It only leaves out bars that are not finished yet.
"""

import asyncio
import re
import time
from collections.abc import AsyncIterator, Callable
from contextlib import AbstractAsyncContextManager
from datetime import UTC, date, datetime, timedelta
from typing import Any
from urllib.parse import quote
from zoneinfo import ZoneInfo

import numpy as np
import pyarrow as pa
from websockets.asyncio.client import ClientConnection

from quantora_engine.core.errors import ProviderError
from quantora_engine.core.secrets import SecretStore
from quantora_engine.data.bars import BAR_SCHEMA
from quantora_engine.data.calendar import SessionCalendar
from quantora_engine.data.providers.base import (
    TF_MS,
    BarPage,
    Capabilities,
    CorporateAction,
)
from quantora_engine.data.symbols import SymbolRef
from quantora_engine.net.gateway import AlpacaStreamFeed, EgressGateway
from quantora_engine.net.ratelimit import TokenBucket

DATA_HOST = "data.alpaca.markets"
TRADING_HOSTS = {"paper": "paper-api.alpaca.markets", "live": "api.alpaca.markets"}
MAX_PAGE = 10_000
ACTIONS_PAGE = 1_000
REQUESTS_PER_MIN = 180
DELAY_MS = 15 * 60 * 1000
NY = ZoneInfo("America/New_York")

# Quantora timeframe -> Alpaca timeframe. 1h and 4h are derived locally from 30m.
ALPACA_TF: dict[str, str] = {
    "1m": "1Min",
    "5m": "5Min",
    "15m": "15Min",
    "30m": "30Min",
    "1D": "1Day",
    "1W": "1Week",
    "1M": "1Month",
}
_INTRADAY = frozenset({"1m", "5m", "15m", "30m"})
_FRACTION = re.compile(r"\.\d+")


def _now_ms() -> int:
    return int(time.time() * 1000)


def _parse_ms(text: str) -> int:
    """RFC 3339 -> epoch ms (drops any fractional seconds, however many digits)."""
    stamp = datetime.fromisoformat(_FRACTION.sub("", text))
    if stamp.tzinfo is None:
        raise ValueError("timestamp without a zone")
    return int(stamp.timestamp()) * 1000


def _ny_midnight_ms(day: date) -> int:
    return int(datetime(day.year, day.month, day.day, tzinfo=NY).timestamp()) * 1000


def _ny_date(ts_ms: int) -> date:
    return datetime.fromtimestamp(ts_ms / 1000, NY).date()


def _rfc3339(ts_ms: int) -> str:
    return datetime.fromtimestamp(ts_ms // 1000, UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _bar_end_ms(open_ms: int, tf: str) -> int:
    """When the bar opening at `open_ms` ends (calendar-aware, New York dates)."""
    if tf in _INTRADAY:
        return open_ms + TF_MS[tf]
    day = _ny_date(open_ms)
    if tf == "1D":
        return _ny_midnight_ms(day + timedelta(days=1))
    if tf == "1W":
        return _ny_midnight_ms(day - timedelta(days=day.weekday()) + timedelta(days=7))
    year, month = (day.year + 1, 1) if day.month == 12 else (day.year, day.month + 1)
    return _ny_midnight_ms(date(year, month, 1))


def _bad_response() -> ProviderError:
    return ProviderError(
        "provider.bad_response", "Alpaca sent data Quantora couldn't read.", "Try again later."
    )


def _tag_sessions(opens: list[int]) -> list[str]:
    return SessionCalendar.get().bar_sessions(np.array(opens, dtype=np.int64))


class AlpacaProvider:
    id = "alpaca"

    def __init__(
        self,
        gateway: EgressGateway,
        secrets: SecretStore,
        *,
        now_ms: Callable[[], int] = _now_ms,
    ) -> None:
        self._gw = gateway
        self._secrets = secrets
        self._now_ms = now_ms
        # Waits go through the gateway so switching to offline aborts them.
        self.bucket = TokenBucket(REQUESTS_PER_MIN, sleep=gateway.sleep)

    def capabilities(self) -> Capabilities:
        return Capabilities(
            timeframes=tuple(ALPACA_TF),
            asset_classes=("equity", "etf"),
            earliest=date(2016, 1, 1),
            volume_scope="consolidated",  # unverified until the live recording (Task 22)
            has_turnover=False,
            delay_ms=DELAY_MS,
        )

    def rate_state(self) -> tuple[int, int]:
        """(requests used from the bucket, the per-minute limit)."""
        return self.bucket.used, self.bucket.limit

    async def ping(self) -> None:
        """Connection test: the market clock on the trading host for the key's type."""
        key_type = self._secrets.get("alpaca.key_type") or "paper"
        host = TRADING_HOSTS.get(key_type, TRADING_HOSTS["paper"])
        await self._get(f"https://{host}/v2/clock", {})

    # -- requests ----------------------------------------------------------

    def _auth(self) -> dict[str, str]:
        key_id = self._secrets.get("alpaca.key_id")
        secret = self._secrets.get("alpaca.secret_key")
        if not key_id or not secret:
            raise ProviderError(
                "provider.missing_credentials",
                "Quantora needs your Alpaca key to fetch US stock data.",
                "Add your Alpaca key in Data → Providers.",
            )
        return {"APCA-API-KEY-ID": key_id, "APCA-API-SECRET-KEY": secret}

    async def _get(
        self,
        url: str,
        params: dict[str, Any],
        *,
        unavailable: frozenset[int] = frozenset(),
        missing_ok: bool = False,
    ) -> Any:
        """GET and decode JSON. Error messages never carry headers or response bodies."""
        self._auth()  # fail before waiting for a token
        await self.bucket.acquire()
        resp = await self._gw.request(
            "GET", url, provider=self.id, params=params, headers=self._auth()
        )
        status = resp.status_code
        if status == 404 and missing_ok:
            return None
        if status in unavailable:
            raise ProviderError(
                "provider.splits_unavailable",
                "Alpaca doesn't offer split data on this account.",
                "Prices may need adjusting by hand for splits.",
            )
        if status == 401:
            raise ProviderError(
                "provider.invalid_credentials",
                "Alpaca didn't accept your key.",
                "Check the key in Data → Providers.",
            )
        if status != 200:
            raise ProviderError(
                "provider.rejected",
                f"Alpaca rejected the request (HTTP {status}).",
                "Check that your Alpaca plan includes this data, or try again later.",
            )
        try:
            return resp.json()
        except ValueError as exc:
            raise _bad_response() from exc

    # -- symbols -----------------------------------------------------------

    async def list_symbols(self) -> list[SymbolRef]:
        key_type = self._secrets.get("alpaca.key_type") or "paper"
        host = TRADING_HOSTS.get(key_type, TRADING_HOSTS["paper"])
        data = await self._get(
            f"https://{host}/v2/assets", {"status": "active", "asset_class": "us_equity"}
        )
        try:
            return [
                SymbolRef(
                    provider=self.id,
                    provider_symbol=a["symbol"],
                    symbol=a["symbol"],
                    name=a.get("name"),
                    asset_class="equity",
                    exchange=a.get("exchange"),
                    currency="USD",
                    tz="America/New_York",
                    status="active" if a.get("status", "active") == "active" else "delisted",
                )
                for a in data
            ]
        except (KeyError, TypeError, AttributeError) as exc:
            raise _bad_response() from exc

    # -- bars --------------------------------------------------------------

    def preview_stream(
        self, feed: AlpacaStreamFeed
    ) -> AbstractAsyncContextManager[ClientConnection]:
        return self._gw.alpaca_stock_stream(feed, self._auth())

    async def preview_bars(
        self, ref: SymbolRef, feed: AlpacaStreamFeed, timeframe: str, start: int, end: int
    ) -> list[dict[str, Any]]:
        return await self._preview_rows(
            ref,
            feed,
            "bars",
            start,
            end,
            {
                "timeframe": timeframe,
                "adjustment": "split",
            },
        )

    async def preview_trades(
        self, ref: SymbolRef, feed: AlpacaStreamFeed, start: int, end: int
    ) -> list[dict[str, Any]]:
        return await self._preview_rows(ref, feed, "trades", start, end, {})

    async def preview_latest_trade(
        self, ref: SymbolRef, feed: AlpacaStreamFeed
    ) -> dict[str, Any] | None:
        url = f"https://{DATA_HOST}/v2/stocks/{quote(ref.provider_symbol, safe='')}/trades/latest"
        data = await self._get(url, {"feed": feed}, missing_ok=True)
        if data is None:
            return None
        if not isinstance(data, dict):
            raise _bad_response()
        trade = data.get("trade")
        if trade is not None and not isinstance(trade, dict):
            raise _bad_response()
        return trade

    async def _preview_rows(
        self,
        ref: SymbolRef,
        feed: AlpacaStreamFeed,
        kind: str,
        start: int,
        end: int,
        extra: dict[str, str],
    ) -> list[dict[str, Any]]:
        if start >= end:
            return []
        url = f"https://{DATA_HOST}/v2/stocks/{quote(ref.provider_symbol, safe='')}/{kind}"
        params = {
            "feed": "sip" if feed == "delayed_sip" else feed, "start": _rfc3339(start),
            "end": datetime.fromtimestamp(end / 1000, UTC).isoformat(timespec="milliseconds"),
            "sort": "asc", "limit": 10_000, **extra,
        }  # fmt: skip
        rows: list[dict[str, Any]] = []
        seen: set[str] = set()
        for _ in range(4):
            data = await self._get(url, params)
            if not isinstance(data, dict):
                raise _bad_response()
            batch = data.get(kind) or []
            token = data.get("next_page_token")
            if not isinstance(batch, list) or any(not isinstance(row, dict) for row in batch):
                raise _bad_response()
            rows.extend(batch)
            if token is None:
                return rows
            if not isinstance(token, str) or token in seen:
                raise _bad_response()
            seen.add(token)
            params["page_token"] = token
        raise _bad_response()

    async def fetch_bars(
        self,
        ref: SymbolRef,
        tf: str,
        start_ms: int,
        end_ms: int,
        *,
        page_limit: int | None = None,
    ) -> AsyncIterator[BarPage]:
        if tf not in ALPACA_TF:
            raise ProviderError(
                "provider.unsupported_timeframe",
                f"{tf} bars aren't available from this provider.",
                "Choose another timeframe.",
            )
        timeframe = ALPACA_TF[tf]
        limit = max(1, min(MAX_PAGE, page_limit or MAX_PAGE))
        horizon = self._now_ms() - DELAY_MS
        # Latest open time worth asking for: before end_ms (exclusive) and, for intraday bars,
        # already finished. Longer bars are kept exact by the per-bar check below.
        newest = horizon - TF_MS[tf] if tf in _INTRADAY else horizon
        last_open = min(end_ms - 1, newest)
        if last_open < start_ms:
            return
        url = f"https://{DATA_HOST}/v2/stocks/{quote(ref.provider_symbol, safe='')}/bars"
        params: dict[str, Any] = {
            "timeframe": timeframe,
            "feed": "sip",
            "adjustment": "raw",
            "limit": limit,
            "start": _rfc3339(start_ms),
            "end": _rfc3339(last_open),
        }
        token: str | None = None
        while True:
            if token is not None:
                params["page_token"] = token
            data = await self._get(url, params)
            try:
                raw = data.get("bars") or []  # Alpaca sends null for an empty range
                opens = [self._key_ms(b["t"], tf) for b in raw]
                keep = [
                    i
                    for i, o in enumerate(opens)
                    if start_ms <= o < end_ms and _bar_end_ms(o, tf) <= horizon
                ]
                next_token = data.get("next_page_token") or None
                table = await self._to_table(raw, opens, keep, tf)
            except (KeyError, TypeError, ValueError, AttributeError) as exc:
                raise _bad_response() from exc
            # Bars ascend, so one at or past the range or still open means the range is done.
            reached_end = any(o >= end_ms or _bar_end_ms(o, tf) > horizon for o in opens)
            done = next_token is None or next_token == token or reached_end
            if table.num_rows:
                resume = _bar_end_ms(opens[keep[-1]], tf)
                yield BarPage(table, None if done else resume)
            if done:
                return
            token = next_token

    @staticmethod
    def _key_ms(stamp: str, tf: str) -> int:
        ms = _parse_ms(stamp)
        return ms if tf in _INTRADAY else _ny_midnight_ms(_ny_date(ms))

    async def _to_table(
        self, raw: list[dict[str, Any]], opens: list[int], keep: list[int], tf: str
    ) -> pa.Table:
        rows = [raw[i] for i in keep]
        kept_opens = [opens[i] for i in keep]
        if tf in _INTRADAY and kept_opens:
            sessions = await asyncio.to_thread(
                _tag_sessions, kept_opens
            )  # the calendar builds slowly
        else:
            sessions = ["regular"] * len(rows)
        n = len(rows)
        columns = [
            pa.array(kept_opens, pa.int64()).cast(pa.timestamp("ms", tz="UTC")),
            pa.array([float(r["o"]) for r in rows], pa.float64()),
            pa.array([float(r["h"]) for r in rows], pa.float64()),
            pa.array([float(r["l"]) for r in rows], pa.float64()),
            pa.array([float(r["c"]) for r in rows], pa.float64()),
            pa.array([float(r["v"]) for r in rows], pa.float64()),
            pa.nulls(n, pa.float64()),
            pa.array([None if r.get("n") is None else int(r["n"]) for r in rows], pa.int64()),
            pa.array([None if r.get("vw") is None else float(r["vw"]) for r in rows], pa.float64()),
            pa.array(sessions, pa.string()),
        ]
        return pa.Table.from_arrays(columns, schema=BAR_SCHEMA)

    # -- corporate actions -------------------------------------------------

    async def fetch_corporate_actions(
        self, ref: SymbolRef, start: date, end: date
    ) -> list[CorporateAction]:
        url = f"https://{DATA_HOST}/v1/corporate-actions"
        params: dict[str, Any] = {
            "symbols": ref.provider_symbol,
            "types": "forward_split,reverse_split",
            "start": start.isoformat(),
            "end": end.isoformat(),
            "limit": ACTIONS_PAGE,
        }
        actions: list[CorporateAction] = []
        token: str | None = None
        while True:
            if token is not None:
                params["page_token"] = token
            data = await self._get(url, params, unavailable=frozenset({403, 404}))
            try:
                found = data.get("corporate_actions") or {}
                for entry in (
                    *(found.get("forward_splits") or []),
                    *(found.get("reverse_splits") or []),
                ):
                    actions.append(
                        CorporateAction(
                            ex_date=date.fromisoformat(entry["ex_date"]),
                            kind="split",
                            ratio=float(entry["new_rate"]) / float(entry["old_rate"]),
                            cash=None,
                        )
                    )
                next_token = data.get("next_page_token") or None
            except (KeyError, TypeError, ValueError, ZeroDivisionError, AttributeError) as exc:
                raise _bad_response() from exc
            if next_token is None or next_token == token:
                break
            token = next_token
        return sorted(actions, key=lambda a: a.ex_date)
