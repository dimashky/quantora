"""Which datasets (instrument, timeframe, source) exist, and which one is primary."""

from datetime import UTC, datetime, timedelta
from typing import Any

import duckdb
from pydantic import BaseModel

from quantora_engine.core.errors import NotFound
from quantora_engine.data.bars import require_instrument
from quantora_engine.store.duckdb import MarketDB

_EPOCH = datetime(1970, 1, 1, tzinfo=UTC)
_FIELDS = (
    "instrument_id, timeframe, source, is_primary, start_ts, end_ts, bar_count, volume_scope, "
    "turnover_kind, derived_from, last_synced_at, last_error, notes"
)


class Coverage(BaseModel):
    instrument_id: int
    timeframe: str
    source: str
    is_primary: bool
    start_ts: int | None  # epoch milliseconds
    end_ts: int | None
    bar_count: int
    volume_scope: str
    turnover_kind: str
    derived_from: str | None
    last_synced_at: int | None
    last_error: str | None
    notes: str | None


def _ms(value: datetime | None) -> int | None:
    return None if value is None else (value - _EPOCH) // timedelta(milliseconds=1)


def _to_coverage(row: tuple[Any, ...]) -> Coverage:
    values = list(row)
    for i in (4, 5, 10):
        values[i] = _ms(values[i])
    return Coverage(**dict(zip(Coverage.model_fields, values, strict=True)))


class CoverageRepo:
    def __init__(self, db: MarketDB) -> None:
        self._db = db

    def upsert_from_bars(
        self,
        instrument_id: int,
        tf: str,
        source: str,
        *,
        volume_scope: str,
        turnover_kind: str,
        derived_from: str | None = None,
        history_floor_ms: int | None = None,
    ) -> None:
        """Recompute start, end and count from `bars`. The first dataset becomes primary.
        A `history_floor_ms` is set in the same write, so no crash can leave the row
        without the floor that says older history is still to come."""

        def work(conn: duckdb.DuckDBPyConnection) -> None:
            require_instrument(conn, instrument_id)
            has_primary = conn.execute(
                "SELECT 1 FROM coverage WHERE instrument_id = ? AND timeframe = ? AND is_primary",
                [instrument_id, tf],
            ).fetchone()
            conn.execute(
                """INSERT INTO coverage (instrument_id, timeframe, source, is_primary, start_ts,
                       end_ts, bar_count, volume_scope, turnover_kind, derived_from)
                   SELECT ?, ?, ?, ?, min(ts), max(ts), count(*), ?, ?, ?
                   FROM bars WHERE instrument_id = ? AND timeframe = ? AND source = ?
                   ON CONFLICT (instrument_id, timeframe, source) DO UPDATE SET
                       start_ts = excluded.start_ts, end_ts = excluded.end_ts,
                       bar_count = excluded.bar_count, volume_scope = excluded.volume_scope,
                       turnover_kind = excluded.turnover_kind,
                       derived_from = excluded.derived_from""",
                [
                    instrument_id, tf, source, has_primary is None,
                    volume_scope, turnover_kind, derived_from,
                    instrument_id, tf, source,
                ],
            )  # fmt: skip
            if history_floor_ms is not None:
                conn.execute(
                    "UPDATE coverage SET history_floor_ts = "
                    "make_timestamp(?::BIGINT * 1000)::TIMESTAMPTZ "
                    "WHERE instrument_id = ? AND timeframe = ? AND source = ?",
                    [history_floor_ms, instrument_id, tf, source],
                )

        self._db.write(work)

    def get(self, instrument_id: int) -> list[Coverage]:
        with self._db.cursor() as cur:
            rows = cur.execute(
                f"SELECT {_FIELDS} FROM coverage WHERE instrument_id = ? "
                "ORDER BY timeframe, source",
                [instrument_id],
            ).fetchall()
        return [_to_coverage(r) for r in rows]

    def page(self, limit: int, offset: int) -> tuple[list[tuple[Coverage, str, str]], int]:
        """Datasets of every instrument by symbol, with (coverage, symbol, asset_class)."""
        cols = ", ".join("c." + f.strip() for f in _FIELDS.split(","))
        with self._db.cursor() as cur:
            total = cur.execute("SELECT count(*) FROM coverage").fetchall()[0][0]
            rows = cur.execute(
                f"""SELECT {cols}, i.symbol, i.asset_class
                    FROM coverage c JOIN instruments i ON i.id = c.instrument_id
                    ORDER BY i.symbol, c.instrument_id, c.timeframe, c.source LIMIT ? OFFSET ?""",
                [limit, offset],
            ).fetchall()
        n = len(Coverage.model_fields)
        return [(_to_coverage(r[:n]), r[n], r[n + 1]) for r in rows], int(total)

    def primary_source(self, instrument_id: int, tf: str) -> str | None:
        with self._db.cursor() as cur:
            row = cur.execute(
                "SELECT source FROM coverage "
                "WHERE instrument_id = ? AND timeframe = ? AND is_primary",
                [instrument_id, tf],
            ).fetchone()
        return None if row is None else str(row[0])

    def set_primary(self, instrument_id: int, tf: str, source: str) -> None:
        def work(conn: duckdb.DuckDBPyConnection) -> None:
            exists = conn.execute(
                "SELECT 1 FROM coverage WHERE instrument_id = ? AND timeframe = ? AND source = ?",
                [instrument_id, tf, source],
            ).fetchone()
            if exists is None:
                raise NotFound(
                    f"No {tf} data from {source} for this instrument.",
                    hint="Sync or import that data first.",
                )
            conn.execute(
                "UPDATE coverage SET is_primary = (source = ?) "
                "WHERE instrument_id = ? AND timeframe = ?",
                [source, instrument_id, tf],
            )

        self._db.write(work)

    def mark_synced(
        self,
        instrument_id: int,
        tf: str,
        source: str,
        error: str | None = None,
        *,
        checked_through: int | None = None,
    ) -> None:
        self._update(
            instrument_id,
            tf,
            source,
            "last_synced_at = now(), last_error = ?, last_error_code = NULL, last_error_at = NULL,"
            " checked_through_ts = GREATEST(checked_through_ts, make_timestamp_ms(?)::TIMESTAMPTZ)",
            error,
            checked_through,
        )

    def checked_through(self, instrument_id: int, tf: str, source: str) -> int | None:
        with self._db.cursor() as cur:
            row = cur.execute(
                "SELECT checked_through_ts FROM coverage "
                "WHERE instrument_id = ? AND timeframe = ? AND source = ?",
                [instrument_id, tf, source],
            ).fetchone()
        return _ms(row[0]) if row else None

    def mark_error(self, instrument_id: int, tf: str, source: str, code: str, message: str) -> None:
        """Record why the last sync failed, with its code and time; last_synced_at is unchanged."""
        self._update(
            instrument_id,
            tf,
            source,
            "last_error_code = ?, last_error_at = now(), last_error = ?",
            code,
            message,
        )

    def set_notes(self, instrument_id: int, tf: str, source: str, notes: str | None) -> None:
        self._update(instrument_id, tf, source, "notes = ?", notes)

    def history_floor(self, instrument_id: int, tf: str, source: str) -> int | None:
        """How far back older history is still to be fetched (epoch ms); None if nothing is."""
        with self._db.cursor() as cur:
            row = cur.execute(
                "SELECT history_floor_ts FROM coverage "
                "WHERE instrument_id = ? AND timeframe = ? AND source = ?",
                [instrument_id, tf, source],
            ).fetchone()
        return None if row is None else _ms(row[0])

    def set_history_floor(
        self, instrument_id: int, tf: str, source: str, floor_ms: int | None
    ) -> None:
        self._update(
            instrument_id,
            tf,
            source,
            "history_floor_ts = make_timestamp(?::BIGINT * 1000)::TIMESTAMPTZ",
            floor_ms,
        )

    def _update(
        self, instrument_id: int, tf: str, source: str, assignment: str, *values: object
    ) -> None:
        def work(conn: duckdb.DuckDBPyConnection) -> None:
            cur = conn.execute(
                f"UPDATE coverage SET {assignment} "
                "WHERE instrument_id = ? AND timeframe = ? AND source = ?",
                [*values, instrument_id, tf, source],
            )
            row = cur.fetchone()
            if row is None or int(row[0]) == 0:
                raise NotFound(f"No {tf} data from {source} for this instrument.")

        self._db.write(work)
