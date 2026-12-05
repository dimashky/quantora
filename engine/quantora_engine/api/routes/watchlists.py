"""Watchlists: named, ordered lists of instruments with last-close stats per item."""

import sqlite3
from typing import Annotated

import duckdb
import pyarrow as pa
from fastapi import APIRouter, Response
from pydantic import BaseModel, StringConstraints

from quantora_engine.api.deps import Ctx
from quantora_engine.context import EngineContext
from quantora_engine.core.errors import EngineError, NotFound, _FixedCodeError
from quantora_engine.data.instruments import Instrument

router = APIRouter(tags=["watchlists"])

# Plain `def` routes: FastAPI runs them in its threadpool, so the databases never block the loop.

Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80)]


class NameTaken(_FixedCodeError):
    status = 409
    default_code = "watchlists.name_taken"


class _Unprocessable(EngineError):
    status = 422


def _not_found() -> NotFound:
    return NotFound("That watchlist doesn't exist.", code="watchlists.not_found")


class WatchlistName(BaseModel):
    name: Name


class WatchlistMeta(BaseModel):
    id: int
    name: str
    sort: int


class WatchlistItem(BaseModel):
    instrument_id: int
    symbol: str
    name: str | None
    asset_class: str
    last_close: float | None
    change_pct: float | None
    last_bar_ts: int | None  # epoch milliseconds
    last_synced_at: int | None
    timeframe: str | None  # the dataset the stats come from; null without a primary dataset


class Watchlist(WatchlistMeta):
    items: list[WatchlistItem]


class Stats(BaseModel):
    last_close: float | None = None
    change_pct: float | None = None
    last_bar_ts: int | None = None
    last_synced_at: int | None = None
    timeframe: str | None = None


_DAY_MS = 86_400_000
_PERIOD_TFS = ("1D", "1W", "1M")

# Per instrument: its newest bar and the close it is compared with. Only the picked dataset's
# bars inside [lo, hi] are read, so the ordering never touches a whole dataset. "bar" mode
# (1D/1W/1M) compares with the previous bar; "day" mode (intraday) with the last bar of the
# latest earlier trading date, a New York date for equity/ETF and a UTC date for crypto.
_STATS_SQL = """
WITH w AS (
    SELECT p.iid, p.mode, b.ts, b.close,
           CASE WHEN p.utc THEN timezone('UTC', b.ts)::DATE
                ELSE timezone('America/New_York', b.ts)::DATE END AS d,
           row_number() OVER (PARTITION BY p.iid ORDER BY b.ts DESC) AS rn
    FROM bars b JOIN _picks p
      ON b.instrument_id = p.iid AND b.timeframe = p.tf AND b.source = p.src
    WHERE b.ts >= make_timestamp(p.lo * 1000)::TIMESTAMPTZ
      AND b.ts <= make_timestamp(p.hi * 1000)::TIMESTAMPTZ
      AND (NOT p.rth OR b.session IN ('regular', 'na'))
), latest AS (
    SELECT * FROM w WHERE rn = 1
), prev AS (
    SELECT w.iid, w.close FROM w JOIN latest l ON w.iid = l.iid
    WHERE (l.mode = 'bar' AND w.rn = 2) OR (l.mode = 'day' AND w.d < l.d)
    QUALIFY row_number() OVER (PARTITION BY w.iid ORDER BY w.ts DESC) = 1
)
SELECT l.iid, epoch_ms(l.ts), l.close, p.close
FROM latest l LEFT JOIN prev p ON p.iid = l.iid
"""


# Fallback for the instruments whose window held no earlier bar/date: the newest bar (<= hi),
# then ONE bounded lookup of the close before the boundary (the bar's own ts in "bar" mode, the
# start of its trading date in "day" mode: New York for equity/ETF, UTC for crypto). Each
# lateral is `ORDER BY ts DESC LIMIT 1`, so no dataset is ever read and sorted whole.
_FALLBACK_SQL = """
SELECT p.iid, epoch_ms(l.ts), l.close, pv.close
FROM _picks p
JOIN LATERAL (
    SELECT b.ts, b.close FROM bars b
    WHERE b.instrument_id = p.iid AND b.timeframe = p.tf AND b.source = p.src
      AND b.ts <= make_timestamp(p.hi * 1000)::TIMESTAMPTZ
      AND (NOT p.rth OR b.session IN ('regular', 'na'))
    ORDER BY b.ts DESC LIMIT 1
) l ON true
LEFT JOIN LATERAL (
    SELECT b.close FROM bars b
    WHERE b.instrument_id = p.iid AND b.timeframe = p.tf AND b.source = p.src
      AND b.ts < CASE WHEN p.mode = 'bar' THEN l.ts
                      WHEN p.utc THEN date_trunc('day', l.ts)
                      ELSE timezone('America/New_York',
                                    timezone('America/New_York', l.ts)::DATE::TIMESTAMP) END
      AND (NOT p.rth OR b.session IN ('regular', 'na'))
    ORDER BY b.ts DESC LIMIT 1
) pv ON true
"""


def _lookback_ms(tf: str) -> int:
    return (366 if tf in ("1W", "1M") else 14) * _DAY_MS


def _query_stats(
    cur: duckdb.DuckDBPyConnection,
    picks: list[tuple[int, str, str, int, int, bool, bool]],
    sql: str = _STATS_SQL,
) -> list[tuple[int, int, float, float | None]]:
    """picks: (instrument_id, tf, source, lo_ms, hi_ms, rth_only, utc_dates)."""
    table = pa.table(
        {
            "iid": pa.array([p[0] for p in picks], pa.int64()),
            "tf": pa.array([p[1] for p in picks], pa.string()),
            "src": pa.array([p[2] for p in picks], pa.string()),
            "lo": pa.array([p[3] for p in picks], pa.int64()),
            "hi": pa.array([p[4] for p in picks], pa.int64()),
            "rth": pa.array([p[5] for p in picks], pa.bool_()),
            "utc": pa.array([p[6] for p in picks], pa.bool_()),
            "mode": pa.array(["bar" if p[1] in _PERIOD_TFS else "day" for p in picks], pa.string()),
        }
    )
    cur.register("_picks", table)
    try:
        return [(int(r[0]), int(r[1]), r[2], r[3]) for r in cur.execute(sql).fetchall()]
    finally:
        cur.unregister("_picks")


def _stats(
    ctx: EngineContext, instruments: dict[int, Instrument], instrument_ids: list[int]
) -> dict[int, Stats]:
    """Last close and day change for many instruments in at most three queries.

    The dataset is the primary 1D one; without it, the primary dataset whose coverage ends
    latest. last_synced_at is the newest sync over all the instrument's coverage rows.
    change_pct compares the last close with the close of the last bar of the previous trading
    date (New York date for equity/ETF regular-hours bars, UTC date for crypto); on 1D/1W/1M
    it is the previous bar. It is null when no earlier date/bar is found.

    Bars are read only in a window ending at the dataset's coverage end (14 days; a year for
    1W/1M). The few instruments whose window holds no earlier date get one more query, built
    from two `ORDER BY ts DESC LIMIT 1` lookups per instrument.
    """
    if not instrument_ids:
        return {}
    with ctx.market_db.cursor() as cur:
        cov = cur.execute(
            """SELECT instrument_id, timeframe, source, is_primary, epoch_ms(end_ts),
                      epoch_ms(last_synced_at)
               FROM coverage WHERE instrument_id IN (SELECT unnest(?::BIGINT[]))""",
            [instrument_ids],
        ).fetchall()
        chosen: dict[int, tuple[str, str, int]] = {}  # id -> (tf, source, end_ts)
        synced: dict[int, int] = {}
        for iid, tf, source, primary, end_ts, last_sync in cov:
            if last_sync is not None:
                synced[iid] = max(synced.get(iid, last_sync), last_sync)
            if not primary or end_ts is None:
                continue
            end = int(end_ts)
            current = chosen.get(iid)
            if current is None or tf == "1D" or (current[0] != "1D" and end > current[2]):
                chosen[iid] = (tf, source, end)
        out = {iid: Stats(last_synced_at=synced.get(iid)) for iid in instrument_ids}

        def pick(iid: int, bounded: bool) -> tuple[int, str, str, int, int, bool, bool]:
            tf, source, end = chosen[iid]
            crypto = instruments[iid].asset_class == "crypto"
            lo = end - _lookback_ms(tf) if bounded else 0  # the fallback query ignores lo
            return (iid, tf, source, lo, end, not crypto and tf not in _PERIOD_TFS, crypto)

        results: dict[int, tuple[int, float, float | None]] = {}
        if chosen:
            for iid, ts, close, prev in _query_stats(cur, [pick(i, True) for i in chosen]):
                results[iid] = (ts, close, prev)
            retry = [i for i in chosen if i not in results or results[i][2] is None]
            if retry:
                picks = [pick(i, False) for i in retry]
                for iid, ts, close, prev in _query_stats(cur, picks, _FALLBACK_SQL):
                    results[iid] = (ts, close, prev)
    for iid, (ts, close, prev) in results.items():
        change = None if prev is None or prev == 0 else (close / prev - 1) * 100
        out[iid] = Stats(
            last_close=close,
            change_pct=change,
            last_bar_ts=ts,
            last_synced_at=synced.get(iid),
            timeframe=chosen[iid][0],
        )
    return out


@router.get("/watchlists")
def list_watchlists(ctx: Ctx) -> list[Watchlist]:
    lists = ctx.app_db.execute("SELECT id, name, sort FROM watchlists ORDER BY sort, id")
    items = ctx.app_db.execute(
        "SELECT watchlist_id, instrument_id FROM watchlist_items ORDER BY sort, instrument_id"
    )
    instruments = {i.id: i for i in ctx.instruments.list()}  # dangling ids are skipped below
    stats = _stats(
        ctx, instruments, sorted({r["instrument_id"] for r in items} & instruments.keys())
    )
    by_list: dict[int, list[WatchlistItem]] = {r["id"]: [] for r in lists}
    for r in items:
        inst = instruments.get(r["instrument_id"])
        if inst is None or r["watchlist_id"] not in by_list:
            continue
        s = stats[inst.id]
        by_list[r["watchlist_id"]].append(
            WatchlistItem(
                instrument_id=inst.id,
                symbol=inst.symbol,
                name=inst.name,
                asset_class=inst.asset_class,
                last_close=s.last_close,
                change_pct=s.change_pct,
                last_bar_ts=s.last_bar_ts,
                last_synced_at=s.last_synced_at,
                timeframe=s.timeframe,
            )  # fmt: skip
        )
    return [
        Watchlist(id=r["id"], name=r["name"], sort=r["sort"], items=by_list[r["id"]]) for r in lists
    ]


@router.post("/watchlists", status_code=201)
def create_watchlist(body: WatchlistName, ctx: Ctx) -> WatchlistMeta:
    try:
        with ctx.app_db.tx() as conn:
            sort = conn.execute("SELECT coalesce(max(sort), -1) + 1 FROM watchlists").fetchone()[0]
            cur = conn.execute(
                "INSERT INTO watchlists (name, sort) VALUES (?, ?)", (body.name, sort)
            )
            new_id = int(cur.lastrowid or 0)
    except sqlite3.IntegrityError:
        raise _name_taken(body.name) from None
    return WatchlistMeta(id=new_id, name=body.name, sort=sort)


def _name_taken(name: str) -> NameTaken:
    return NameTaken(f'You already have a watchlist called "{name}".', "Pick a different name.")


@router.patch("/watchlists/{watchlist_id}")
def rename_watchlist(watchlist_id: int, body: WatchlistName, ctx: Ctx) -> WatchlistMeta:
    try:
        with ctx.app_db.tx() as conn:
            cur = conn.execute(
                "UPDATE watchlists SET name = ? WHERE id = ?", (body.name, watchlist_id)
            )
            if cur.rowcount == 0:
                raise _not_found()
            sort = conn.execute("SELECT sort FROM watchlists WHERE id = ?", (watchlist_id,))
            sort_value = int(sort.fetchone()[0])
    except sqlite3.IntegrityError:
        raise _name_taken(body.name) from None
    return WatchlistMeta(id=watchlist_id, name=body.name, sort=sort_value)


@router.delete("/watchlists/{watchlist_id}")
def delete_watchlist(watchlist_id: int, ctx: Ctx) -> dict[str, int]:
    with ctx.app_db.tx() as conn:
        conn.execute("DELETE FROM watchlist_items WHERE watchlist_id = ?", (watchlist_id,))
        if conn.execute("DELETE FROM watchlists WHERE id = ?", (watchlist_id,)).rowcount == 0:
            raise _not_found()
    return {"deleted": watchlist_id}


@router.put("/watchlists/order")
def reorder_watchlists(ids: list[int], ctx: Ctx) -> Response:
    with ctx.app_db.tx() as conn:
        existing = {r[0] for r in conn.execute("SELECT id FROM watchlists")}
        if len(ids) != len(set(ids)) or set(ids) != existing:
            raise _Unprocessable(
                "watchlists.bad_order",
                "The new order must list every watchlist exactly once.",
                "Reload your watchlists and try again.",
            )
        conn.executemany("UPDATE watchlists SET sort = ? WHERE id = ?", list(enumerate(ids)))
    return Response(status_code=204)


@router.put("/watchlists/{watchlist_id}/items")
def set_items(watchlist_id: int, ids: list[int], ctx: Ctx) -> Response:
    if len(ids) != len(set(ids)):
        raise _Unprocessable(
            "watchlists.duplicate_items",
            "An instrument can only appear once in a watchlist.",
            "Remove the repeated instrument and try again.",
        )
    known = {i.id for i in ctx.instruments.list()}
    if missing := [i for i in ids if i not in known]:
        raise NotFound(
            f"Instrument {missing[0]} isn't in your library.",
            hint="Add it to your library first.",
            code="watchlists.unknown_instrument",
        )
    with ctx.app_db.tx() as conn:
        if (
            conn.execute("SELECT 1 FROM watchlists WHERE id = ?", (watchlist_id,)).fetchone()
            is None
        ):
            raise _not_found()
        conn.execute("DELETE FROM watchlist_items WHERE watchlist_id = ?", (watchlist_id,))
        conn.executemany(
            "INSERT INTO watchlist_items (watchlist_id, instrument_id, sort) VALUES (?, ?, ?)",
            [(watchlist_id, iid, n) for n, iid in enumerate(ids)],
        )
    return Response(status_code=204)
