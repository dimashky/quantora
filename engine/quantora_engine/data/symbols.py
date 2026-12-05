"""The cached symbol universe: what each provider offers, searchable offline."""

from collections.abc import Iterable
from datetime import UTC, datetime
from typing import Any, Literal

import pyarrow as pa
from pydantic import BaseModel

from quantora_engine.core.errors import EngineError
from quantora_engine.store.duckdb import MarketDB

AssetClass = Literal["equity", "etf", "crypto"]
InstrumentStatus = Literal["active", "delisted", "unknown"]

MAX_SEARCH_LIMIT = 200

_COLUMNS = (
    "provider, provider_symbol, symbol, name, asset_class, exchange, currency, "
    "base_asset, quote_asset, tz, price_precision, COALESCE(status, 'active')"
)


class SymbolRef(BaseModel):
    provider: str
    provider_symbol: str
    symbol: str
    name: str | None = None
    asset_class: AssetClass
    exchange: str | None = None
    currency: str | None = None
    base_asset: str | None = None
    quote_asset: str | None = None
    tz: str | None = None
    price_precision: int | None = None
    status: InstrumentStatus = "active"


class SymbolHit(SymbolRef):
    """A search result: the ref plus the instrument id when it has already been added."""

    instrument_id: int | None = None


_REF_FIELDS = tuple(SymbolRef.model_fields)


def _escape_like(text: str) -> str:
    return text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


class SymbolUniverse:
    def __init__(self, market_db: MarketDB) -> None:
        self._db = market_db

    def replace(self, provider: str, refs: Iterable[SymbolRef]) -> int:
        """Swap in a provider's full symbol list and update its instruments' status.

        Instruments the provider no longer lists become 'delisted'; they are never deleted.
        An empty list is refused, so a failed fetch can't mark everything delisted. A symbol
        listed twice keeps its first entry. Returns the number of symbols stored.
        """
        unique: dict[str, SymbolRef] = {}
        for ref in refs:
            unique.setdefault(ref.provider_symbol, ref)
        rows = list(unique.values())
        if not rows:
            raise EngineError(
                "symbols.empty_universe",
                "The provider returned no symbols, so the saved symbol list was left as it was.",
                "Try refreshing the symbol list again later.",
            )
        fetched_at = datetime.now(UTC)
        table = pa.table(
            {
                "provider": [provider] * len(rows),
                **{f: [getattr(r, f) for r in rows] for f in _REF_FIELDS if f != "provider"},
                "fetched_at": pa.array([fetched_at] * len(rows), type=pa.timestamp("us", "UTC")),
            }
        )

        def work(conn: Any) -> int:
            conn.execute("DELETE FROM symbol_universe WHERE provider = ?", [provider])
            conn.register("_new_universe", table)
            try:
                conn.execute(
                    f"INSERT INTO symbol_universe ({', '.join(_REF_FIELDS)}, fetched_at) "
                    f"SELECT {', '.join(_REF_FIELDS)}, fetched_at FROM _new_universe"
                )
            finally:
                conn.unregister("_new_universe")
            conn.execute(
                "UPDATE instruments SET status = COALESCE(u.status, 'active') "
                "FROM symbol_universe u WHERE instruments.provider = ? AND "
                "u.provider = instruments.provider "
                "AND u.provider_symbol = instruments.provider_symbol",
                [provider],
            )
            conn.execute(
                "UPDATE instruments SET status = 'delisted' WHERE provider = ? AND NOT EXISTS ("
                "SELECT 1 FROM symbol_universe u WHERE u.provider = instruments.provider "
                "AND u.provider_symbol = instruments.provider_symbol)",
                [provider],
            )
            return len(rows)

        return self._db.write(work)

    def get(self, provider: str, provider_symbol: str) -> SymbolRef | None:
        with self._db.cursor() as cur:
            row = cur.execute(
                f"SELECT {_COLUMNS} FROM symbol_universe "
                "WHERE provider = ? AND provider_symbol = ?",
                [provider, provider_symbol],
            ).fetchone()
        return SymbolRef(**dict(zip(_REF_FIELDS, row, strict=True))) if row else None

    def search(self, q: str, limit: int = 50) -> list[SymbolHit]:
        """Offline, case-insensitive search. Order: exact symbol, symbol prefix, symbol
        contains, name contains; within a rank, shorter symbols first, then alphabetical."""
        text = q.strip().lower()
        if not text:
            return []
        limit = max(1, min(limit, MAX_SEARCH_LIMIT))
        like = _escape_like(text)
        sql = """
            WITH ranked AS (
                SELECT u.provider, u.provider_symbol, u.symbol, u.name, u.asset_class,
                       u.exchange, u.currency, u.base_asset, u.quote_asset, u.tz,
                       u.price_precision, COALESCE(u.status, 'active') AS status,
                       i.id AS instrument_id,
                       CASE
                           WHEN lower(u.symbol) = ? THEN 0
                           WHEN lower(u.symbol) LIKE ? ESCAPE '\\' THEN 1
                           WHEN lower(u.symbol) LIKE ? ESCAPE '\\' THEN 2
                           WHEN lower(u.name) LIKE ? ESCAPE '\\' THEN 3
                       END AS rank
                FROM symbol_universe u
                LEFT JOIN instruments i
                  ON i.provider = u.provider AND i.provider_symbol = u.provider_symbol
            )
            SELECT * EXCLUDE (rank) FROM ranked WHERE rank IS NOT NULL
            ORDER BY rank, length(symbol), symbol, provider
            LIMIT ?
        """
        params = [text, f"{like}%", f"%{like}%", f"%{like}%", limit]
        with self._db.cursor() as cur:
            rows = cur.execute(sql, params).fetchall()
        fields = (*_REF_FIELDS, "instrument_id")
        return [SymbolHit(**dict(zip(fields, row, strict=True))) for row in rows]
