"""Seeding helpers for the bars and watchlist API tests."""

import pyarrow as pa

from quantora_engine.context import EngineContext
from quantora_engine.data.bars import merge_bars
from quantora_engine.data.symbols import SymbolRef

T0 = 1_700_000_000_000  # a Tuesday, in epoch ms
HOUR = 3_600_000
DAY = 86_400_000


def add_instrument(ctx: EngineContext, symbol: str, asset_class: str = "equity") -> int:
    ref = SymbolRef.model_validate(
        {
            "provider": "alpaca",
            "provider_symbol": symbol,
            "symbol": symbol,
            "name": f"{symbol} Inc.",
            "asset_class": asset_class,
        }
    )
    return ctx.instruments.add(ref).id


def seed_bars(
    ctx: EngineContext,
    instrument_id: int,
    tf: str,
    source: str,
    n: int,
    *,
    step: int = HOUR,
    t0: int = T0,
    base: float = 100.0,
    session: str = "regular",
    scope: str = "consolidated",
    skip: set[int] | None = None,
) -> list[int]:
    """Insert n bars (close = base + i) and their coverage; returns the stored timestamps."""
    ts = [t0 + i * step for i in range(n) if i not in (skip or set())]
    closes = [base + i for i in range(n) if i not in (skip or set())]
    page = pa.table(
        {
            "ts": pa.array(ts, pa.int64()).cast(pa.timestamp("ms", tz="UTC")),
            "open": closes,
            "high": [c + 1 for c in closes],
            "low": [c - 1 for c in closes],
            "close": closes,
            "volume": [1000.0] * len(ts),
            "session": [session] * len(ts),
        }
    )
    merge_bars(ctx.market_db, instrument_id, tf, source, page)
    ctx.coverage.upsert_from_bars(
        instrument_id, tf, source, volume_scope=scope, turnover_kind="none"
    )
    return ts
