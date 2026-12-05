"""Per-bar quality flags: the OR of the bits of every data issue that touches the bar."""

from typing import Literal

import pyarrow as pa

from quantora_engine.store.duckdb import MarketDB

# data_issues.kind -> bit in the `flags` column. duplicate_in_source has no bit.
GAP_BIT = 1
KIND_BITS = {
    "missing_volume": 2,
    "zero_volume": 4,
    "ohlc_invalid": 8,
    "outlier": 16,
    "revised": 32,
}
MISSING_VOLUME_BIT = KIND_BITS["missing_volume"]


def ts_expr(arg: str = "?") -> str:
    return f"make_timestamp({arg}::BIGINT * 1000)::TIMESTAMPTZ"


# One pass over the returned page: each bar gets the OR of the bits of the issues that touch it.
# Non-gap issues cover their own [ts_start, ts_end]. A gap issue names the MISSING opens, so its
# bit goes on the first stored bar after ts_end, i.e. the bar whose previous stored bar is at or
# before ts_end. `lo` is the stored bar before the page (or the first bar's own ts), so the
# first row is judged against the real neighbour and issues outside the window never join.
_FLAGS_SQL = f"""
WITH page AS (
    SELECT *, lag(ts) OVER (ORDER BY ts) AS prev_ts FROM _page
), iss AS (
    SELECT kind, ts_start, ts_end FROM data_issues
    WHERE instrument_id = ? AND timeframe = ? AND source = ?
      AND ts_end >= {ts_expr()} AND ts_start <= {ts_expr()}
      AND kind IN ('gap', {", ".join(f"'{k}'" for k in KIND_BITS)})
), hits AS (
    SELECT p.ts, CASE i.kind {" ".join(f"WHEN '{k}' THEN {b}" for k, b in KIND_BITS.items())}
                  END AS bit
    FROM page p JOIN iss i
      ON i.kind <> 'gap' AND i.ts_start <= p.ts AND i.ts_end >= p.ts
    UNION ALL
    SELECT p.ts, {GAP_BIT} AS bit
    FROM page p JOIN iss i
      ON i.kind = 'gap' AND i.ts_end < p.ts AND i.ts_end >= coalesce(p.prev_ts, {ts_expr()})
), flagged AS (
    SELECT ts, bit_or(bit)::UTINYINT AS flags FROM hits GROUP BY ts
)
SELECT p.* EXCLUDE (prev_ts), coalesce(f.flags, 0::UTINYINT) AS flags
FROM page p LEFT JOIN flagged f USING (ts)
ORDER BY p.ts
"""


def flag_page(
    db: MarketDB,
    page: pa.Table,
    instrument_id: int,
    tf: str,
    source: str,
    sessions: Literal["regular", "all"] = "all",
) -> pa.Table:
    """The page (ascending `ts`, a timestamp column) with a uint8 `flags` column added.

    `sessions` must match how the page was read: the bar before the page is looked up under
    the same session filter."""
    if page.num_rows == 0:
        return page.append_column("flags", pa.array([], pa.uint8()))
    first = int(page.column("ts")[0].cast(pa.int64()).as_py())  # epoch ms
    last = int(page.column("ts")[-1].cast(pa.int64()).as_py())
    where = "instrument_id = ? AND timeframe = ? AND source = ?"
    if sessions == "regular":
        where += " AND session IN ('regular', 'na')"
    with db.cursor() as cur:
        prev = cur.execute(
            f"SELECT epoch_ms(max(ts)) FROM bars WHERE {where} AND ts < {ts_expr()}",
            [instrument_id, tf, source, first],
        ).fetchall()[0][0]
        lo = first if prev is None else int(prev)
        cur.register("_page", page)
        try:
            out = cur.sql(
                _FLAGS_SQL, params=[instrument_id, tf, source, lo, last, lo]
            ).to_arrow_table()
        finally:
            cur.unregister("_page")
    schema = page.schema.append(pa.field("flags", pa.uint8(), nullable=False))
    return out.cast(schema)
