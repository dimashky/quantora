"""The provider protocol: what a market-data source must offer the sync task.

Providers stream *finished* bars page by page. Daily-bar keys differ by asset class: crypto
daily bars open at 00:00 UTC, equity daily bars at 00:00 America/New_York. A provider never
fixes or drops odd values (the quality checks flag them); it only leaves out unfinished bars.
"""

from collections.abc import AsyncIterator
from dataclasses import dataclass
from datetime import UTC, date, datetime
from math import isfinite
from typing import Literal, Protocol

import pyarrow as pa

from quantora_engine.data.symbols import AssetClass, SymbolRef

# Fixed bar lengths in milliseconds. "1M" is a lower bound (a month is 28 to 31 days); use
# `bar_end_ms` for the exact end of a monthly bar.
TF_MS: dict[str, int] = {
    "1m": 60_000,
    "5m": 300_000,
    "15m": 900_000,
    "30m": 1_800_000,
    "1h": 3_600_000,
    "4h": 14_400_000,
    "1D": 86_400_000,
    "1W": 604_800_000,
    "1M": 28 * 86_400_000,
}

# Quantora timeframe -> Binance interval (the intervals Binance serves natively).
PROVIDER_TF: dict[str, str] = {
    "1m": "1m",
    "5m": "5m",
    "15m": "15m",
    "30m": "30m",
    "1h": "1h",
    "4h": "4h",
    "1D": "1d",
    "1W": "1w",
    "1M": "1M",
}


@dataclass(frozen=True)
class Capabilities:
    timeframes: tuple[str, ...]
    asset_classes: tuple[AssetClass, ...]
    earliest: date
    volume_scope: Literal["consolidated", "single_venue"]
    has_turnover: bool
    delay_ms: int


@dataclass(frozen=True)
class BarPage:
    table: pa.Table  # BAR_SCHEMA
    next_start_ms: int | None  # where the next page starts; None when the range is done


@dataclass(frozen=True)
class LiveCandle:
    ts: int
    end_ts: int
    open: float
    high: float
    low: float
    close: float

    def __post_init__(self) -> None:
        if self.ts >= self.end_ts or not all(
            isfinite(value) and value > 0 for value in (self.open, self.high, self.low, self.close)
        ):
            raise ValueError("invalid forming candle")
        if not self.low <= min(self.open, self.close) <= max(self.open, self.close) <= self.high:
            raise ValueError("inconsistent forming candle prices")


@dataclass(frozen=True)
class LiveUpdate:
    candle: LiveCandle | None = None
    price: float | None = None
    price_ts: int | None = None
    closed_ts: int | None = None


@dataclass(frozen=True)
class CorporateAction:
    ex_date: date
    kind: Literal["split", "dividend"]
    ratio: float | None  # split ratio (new shares per old); None for dividends
    cash: float | None  # cash per share; None for splits


class Provider(Protocol):
    id: str

    def capabilities(self) -> Capabilities: ...

    async def list_symbols(self) -> list[SymbolRef]: ...

    def fetch_bars(
        self,
        ref: SymbolRef,
        tf: str,
        start_ms: int,
        end_ms: int,
        *,
        page_limit: int | None = None,
    ) -> AsyncIterator[BarPage]:
        """Finished bars with open time in [start_ms, end_ms), in pages of at most
        `page_limit` rows (and never more than the provider's own maximum)."""
        ...

    async def fetch_corporate_actions(
        self, ref: SymbolRef, start: date, end: date
    ) -> list[CorporateAction]: ...


def final_cutoff(now_ms: int, tf_ms: int, delay_ms: int) -> int:
    """The latest open time (inclusive) of a finished bar: open + tf_ms <= now_ms - delay_ms."""
    return now_ms - delay_ms - tf_ms


def bar_end_ms(open_ms: int, tf: str) -> int:
    """The exact end of the bar that opens at `open_ms` (calendar-aware for months)."""
    if tf != "1M":
        return open_ms + TF_MS[tf]
    opened = datetime.fromtimestamp(open_ms / 1000, UTC)
    year, month = (opened.year + 1, 1) if opened.month == 12 else (opened.year, opened.month + 1)
    return int(datetime(year, month, 1, tzinfo=UTC).timestamp() * 1000)
