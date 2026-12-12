"""The instruments the user has added, and their removal."""

from datetime import UTC, datetime, timedelta
from typing import Any

from pydantic import BaseModel

from quantora_engine.core.errors import NotFound
from quantora_engine.data.symbols import AssetClass, InstrumentStatus, SymbolRef
from quantora_engine.store.duckdb import MarketDB
from quantora_engine.store.sqlite import AppDB, AuditEntry, _insert_audit

_EPOCH = datetime(1970, 1, 1, tzinfo=UTC)

_FIELDS = (
    "id, symbol, name, asset_class, exchange, provider, provider_symbol, currency, "
    "base_asset, quote_asset, tz, price_precision, status, added_at"
)

# Tables keyed by instrument_id, emptied when an instrument is deleted.
_DEPENDENT_TABLES = ("bars", "coverage", "data_issues", "corporate_actions")


class Instrument(BaseModel):
    id: int
    symbol: str
    name: str | None
    asset_class: AssetClass
    exchange: str | None
    provider: str
    provider_symbol: str
    currency: str | None
    base_asset: str | None
    quote_asset: str | None
    tz: str | None
    price_precision: int | None
    status: InstrumentStatus
    added_at: int  # epoch milliseconds


def _to_instrument(row: tuple[Any, ...]) -> Instrument:
    *rest, added_at = row
    names = list(Instrument.model_fields)[:-1]
    return Instrument(
        **dict(zip(names, rest, strict=True)),
        added_at=(added_at - _EPOCH) // timedelta(milliseconds=1),
    )


class InstrumentRepo:
    def __init__(self, market_db: MarketDB, app_db: AppDB) -> None:
        self._db = market_db
        self._app = app_db

    def add(self, ref: SymbolRef) -> Instrument:
        """Add an instrument; adding one that already exists returns it unchanged."""

        def work(conn: Any) -> int:
            conn.execute(
                "INSERT INTO instruments (symbol, name, asset_class, exchange, provider, "
                "provider_symbol, currency, base_asset, quote_asset, tz, price_precision, status) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?) "
                "ON CONFLICT (provider, provider_symbol) DO NOTHING",
                [
                    ref.symbol,
                    ref.name,
                    ref.asset_class,
                    ref.exchange,
                    ref.provider,
                    ref.provider_symbol,
                    ref.currency,
                    ref.base_asset,
                    ref.quote_asset,
                    ref.tz,
                    ref.price_precision,
                    ref.status,
                ],
            )
            row = conn.execute(
                "SELECT id FROM instruments WHERE provider = ? AND provider_symbol = ?",
                [ref.provider, ref.provider_symbol],
            ).fetchone()
            return int(row[0])

        return self.get(self._db.write(work))

    def get(self, instrument_id: int) -> Instrument:
        with self._db.cursor() as cur:
            row = cur.execute(
                f"SELECT {_FIELDS} FROM instruments WHERE id = ?", [instrument_id]
            ).fetchone()
        if row is None:
            raise NotFound("That instrument isn't in your library.", code="instruments.not_found")
        return _to_instrument(row)

    def list(self) -> list[Instrument]:
        with self._db.cursor() as cur:
            rows = cur.execute(f"SELECT {_FIELDS} FROM instruments ORDER BY symbol, id").fetchall()
        return [_to_instrument(r) for r in rows]

    def bar_count(self, instrument_id: int) -> int:
        with self._db.cursor() as cur:
            row = cur.execute(
                "SELECT count(*) FROM bars WHERE instrument_id = ?", [instrument_id]
            ).fetchone()
        return int(row[0]) if row else 0

    def delete(self, instrument_id: int) -> int:
        """Delete an instrument and everything stored for it; returns the bars deleted.

        The market data goes in one DuckDB transaction. Then, in one app-database
        transaction, its watchlist entries and manual drawings go and the audit entry is written.
        If the engine stops between the commits, any leftover rows point at a missing
        instrument and are ignored by readers.
        """
        instrument = self.get(instrument_id)

        def work(conn: Any) -> int:
            row = conn.execute(
                "SELECT count(*) FROM bars WHERE instrument_id = ?", [instrument_id]
            ).fetchone()
            for table in _DEPENDENT_TABLES:
                conn.execute(f"DELETE FROM {table} WHERE instrument_id = ?", [instrument_id])
            conn.execute("DELETE FROM instruments WHERE id = ?", [instrument_id])
            return int(row[0])

        bars_deleted = self._db.write(work)
        with self._app.tx() as conn:
            conn.execute("DELETE FROM watchlist_items WHERE instrument_id = ?", (instrument_id,))
            conn.execute("DELETE FROM manual_drawings WHERE instrument_id = ?", (instrument_id,))
            _insert_audit(
                conn,
                AuditEntry(
                    "instruments",
                    "delete",
                    target=str(instrument_id),
                    detail={
                        "id": instrument_id,
                        "symbol": instrument.symbol,
                        "provider": instrument.provider,
                        "bars_deleted": bars_deleted,
                    },
                ),
            )
        return bars_deleted
