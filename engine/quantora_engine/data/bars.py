"""Bars: idempotent, source-keyed merge and windowed reads.

The logical key is (instrument_id, timeframe, source, ts). Sources never overwrite each
other, and every read names exactly one source.
"""

import logging
from dataclasses import dataclass, field
from datetime import date
from typing import Any, Literal

import duckdb
import pyarrow as pa

from quantora_engine.core.errors import NotFound
from quantora_engine.store.duckdb import MarketDB

BAR_SCHEMA = pa.schema(
    [
        pa.field("ts", pa.timestamp("ms", tz="UTC"), nullable=False),
        pa.field("open", pa.float64(), nullable=False),
        pa.field("high", pa.float64(), nullable=False),
        pa.field("low", pa.float64(), nullable=False),
        pa.field("close", pa.float64(), nullable=False),
        pa.field("volume", pa.float64(), nullable=False),
        pa.field("turnover", pa.float64()),
        pa.field("trade_count", pa.int64()),
        pa.field("vwap", pa.float64()),
        pa.field("session", pa.string(), nullable=False),
    ]
)

log = logging.getLogger(__name__)

MAX_LIMIT = 20_000
_REQUIRED = ("ts", "open", "high", "low", "close", "volume", "session")
_OPTIONAL = ("turnover", "trade_count", "vwap")
_VALUE_COLS = (
    "open",
    "high",
    "low",
    "close",
    "volume",
    "turnover",
    "trade_count",
    "vwap",
    "session",
)
_REVISION_COLS = ("open", "high", "low", "close", "volume")
_COLS = ", ".join(BAR_SCHEMA.names)


class BadWindow(ValueError):
    """The window arguments of a read contradict each other (not a fault in the stored data)."""


@dataclass(frozen=True)
class MergeResult:
    inserted: int
    updated: int
    unchanged: int
    revised_ts: list[int] = field(default_factory=list)  # epoch ms, OHLCV changed


def require_instrument(conn: duckdb.DuckDBPyConnection, instrument_id: int) -> None:
    """Inside a write: refuse data for an instrument that isn't in the library (any more).

    Deleting an instrument takes the writer lock too, so a task still running when its
    instrument is deleted can't recreate bars, issues or coverage for it afterwards.
    """
    rows = conn.execute("SELECT 1 FROM instruments WHERE id = ?", [instrument_id]).fetchall()
    if not rows:  # fetchall: a half-read result would block the next statement
        raise NotFound("That instrument isn't in your library.", code="instruments.not_found")


def _validate_page(page: pa.Table) -> pa.Table:
    missing = [c for c in _REQUIRED if c not in page.column_names]
    if missing:
        raise ValueError(f"Bar page is missing required columns: {', '.join(missing)}")
    columns = []
    for f in BAR_SCHEMA:
        if f.name in page.column_names:
            col = page.column(f.name)
            try:
                col = col.cast(f.type)
            except (pa.ArrowInvalid, pa.ArrowNotImplementedError) as e:
                raise ValueError(f"Column '{f.name}' cannot be read as {f.type}: {e}") from e
        else:
            col = pa.nulls(page.num_rows, f.type)
        if not f.nullable and col.null_count:
            raise ValueError(f"Column '{f.name}' contains null values")
        columns.append(col)
    return pa.Table.from_arrays(columns, schema=BAR_SCHEMA)


def _distinct(cols: tuple[str, ...]) -> str:
    return " OR ".join(f"b.{c} IS DISTINCT FROM i.{c}" for c in cols)


def merge_bars(
    db: MarketDB, instrument_id: int, tf: str, source: str, page: pa.Table
) -> MergeResult:
    """Merge one page into `bars` for one source; the page is never held beyond this call.

    Rows with the same ts inside the page keep the last one. Existing rows that differ are
    updated, new rows are inserted, identical rows are left alone. Does not touch coverage.
    """
    table = _validate_page(page)
    if table.num_rows == 0:
        return MergeResult(0, 0, 0, [])
    table = table.append_column("_rn", pa.array(range(table.num_rows), pa.int64()))
    key = "b.instrument_id = ? AND b.timeframe = ? AND b.source = ? AND b.ts = i.ts"
    key_args = [instrument_id, tf, source]

    def work(conn: duckdb.DuckDBPyConnection) -> MergeResult:
        require_instrument(conn, instrument_id)
        conn.register("_bar_page", table)
        # A failed statement aborts the transaction, and cleanup statements would then raise
        # and hide the real error. The cursor is closed after write() and the rollback undoes
        # the temp table, so cleanup runs on the success path only.
        conn.execute(
            f"""CREATE OR REPLACE TEMP TABLE _bar_incoming AS
                SELECT {_COLS} FROM _bar_page
                QUALIFY row_number() OVER (PARTITION BY ts ORDER BY _rn DESC) = 1"""
        )
        conn.unregister("_bar_page")
        row = conn.execute(
            f"""SELECT count(*),
                    count(*) FILTER (WHERE {_distinct(_VALUE_COLS)})
                FROM bars b JOIN _bar_incoming i ON {key}""",
            key_args,
        ).fetchone()
        matched, updated = (int(row[0]), int(row[1])) if row else (0, 0)
        revised = conn.execute(
            f"""SELECT epoch_ms(i.ts) FROM bars b JOIN _bar_incoming i ON {key}
                WHERE {_distinct(_REVISION_COLS)} ORDER BY i.ts""",
            key_args,
        ).fetchall()
        if updated:
            sets = ", ".join(f"{c} = i.{c}" for c in _VALUE_COLS)
            conn.execute(
                f"""UPDATE bars AS b SET {sets}, ingested_at = now()
                    FROM _bar_incoming i WHERE {key} AND ({_distinct(_VALUE_COLS)})""",
                key_args,
            )
        cur = conn.execute(
            f"""INSERT INTO bars (instrument_id, timeframe, source, {_COLS}, ingested_at)
                SELECT ?, ?, ?, {", ".join(f"i.{c}" for c in BAR_SCHEMA.names)}, now()
                FROM _bar_incoming i
                WHERE NOT EXISTS (SELECT 1 FROM bars b WHERE {key})
                ORDER BY i.ts""",
            key_args + key_args,
        )
        ins = cur.fetchone()
        inserted = int(ins[0]) if ins else 0
        conn.execute("DROP TABLE IF EXISTS _bar_incoming")
        return MergeResult(inserted, updated, matched - updated, [int(r[0]) for r in revised])

    return db.write(work)


def read_bars(
    db: MarketDB,
    instrument_id: int,
    tf: str,
    source: str,
    *,
    before: int | None = None,
    after: int | None = None,
    start: int | None = None,
    end: int | None = None,
    limit: int = MAX_LIMIT,
    sessions: Literal["regular", "all"] = "all",
    adjust: Literal["raw", "split"] = "raw",
) -> pa.Table:
    """Bars of one source in ascending ts order.

    `before`/`after` are exclusive epoch ms; `start`/`end` are an inclusive window. With none
    of them, the latest `limit` bars. A window holding more than `limit` bars returns its
    first `limit` bars, so forward paging (next start = last ts + 1) never skips any.
    `sessions="regular"` also keeps 'na' (24/7 markets).
    """
    if (start is None) != (end is None):
        raise BadWindow("Give both start and end for a window, or neither.")
    modes = sum(x is not None for x in (before, after, start))
    if modes > 1:
        raise BadWindow("Use only one of before, after, or start with end.")
    if start is not None and end is not None and start > end:
        raise BadWindow("start must not be after end.")
    limit = max(1, min(int(limit), MAX_LIMIT))

    where = ["instrument_id = ?", "timeframe = ?", "source = ?"]
    args: list[Any] = [instrument_id, tf, source]
    inner_order = "DESC"  # latest N; a start/end window instead returns its first N
    ts_expr = "make_timestamp(?::BIGINT * 1000)::TIMESTAMPTZ"
    if before is not None:
        where.append(f"ts < {ts_expr}")
        args.append(before)
    elif after is not None:
        where.append(f"ts > {ts_expr}")
        args.append(after)
        inner_order = "ASC"
    elif start is not None and end is not None:
        inner_order = "ASC"
        where.append(f"ts >= {ts_expr}")
        where.append(f"ts <= {ts_expr}")
        args += [start, end]
    if sessions == "regular":
        where.append("session IN ('regular', 'na')")
    sql = (
        f"SELECT {_COLS} FROM ("
        f"SELECT {_COLS} FROM bars WHERE {' AND '.join(where)} "
        f"ORDER BY ts {inner_order} LIMIT {limit}) ORDER BY ts"
    )
    with db.cursor() as cur:
        if adjust == "split":
            factors = _factor_intervals(cur, instrument_id, source)
            if factors.num_rows:
                cur.register("_split_factors", factors)
                result = cur.sql(_adjusted_sql(sql), params=args).to_arrow_table()
                return result.cast(BAR_SCHEMA)
        result = cur.sql(sql, params=args).to_arrow_table()
    return result.cast(BAR_SCHEMA)


_NY_DATE = "timezone('America/New_York', w.ts)::DATE"


def _adjusted_sql(windowed: str) -> str:
    """Wrap a windowed bar query: join each bar to the factor interval of its NY session date."""
    div = "/ coalesce(f.factor, 1.0)"
    return f"""SELECT w.ts, w.open {div} AS open, w.high {div} AS high, w.low {div} AS low,
            w.close {div} AS close, w.volume * coalesce(f.factor, 1.0) AS volume,
            w.turnover, w.trade_count, w.vwap {div} AS vwap, w.session
        FROM ({windowed}) w
        LEFT JOIN _split_factors f ON {_NY_DATE} >= f.lo AND {_NY_DATE} < f.hi
        ORDER BY w.ts"""


def _factor_intervals(cur: duckdb.DuckDBPyConnection, instrument_id: int, source: str) -> pa.Table:
    """Cumulative split factor as intervals [lo, hi) of session dates; empty without splits.

    One row per split (de-duplicated by ex_date, preferring the dataset's own provider, then
    the lowest source name). A bar dated d has factor = product of ratios of splits with
    ex_date > d, so the interval before the first split carries the product of them all.
    """
    provider = source.replace("-", ":").split(":")[0]
    rows = cur.execute(
        """SELECT ex_date, ratio, source FROM corporate_actions
           WHERE instrument_id = ? AND kind = 'split'
           ORDER BY ex_date, (split_part(source, ':', 1) = ?) DESC, source""",
        [instrument_id, provider],
    ).fetchall()
    splits: list[tuple[date, float]] = []
    seen: set[date] = set()
    for ex_date, ratio, src in rows:
        if ex_date in seen:
            continue
        seen.add(ex_date)
        if ratio is None or ratio <= 0:
            log.warning(
                "Ignoring split with unusable ratio %r on %s from %s (instrument %s)",
                ratio, ex_date, src, instrument_id,
            )  # fmt: skip
            continue
        splits.append((ex_date, float(ratio)))
    lo_bound, hi_bound = date(1, 1, 1), date(9999, 12, 31)
    los, his, factors = [], [], []
    for i in range(len(splits) + 1):
        factor = 1.0
        for _, ratio in splits[i:]:
            factor *= ratio
        los.append(splits[i - 1][0] if i else lo_bound)
        his.append(splits[i][0] if i < len(splits) else hi_bound)
        factors.append(factor)
    if not splits:
        return pa.table({"lo": pa.array([], pa.date32()), "hi": pa.array([], pa.date32()),
                         "factor": pa.array([], pa.float64())})  # fmt: skip
    return pa.table(
        {
            "lo": pa.array(los, pa.date32()),
            "hi": pa.array(his, pa.date32()),
            "factor": pa.array(factors, pa.float64()),
        }
    )
