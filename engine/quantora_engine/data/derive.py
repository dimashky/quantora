"""Equity 1h/4h bars built locally from 30m regular-hours bars, anchored at 09:30 ET.

Alpaca's own 1h bars align to the clock and mix pre-market with regular hours, so they are
never used. A bucket opens at 09:30 + k * length and ends at the earlier of its length and
the session close (the 1h bar at 15:30 is a 30-minute partial; on early-close days the last
bucket is cut at the close).

A bucket is emitted only when every expected regular 30m bar inside it is present. Buckets
with a 30m gap (already flagged on the source dataset) and the newest, still-forming bucket
are therefore skipped: a bar is never invented. Re-running after more 30m data arrives fills
them in. Runs on worker threads only (the calendar build holds a lock).

Bad data stays flagged on the timeframe the user views: a derived bar built from a 30m bar
that carries an issue (any kind but `gap`) gets an issue of the same kind on the derived
dataset, and a derived bar whose values change on a rebuild gets a `revised` issue.
"""

import logging
from datetime import date, datetime, time, timedelta
from typing import Literal

import pyarrow as pa

from quantora_engine.data.bars import BAR_SCHEMA, MergeResult, merge_bars
from quantora_engine.data.calendar import NY, SessionCalendar
from quantora_engine.data.coverage import CoverageRepo
from quantora_engine.data.quality import Issue, record_issues, revision_issues
from quantora_engine.store.duckdb import MarketDB

log = logging.getLogger(__name__)

_BUCKET_MIN = {"1h": 60, "4h": 240}
_CHUNK_DAYS = 365  # about a year of 30m bars per pass, never the whole history
FLAGGED_INPUT = "Built from a flagged 30m bar."


def _day_start_ms(day: date) -> int:
    return int(datetime.combine(day, time(0, 0), tzinfo=NY).timestamp() * 1000)


def _ny_day(ts_ms: int) -> date:
    return datetime.fromtimestamp(ts_ms / 1000, tz=NY).date()


_AGGREGATE_SQL = """
WITH exp AS (
    SELECT ts FROM _expected
), a AS (
    SELECT * FROM _actual
), joined AS (
    SELECT e.ts AS ts_ms, a.open, a.high, a.low, a.close, a.volume, a.turnover,
           a.trade_count, a.vwap, a.ts IS NOT NULL AS present,
           timezone('America/New_York',
                    timezone('America/New_York', make_timestamp(e.ts * 1000)::TIMESTAMPTZ)::DATE
                    + TIME '09:30') AS anchor
    FROM exp e LEFT JOIN a ON epoch_ms(a.ts) = e.ts
), bucketed AS (
    SELECT *, epoch_ms(anchor) + ((ts_ms - epoch_ms(anchor)) // ({length} * 60000))
                                 * ({length} * 60000) AS bucket_ms
    FROM joined
)
SELECT make_timestamp(bucket_ms * 1000)::TIMESTAMPTZ AS ts,
       arg_min(open, ts_ms) AS open, max(high) AS high, min(low) AS low,
       arg_max(close, ts_ms) AS close, sum(volume) AS volume,
       CASE WHEN count(turnover) = count(*) THEN sum(turnover) END AS turnover,
       CASE WHEN count(trade_count) = count(*) THEN sum(trade_count)::BIGINT END AS trade_count,
       CASE WHEN count(vwap) = count(*) AND sum(volume) > 0
            THEN sum(vwap * volume) / sum(volume) END AS vwap,
       'regular' AS session
FROM bucketed
GROUP BY bucket_ms
HAVING count(*) FILTER (WHERE present) = count(*)
ORDER BY bucket_ms
"""


def derive_rth(
    db: MarketDB, instrument_id: int, tf: Literal["1h", "4h"], *, since_ms: int | None
) -> MergeResult:
    """Derive `tf` bars from the primary 30m dataset; `since_ms` is floored to its NY day."""
    length = _BUCKET_MIN.get(tf)
    if length is None:
        raise ValueError(f"Cannot derive timeframe {tf!r}; expected '1h' or '4h'.")
    repo = CoverageRepo(db)
    primary = repo.primary_source(instrument_id, "30m")
    if primary is None:
        return MergeResult(0, 0, 0, [])
    source_cov = next(
        (c for c in repo.get(instrument_id) if c.timeframe == "30m" and c.source == primary),
        None,
    )
    if source_cov is None or source_cov.start_ts is None or source_cov.end_ts is None:
        return MergeResult(0, 0, 0, [])
    first_ms = source_cov.start_ts
    if since_ms is not None:
        first_ms = max(first_ms, _day_start_ms(_ny_day(since_ms)))
    last_day = _ny_day(source_cov.end_ts)
    target = f"derived:{primary}-30m"
    calendar = SessionCalendar.get()

    inserted = updated = unchanged = 0
    revised: list[int] = []
    wrote = False
    day = _ny_day(first_ms)
    while day <= last_day:
        chunk_end_day = min(day + timedelta(days=_CHUNK_DAYS), last_day + timedelta(days=1))
        start_ms, end_ms = _day_start_ms(day), _day_start_ms(chunk_end_day) - 1
        day = chunk_end_day
        derived = _derive_chunk(db, calendar, instrument_id, primary, length, start_ms, end_ms)
        if derived.num_rows == 0:
            continue
        r = merge_bars(db, instrument_id, tf, target, derived)
        carried = _input_issues(db, instrument_id, tf, primary, target, length, start_ms, end_ms)
        record_issues(db, instrument_id, tf, target, revision_issues(r.revised_ts) + carried)
        inserted += r.inserted
        updated += r.updated
        unchanged += r.unchanged
        revised += r.revised_ts
        wrote = True
    if wrote:
        repo.upsert_from_bars(
            instrument_id,
            tf,
            target,
            volume_scope=source_cov.volume_scope,
            turnover_kind=source_cov.turnover_kind,
            derived_from=primary,
        )
    return MergeResult(inserted, updated, unchanged, revised)


def _derive_chunk(
    db: MarketDB,
    calendar: SessionCalendar,
    instrument_id: int,
    source: str,
    length: int,
    start_ms: int,
    end_ms: int,
) -> pa.Table:
    expected = calendar.expected_bar_opens("30m", start_ms, end_ms, "regular")
    if len(expected) == 0:
        return pa.table({n: pa.array([], BAR_SCHEMA.field(n).type) for n in BAR_SCHEMA.names})
    with db.cursor() as cur:
        actual = cur.sql(
            """SELECT ts, open, high, low, close, volume, turnover, trade_count, vwap
               FROM bars WHERE instrument_id = ? AND timeframe = '30m' AND source = ?
                 AND session = 'regular'
                 AND ts >= make_timestamp(?::BIGINT * 1000)::TIMESTAMPTZ
                 AND ts <= make_timestamp(?::BIGINT * 1000)::TIMESTAMPTZ""",
            params=[instrument_id, source, start_ms, end_ms],
        ).to_arrow_table()
        cur.register("_expected", pa.table({"ts": pa.array(expected, pa.int64())}))
        cur.register("_actual", actual)
        result = cur.sql(_AGGREGATE_SQL.format(length=length)).to_arrow_table()
    return result.cast(BAR_SCHEMA)


_INPUT_ISSUES_SQL = """
WITH bounds AS (
    SELECT make_timestamp($lo::BIGINT * 1000)::TIMESTAMPTZ AS lo,
           make_timestamp($hi::BIGINT * 1000)::TIMESTAMPTZ AS hi
), flagged AS (  -- regular 30m bars in the chunk that carry a non-gap issue
    SELECT DISTINCT s.ts, i.kind
    FROM bounds, bars s JOIN data_issues i
      ON i.instrument_id = s.instrument_id AND i.timeframe = s.timeframe
     AND i.source = s.source AND i.ts_start <= s.ts AND i.ts_end >= s.ts
    WHERE s.instrument_id = $iid AND s.timeframe = '30m' AND s.source = $source
      AND s.session = 'regular' AND s.ts >= bounds.lo AND s.ts <= bounds.hi
      AND i.kind <> 'gap' AND i.ts_end >= bounds.lo AND i.ts_start <= bounds.hi
)
SELECT DISTINCT epoch_ms(d.ts) AS ts, f.kind
FROM bounds, bars d JOIN flagged f
  ON f.ts >= d.ts AND f.ts < d.ts + INTERVAL ({length}) MINUTE
WHERE d.instrument_id = $iid AND d.timeframe = $tf AND d.source = $target
  AND d.ts >= bounds.lo AND d.ts <= bounds.hi
ORDER BY ts, f.kind
"""


def _input_issues(
    db: MarketDB,
    instrument_id: int,
    tf: str,
    source: str,
    target: str,
    length: int,
    start_ms: int,
    end_ms: int,
) -> list[Issue]:
    """Issues for the derived bars in [start_ms, end_ms] whose regular 30m inputs carry one.

    Gaps are left out: a bucket with a missing 30m bar is never derived.
    """
    with db.cursor() as cur:
        rows = cur.execute(
            _INPUT_ISSUES_SQL.format(length=int(length)),
            {"iid": instrument_id, "source": source, "tf": tf, "target": target,
             "lo": start_ms, "hi": end_ms},
        ).fetchall()  # fmt: skip
    return [Issue(kind, int(ts), int(ts), FLAGGED_INPUT) for ts, kind in rows]
