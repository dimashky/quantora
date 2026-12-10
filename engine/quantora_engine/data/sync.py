"""Provider sync (incremental, resumable, memory-bounded) and the symbol-list refresh.

A `sync_bars` task fills one dataset, (instrument, timeframe, provider), page by page:
each page is validated (with the previous page's tail), merged, its issues recorded and
the coverage updated, then a checkpoint saves where the next page starts. Only one page is
held at a time, and the page size follows the lease's `batch_rows`, so it shrinks under
memory pressure. A resumed task continues from its checkpoint.

Newest first: a dataset's first sync walks back from now in windows of
`BACKFILL_WINDOW_BARS` bars (each fetched forward, page by page), down to the requested
start or the provider's earliest date, so the latest bars arrive first. It stops early
once a month of empty windows lies below the oldest bar found; until a bar is found, each
empty window doubles the next, so a long empty stretch costs few requests. Until the walk
ends, the coverage row keeps a `history_floor_ts`. A later sync first catches up forward from the
stored end minus an overlap window (so revisions of recent bars are seen and logged as
`revised` issues), then continues an unfinished walk from the oldest stored bar. The
follow syncs the app runs for the open chart only catch up. After each window, the first
bars above it are validated again with the window's tail, so checks that need the older
bars (an outlier at the edge) still run.

`data.updated` is published while a sync runs, at most every `PUBLISH_EVERY_S`, for the
changed range since the last one. Equity 1h/4h are never fetched: 30m bars are synced
and the regular-hours 1h/4h bars derived from them. Equity syncs also store the
provider's splits for the range.

Stops the user can fix end the task `interrupted` (resumable): offline mode, a dropped
connection, an unavailable or rate-limited provider. Other provider errors fail it and are
recorded on the dataset's coverage (`last_error`).

DuckDB work, the session calendar, validation and derivation run in worker threads.
"""

import asyncio
import dataclasses
import logging
import time
from collections.abc import Callable
from contextlib import aclosing
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from typing import TYPE_CHECKING, Any

import pyarrow as pa
import pyarrow.compute as pc

from quantora_engine.core.errors import EngineError, NotFound, ProviderError
from quantora_engine.data.bars import merge_bars, read_bars, require_instrument
from quantora_engine.data.calendar import NY, SessionCalendar
from quantora_engine.data.derive import derive_rth
from quantora_engine.data.providers.base import TF_MS, CorporateAction, Provider
from quantora_engine.data.quality import record_issues, revision_issues, validate_bars
from quantora_engine.data.symbols import SymbolRef
from quantora_engine.net.gateway import BlockedByNetworkMode, NetworkMode
from quantora_engine.resources.manager import Priority, ResourceEstimate
from quantora_engine.tasks.model import TaskInterrupted
from quantora_engine.tasks.queue import CHECKPOINT_PARAM, TaskContext, TaskHandler

if TYPE_CHECKING:
    from quantora_engine.context import EngineContext

log = logging.getLogger(__name__)

SYNC_TASK = "sync_bars"
REFRESH_TASK = "refresh_symbol_universe"
OVERLAP = {"intraday_bars": 3, "daily_sessions": 5}
LONG_OVERLAP_BARS = 2  # 1W and 1M
SYNC_ESTIMATE = ResourceEstimate(300, "io", "background")
REFRESH_ESTIMATE = ResourceEstimate(150, "io", "maintenance")
OFFLINE_NOTE = "Stopped: offline mode"
SPLITS_UNAVAILABLE = "splits_unavailable"
TIMEFRAMES = tuple(TF_MS)
TAIL_ROWS = 128  # closes carried to the next page (the outlier check needs 101)
BACKFILL_WINDOW_BARS = 1_000  # bars per window of the walk back (a Binance klines page)
BACKFILL_EMPTY_STOP_MS = 30 * 86_400_000  # empty history below the oldest bar: done
PUBLISH_EVERY_S = 1.0  # data.updated at most this often while a sync runs

_DAY_MS = 86_400_000
_INTRADAY = frozenset({"1m", "5m", "15m", "30m", "1h", "4h"})
_EQUITY = frozenset({"equity", "etf"})
_DERIVED = frozenset({"1h", "4h"})
_RESUMABLE = frozenset({"provider.network_error", "provider.unavailable", "provider.rate_limited"})


def _error(code: str, message: str, hint: str | None = None, status: int = 422) -> EngineError:
    exc = EngineError(code, message, hint)
    exc.status = status
    return exc


def _now_ms() -> int:
    return int(time.time() * 1000)


def _ny_midnight_ms(day: date) -> int:
    return int(datetime(day.year, day.month, day.day, tzinfo=NY).timestamp() * 1000)


def _ny_date(ts_ms: int) -> date:
    return datetime.fromtimestamp(ts_ms / 1000, NY).date()


def _utc_midnight_ms(day: date) -> int:
    return int(datetime(day.year, day.month, day.day, tzinfo=UTC).timestamp() * 1000)


# -- what to sync ---------------------------------------------------------------


@dataclass(frozen=True)
class SyncPlan:
    instrument_id: int
    asset_class: str
    ref: SymbolRef
    provider: Provider
    tf: str  # what was asked for
    fetch_tf: str  # what is fetched: 30m for equity 1h/4h, else `tf`

    @property
    def source(self) -> str:
        return self.provider.id

    @property
    def is_equity(self) -> bool:
        return self.asset_class in _EQUITY

    @property
    def derives(self) -> bool:
        return self.fetch_tf != self.tf


def check_timeframe(tf: str) -> None:
    if tf not in TF_MS:
        raise _error(
            "sync.bad_timeframe",
            f"'{tf}' isn't a timeframe Quantora knows.",
            hint=f"Use one of: {', '.join(TIMEFRAMES)}.",
        )


def get_provider(ectx: "EngineContext", provider_id: str, symbol: str | None = None) -> Provider:
    provider = ectx.providers.get(provider_id)
    if provider is None:
        what = f"{symbol} comes from {provider_id}" if symbol else f"'{provider_id}' is a source"
        raise _error(
            "sync.no_provider",
            f"Quantora can't sync this: {what}, which it has no connection to.",
            hint="Import the data from a file instead.",
        )
    return provider


def resolve(ectx: "EngineContext", instrument_id: int, tf: str) -> SyncPlan:
    """What a sync of (instrument, tf) fetches, and from where. Blocking (DuckDB)."""
    check_timeframe(tf)
    inst = ectx.instruments.get(instrument_id)  # NotFound for an unknown id
    provider = get_provider(ectx, inst.provider, inst.symbol)
    ref = SymbolRef.model_validate(inst.model_dump(include=set(SymbolRef.model_fields)))
    is_equity = inst.asset_class in _EQUITY
    return SyncPlan(
        instrument_id=inst.id,
        asset_class=inst.asset_class,
        ref=ref,
        provider=provider,
        tf=tf,
        fetch_tf="30m" if is_equity and tf in _DERIVED else tf,
    )


def overlap_start(end_ts: int, tf: str, asset_class: str) -> int:
    """Where an incremental sync starts so that it re-fetches the newest stored bars.

    Intraday: the last 3 bars. 1D: the last 5 sessions (the exchange calendar for equities,
    calendar days for crypto). 1W/1M: the last 2 bars, with a day's slack for DST and
    month lengths. Blocking for equity 1D (the calendar may still be building).
    """
    if tf in _INTRADAY:
        return end_ts - (OVERLAP["intraday_bars"] - 1) * TF_MS[tf]
    if tf == "1D":
        n = OVERLAP["daily_sessions"]
        if asset_class not in _EQUITY:
            return end_ts - (n - 1) * _DAY_MS
        return _sessions_back(end_ts, n)
    if tf == "1W":
        return end_ts - ((LONG_OVERLAP_BARS - 1) * 7 + 1) * _DAY_MS
    if tf == "1M":
        return end_ts - ((LONG_OVERLAP_BARS - 1) * 31 + 1) * _DAY_MS
    raise ValueError(f"Unknown timeframe {tf!r}")


def _sessions_back(end_ts: int, n: int) -> int:
    """NY midnight of the n-th session counted back from the date of `end_ts` (inclusive)."""
    calendar = SessionCalendar.get()
    day = _ny_date(end_ts)
    found = 0
    for _ in range(n * 7 + 14):  # bounded, even outside the calendar's years
        if calendar.is_session_day(day):
            found += 1
            if found == n:
                break
        day -= timedelta(days=1)
    return _ny_midnight_ms(day)


def _initial_state(
    ectx: "EngineContext", plan: SyncPlan, params: dict[str, Any], end_ms: int
) -> dict[str, Any]:
    """What a fresh run does. A stored dataset: catch up from its end minus the overlap,
    then (unless following) walk on back from its oldest bar if older history is pending.
    A new one: walk back from `end_ms` to the requested start, else the earliest date.
    Blocking (DuckDB, and the calendar for equity 1D)."""
    iid, tf, source = plan.instrument_id, plan.fetch_tf, plan.source
    for c in ectx.coverage.get(iid):
        if (c.timeframe, c.source) == (tf, source) and c.end_ts is not None:
            state = _fresh_state(overlap_start(c.end_ts, tf, plan.asset_class))
            floor = None if params.get("follow") else ectx.coverage.history_floor(iid, tf, source)
            if floor is not None and c.start_ts is not None:
                _start_walk(state, c.start_ts, floor, found=True, saved=True)
            return state
    start_ms = params.get("start_ms")
    floor = (
        int(start_ms)
        if start_ms is not None
        else _utc_midnight_ms(plan.provider.capabilities().earliest)
    )
    state = _fresh_state(end_ms)
    state["next_start_ms"] = None  # nothing stored, so nothing to catch up
    _start_walk(state, end_ms, floor, found=False, saved=False)
    return state


def _start_walk(state: dict[str, Any], to_ms: int, floor: int, *, found: bool, saved: bool) -> None:
    state.update(
        back_to_ms=to_ms,  # the walk goes on below this (exclusive)
        back_from_ms=None,  # the open window's start, None between windows
        back_next_ms=None,  # where the open window's next page starts
        back_rows=0,  # rows the open window has stored
        floor_ms=floor,
        found_back=found,  # a bar was found (so empty windows below it count)
        empty_ms=0,  # empty history walked below the oldest bar found
        unfound=0,  # empty windows before any bar was found (each doubles the next)
        floor_saved=saved,  # the coverage row holds the floor
    )


# -- storing pages ----------------------------------------------------------------


def _ms_column(table: pa.Table) -> pa.ChunkedArray:
    return table.column("ts").cast(pa.timestamp("ms", tz="UTC")).cast(pa.int64())


def _load_tail(ectx: "EngineContext", plan: SyncPlan, before_ms: int) -> pa.Table | None:
    """The stored bars just before `before_ms` (ts, close), for checks across the edge."""
    with ectx.market_db.cursor() as cur:
        tail = cur.sql(
            "SELECT ts, close FROM (SELECT ts, close FROM bars WHERE instrument_id = ? "
            "AND timeframe = ? AND source = ? "
            "AND ts < make_timestamp(?::BIGINT * 1000)::TIMESTAMPTZ "
            f"ORDER BY ts DESC LIMIT {TAIL_ROWS}) ORDER BY ts",
            params=[plan.instrument_id, plan.fetch_tf, plan.source, before_ms],
        ).to_arrow_table()
    return _tail_of(tail) if tail.num_rows else None


def _tail_of(table: pa.Table) -> pa.Table:
    ts = table.column("ts").cast(pa.timestamp("ms", tz="UTC"))
    out = pa.table({"ts": ts, "close": table.column("close").cast(pa.float64())})
    return out.slice(max(0, out.num_rows - TAIL_ROWS))


@dataclass(frozen=True)
class _Stored:
    inserted: int
    updated: int
    unchanged: int
    revised: int
    issues: int
    first_ts: int
    last_ts: int
    tail: pa.Table


def _store_page(
    ectx: "EngineContext",
    plan: SyncPlan,
    page: pa.Table,
    tail: pa.Table | None,
    floor_ms: int | None = None,
) -> _Stored:
    """Validate, merge, record issues (and revisions), update coverage (and its history
    floor, when one is given). Blocking."""
    db = ectx.market_db
    iid, tf, source = plan.instrument_id, plan.fetch_tf, plan.source
    issues = validate_bars(
        page,
        tf=tf,
        asset_class=plan.asset_class,
        calendar=SessionCalendar.get() if plan.is_equity else None,
        prev_tail=tail,
    )
    merged = merge_bars(db, iid, tf, source, page)
    recorded = record_issues(db, iid, tf, source, issues + revision_issues(merged.revised_ts))
    caps = plan.provider.capabilities()
    ectx.coverage.upsert_from_bars(
        iid,
        tf,
        source,
        volume_scope=caps.volume_scope,
        turnover_kind="measured" if caps.has_turnover else "none",
        history_floor_ms=floor_ms,
    )
    ms = _ms_column(page)
    edge = page.select(["ts", "close"])
    new_tail = _tail_of(pa.concat_tables([tail, _tail_of(edge)]) if tail is not None else edge)
    return _Stored(
        inserted=merged.inserted,
        updated=merged.updated,
        unchanged=merged.unchanged,
        revised=len(merged.revised_ts),
        issues=recorded,
        first_ts=int(pc.min(ms).as_py()),
        last_ts=int(pc.max(ms).as_py()),
        tail=new_tail,
    )


def _store_actions(ectx: "EngineContext", plan: SyncPlan, actions: list[CorporateAction]) -> None:
    rows = [[plan.instrument_id, a.ex_date, a.kind, a.ratio, a.cash, plan.source] for a in actions]
    if not rows:
        return

    def work(conn: Any) -> None:
        require_instrument(conn, plan.instrument_id)
        conn.executemany(
            "INSERT INTO corporate_actions (instrument_id, ex_date, kind, ratio, cash, source) "
            "VALUES (?, ?, ?, ?, ?, ?) ON CONFLICT (instrument_id, ex_date, kind, source) "
            "DO UPDATE SET ratio = excluded.ratio, cash = excluded.cash",
            rows,
        )

    ectx.market_db.write(work)


def _has_coverage(ectx: "EngineContext", iid: int, tf: str, source: str) -> bool:
    return any((c.timeframe, c.source) == (tf, source) for c in ectx.coverage.get(iid))


def _set_splits_note(ectx: "EngineContext", plan: SyncPlan, available: bool) -> None:
    for c in ectx.coverage.get(plan.instrument_id):
        if (c.timeframe, c.source) != (plan.fetch_tf, plan.source):
            continue
        if not available and c.notes != SPLITS_UNAVAILABLE:
            ectx.coverage.set_notes(plan.instrument_id, c.timeframe, c.source, SPLITS_UNAVAILABLE)
        elif available and c.notes == SPLITS_UNAVAILABLE:
            ectx.coverage.set_notes(plan.instrument_id, c.timeframe, c.source, None)


def _mark_synced(
    ectx: "EngineContext", iid: int, tf: str, source: str, checked_through: int | None = None
) -> bool:
    if not _has_coverage(ectx, iid, tf, source):
        return False
    ectx.coverage.mark_synced(iid, tf, source, checked_through=checked_through)
    return True


def _record_error(ectx: "EngineContext", plan: SyncPlan, code: str, message: str) -> None:
    try:
        ectx.coverage.mark_error(plan.instrument_id, plan.fetch_tf, plan.source, code, message)
    except NotFound:
        pass  # nothing stored yet for this dataset


def _check_edge(ectx: "EngineContext", plan: SyncPlan, edge_ms: int) -> None:
    """A window was stored just below `edge_ms`: validate the first bars from `edge_ms` on
    again, with the window's tail, and record what only the older bars show. Blocking."""
    iid, tf, source = plan.instrument_id, plan.fetch_tf, plan.source
    head = read_bars(ectx.market_db, iid, tf, source, after=edge_ms - 1, limit=TAIL_ROWS)
    tail = _load_tail(ectx, plan, edge_ms)
    if head.num_rows == 0 or tail is None:
        return
    issues = validate_bars(
        head,
        tf=tf,
        asset_class=plan.asset_class,
        calendar=SessionCalendar.get() if plan.is_equity else None,
        prev_tail=tail,
    )
    record_issues(ectx.market_db, iid, tf, source, issues)  # the known ones are skipped


def _clear_floor(ectx: "EngineContext", plan: SyncPlan) -> None:
    try:
        ectx.coverage.set_history_floor(plan.instrument_id, plan.fetch_tf, plan.source, None)
    except NotFound:
        pass  # the walk found nothing to store


@dataclass(frozen=True)
class _Derived:
    source: str | None  # the derived dataset, if it exists
    changed: bool
    start_ts: int | None  # the range rebuilt (epoch ms)
    end_ts: int | None


def _derive_since(ectx: "EngineContext", plan: SyncPlan, target: str, sync_from: int) -> int | None:
    """Where to rebuild from: the 30m sync start or one session before the derived end,
    whichever is earlier, so 30m bars synced by other tasks are never left underived. None
    (everything) when the derived dataset doesn't exist yet."""
    for c in ectx.coverage.get(plan.instrument_id):
        if (c.timeframe, c.source) == (plan.tf, target) and c.end_ts is not None:
            return min(sync_from, _sessions_back(c.end_ts, 2))
    return None


def _derive(ectx: "EngineContext", plan: SyncPlan, sync_from: int) -> _Derived:
    """Derive the equity 1h/4h bars from the primary 30m dataset. Blocking."""
    iid = plan.instrument_id
    primary = ectx.coverage.primary_source(iid, "30m")
    if primary is None:
        return _Derived(None, False, None, None)
    target = f"derived:{primary}-30m"
    since = _derive_since(ectx, plan, target, sync_from)
    merged = derive_rth(ectx.market_db, iid, plan.tf, since_ms=since)  # type: ignore[arg-type]
    if not _mark_synced(ectx, iid, plan.tf, target):
        return _Derived(None, False, None, None)
    covs = ectx.coverage.get(iid)
    c = next((c for c in covs if (c.timeframe, c.source) == (plan.tf, target)), None)
    if c is None:  # deleted meanwhile
        return _Derived(None, False, None, None)
    start = c.start_ts if since is None else _ny_midnight_ms(_ny_date(since))  # derive floors
    if c.start_ts is not None and start is not None:
        start = max(start, c.start_ts)
    return _Derived(target, merged.inserted + merged.updated > 0, start, c.end_ts)


# -- the sync task ------------------------------------------------------------------


def _ensure_online(ectx: "EngineContext") -> None:
    if NetworkMode(ectx.settings_cache.network_mode) is NetworkMode.OFFLINE:
        raise BlockedByNetworkMode()


def _stopped_note(exc: ProviderError) -> str:
    return f"Stopped: {exc.message}" + (f" {exc.hint}" if exc.hint else "")


def _fresh_state(from_ms: int) -> dict[str, Any]:
    return {
        "from_ms": from_ms,
        "next_start_ms": from_ms,
        "first_ts": None,
        "last_ts": None,
        "inserted": 0,
        "updated": 0,
        "unchanged": 0,
        "revised": 0,
        "issues": 0,
        "back_to_ms": None,  # no walk back (see _start_walk)
        "floor_ms": None,
    }


def _add_stored(state: dict[str, Any], stored: _Stored) -> None:
    for key in ("inserted", "updated", "unchanged", "revised", "issues"):
        state[key] += getattr(stored, key)
    first, last = state["first_ts"], state["last_ts"]
    state["first_ts"] = stored.first_ts if first is None else min(first, stored.first_ts)
    state["last_ts"] = stored.last_ts if last is None else max(last, stored.last_ts)


async def _fetch_range(
    ectx: "EngineContext",
    tc: TaskContext,
    plan: SyncPlan,
    state: dict[str, Any],
    run: "_Run",
    cursor: str,
    end_ms: int,
    fraction: Callable[[int], float],
) -> None:
    """Fetch and store pages from `state[cursor]` up to `end_ms`, until the range is done.
    In a window of the walk back, the first page stored also saves the history floor."""
    walking = cursor == "back_next_ms"
    tail = await asyncio.to_thread(_load_tail, ectx, plan, state[cursor])
    while state[cursor] is not None:
        _ensure_online(ectx)
        limit = tc.lease.batch_rows
        pages = plan.provider.fetch_bars(
            plan.ref, plan.fetch_tf, state[cursor], end_ms, page_limit=limit
        )
        resized = False
        async with aclosing(pages):  # type: ignore[type-var]
            async for page in pages:
                if page.table.num_rows:
                    floor = state["floor_ms"] if walking and not state["floor_saved"] else None
                    stored = await asyncio.to_thread(
                        _store_page, ectx, plan, page.table, tail, floor
                    )
                    tail = stored.tail
                    _add_stored(state, stored)
                    if walking:
                        state["back_rows"] += page.table.num_rows
                        state["floor_saved"] = True
                    if stored.inserted + stored.updated > 0:
                        run.announcer.add(stored.first_ts, stored.last_ts)
                state[cursor] = page.next_start_ms
                del page  # never hold more than one page
                await tc.checkpoint(state)
                covered = end_ms if state[cursor] is None else state[cursor]
                done = state["inserted"] + state["updated"] + state["unchanged"]
                tc.progress(fraction(covered), f"{done:,} bars fetched")
                _ensure_online(ectx)  # a switch to offline stops within one page
                if state[cursor] is not None and tc.lease.batch_rows != limit:
                    resized = True  # memory pressure changed: ask with the new page size
                    break
        if not resized:
            state[cursor] = None  # the provider has nothing more in the range


def _fixed(value: float) -> Callable[[int], float]:
    """Progress that stays at `value` whatever the range has covered."""
    return lambda _covered: value


def _window_ms(plan: SyncPlan) -> int:
    """How far one window of the walk back reaches: BACKFILL_WINDOW_BARS bars of calendar
    time, doubled for equities (sessions and weekends leave much of it empty)."""
    return BACKFILL_WINDOW_BARS * (2 if plan.is_equity else 1) * TF_MS[plan.fetch_tf]


async def _walk_back(
    ectx: "EngineContext",
    tc: TaskContext,
    plan: SyncPlan,
    state: dict[str, Any],
    run: "_Run",
    end_ms: int,
) -> None:
    """Fetch older history window by window, newest first, from `state["back_to_ms"]`
    down to the floor; then clear the dataset's floor."""
    floor = state["floor_ms"]
    span = max(1, end_ms - floor)
    while state["back_to_ms"] is not None:
        if state["back_from_ms"] is None:  # open the next window
            to_ms = state["back_to_ms"]
            if to_ms <= floor or state["empty_ms"] >= BACKFILL_EMPTY_STOP_MS:
                state["back_to_ms"] = None
                break
            # Until a bar is found, each empty window doubles the next one, so a long
            # empty stretch (a delisted symbol) takes a few requests, not one per window.
            width = _window_ms(plan) * 2 ** state.get("unfound", 0)
            state["back_from_ms"] = max(floor, to_ms - width)
            state["back_next_ms"] = state["back_from_ms"]
            state["back_rows"] = 0
        lo, hi = state["back_from_ms"], state["back_to_ms"]
        walked = (end_ms - lo) / span
        await _fetch_range(ectx, tc, plan, state, run, "back_next_ms", hi, _fixed(walked))
        if state["back_rows"]:
            await asyncio.to_thread(_check_edge, ectx, plan, hi)
            state["found_back"], state["empty_ms"], state["unfound"] = True, 0, 0
        elif state["found_back"]:
            state["empty_ms"] += hi - lo
        else:
            state["unfound"] = state.get("unfound", 0) + 1
        state["back_to_ms"], state["back_from_ms"] = lo, None
        await tc.checkpoint(state)
    await asyncio.to_thread(_clear_floor, ectx, plan)
    state["floor_ms"] = None


async def _sync_splits(ectx: "EngineContext", plan: SyncPlan, from_ms: int, end_ms: int) -> None:
    """Store the provider's splits for the range; note it on the dataset if it has none."""
    try:
        actions = await plan.provider.fetch_corporate_actions(
            plan.ref, _ny_date(from_ms), _ny_date(end_ms)
        )
    except ProviderError as exc:
        if exc.code != "provider.splits_unavailable":
            raise
        await asyncio.to_thread(_set_splits_note, ectx, plan, False)
        return
    await asyncio.to_thread(_store_actions, ectx, plan, actions)
    await asyncio.to_thread(_set_splits_note, ectx, plan, True)


def _publish_updated(
    ectx: "EngineContext", iid: int, tf: str, source: str, start_ts: int, end_ts: int
) -> None:
    ectx.bus.publish(
        "data.updated",
        {"instrument_id": iid, "tf": tf, "source": source, "start_ts": start_ts, "end_ts": end_ts},
    )


class _Announcer:
    """`data.updated` for the fetched dataset while a sync runs: the changed range, at most
    every PUBLISH_EVERY_S. `flush` publishes what is left (at the end, or on a stop)."""

    def __init__(self, ectx: "EngineContext", plan: SyncPlan) -> None:
        self._ectx, self._plan = ectx, plan
        self._span: tuple[int, int] | None = None
        self._last = time.monotonic()

    def add(self, start_ts: int, end_ts: int) -> None:
        span = self._span
        self._span = (
            (start_ts, end_ts) if span is None else (min(span[0], start_ts), max(span[1], end_ts))
        )
        if time.monotonic() - self._last >= PUBLISH_EVERY_S:
            self.flush()

    def flush(self) -> None:
        if self._span is None:
            return
        plan = self._plan
        _publish_updated(self._ectx, plan.instrument_id, plan.fetch_tf, plan.source, *self._span)
        self._span, self._last = None, time.monotonic()


class _Run:
    """One sync run: what it has stored is announced, even when it stops."""

    def __init__(self, ectx: "EngineContext", plan: SyncPlan) -> None:
        self.announcer = _Announcer(ectx, plan)


def _equity_follow_due(ectx: "EngineContext", plan: SyncPlan, now: int) -> bool:
    delay = plan.provider.capabilities().delay_ms
    horizon = now - delay
    calendar = SessionCalendar.get()
    if calendar.session_of(horizon) != "closed":
        return True
    dataset = next(
        (
            c
            for c in ectx.coverage.get(plan.instrument_id)
            if c.timeframe == plan.fetch_tf and c.source == plan.source
        ),
        None,
    )
    if dataset is None or dataset.end_ts is None:
        return True
    # A follow still fetches the final bar when its delay expires after the session ends.
    checked = ectx.coverage.checked_through(plan.instrument_id, plan.fetch_tf, plan.source)
    latest = dataset.end_ts + TF_MS[plan.fetch_tf]
    return calendar.had_bar_close(plan.fetch_tf, max(latest, checked or latest), horizon)


async def _sync(
    ectx: "EngineContext", tc: TaskContext, plan: SyncPlan, params: dict[str, Any], run: _Run
) -> None:
    _ensure_online(ectx)
    end_ms = _now_ms()
    checkpoint = params.get(CHECKPOINT_PARAM)
    if (
        params.get("follow")
        and not checkpoint
        and plan.provider.id == "alpaca"
        and plan.fetch_tf in _INTRADAY
        and not await asyncio.to_thread(_equity_follow_due, ectx, plan, end_ms)
    ):
        tc.set_result(
            {
                "source": plan.source,
                "tf": plan.fetch_tf,
                "inserted": 0,
                "updated": 0,
                "unchanged": 0,
                "revised": 0,
                "issues": 0,
                "start_ts": None,
                "end_ts": None,
            }
        )
        return
    if checkpoint:
        state = {"back_to_ms": None, "floor_ms": None, **checkpoint}  # older ones never walk
    else:
        state = await asyncio.to_thread(_initial_state, ectx, plan, params, end_ms)
    checked_through = None
    if state["next_start_ms"] is not None:
        span = max(1, end_ms - state["from_ms"])
        await _fetch_range(
            ectx,
            tc,
            plan,
            state,
            run,
            "next_start_ms",
            end_ms,
            lambda covered: (covered - state["from_ms"]) / span,
        )
        if plan.provider.id == "alpaca" and plan.fetch_tf in _INTRADAY:
            checked_through = end_ms - plan.provider.capabilities().delay_ms
        await tc.checkpoint(state)  # every page is in: a resume goes on from here
    if state["back_to_ms"] is not None:
        await _walk_back(ectx, tc, plan, state, run, end_ms)
    elif state["floor_ms"] is not None:  # the walk ended before a stop: tidy up
        await asyncio.to_thread(_clear_floor, ectx, plan)
    low = (
        state["from_ms"] if state["first_ts"] is None else min(state["from_ms"], state["first_ts"])
    )
    if plan.is_equity:
        await _sync_splits(ectx, plan, low, end_ms)
    iid = plan.instrument_id
    await asyncio.to_thread(_mark_synced, ectx, iid, plan.fetch_tf, plan.source, checked_through)
    result: dict[str, Any] = {
        "source": plan.source,
        "tf": plan.fetch_tf,
        **{k: state[k] for k in ("inserted", "updated", "unchanged", "revised", "issues")},
        "start_ts": state["first_ts"],
        "end_ts": state["last_ts"],
    }
    run.announcer.flush()
    if plan.derives:
        tc.progress(1.0, f"Building {plan.tf} bars")
        derived = await asyncio.to_thread(_derive, ectx, plan, low)
        result["derived"] = derived.source
        if derived.changed and derived.source is not None:
            assert derived.start_ts is not None and derived.end_ts is not None
            _publish_updated(ectx, iid, plan.tf, derived.source, derived.start_ts, derived.end_ts)
    tc.set_result(result)


async def run_sync(ectx: "EngineContext", tc: TaskContext, params: dict[str, Any]) -> None:
    """The `sync_bars` task. params: instrument_id, tf, start_ms?, follow?, _checkpoint?"""
    plan = await asyncio.to_thread(resolve, ectx, int(params["instrument_id"]), str(params["tf"]))
    run = _Run(ectx, plan)
    try:
        try:
            await _sync(ectx, tc, plan, params, run)
        except BaseException:
            run.announcer.flush()  # whatever stopped it, bars already stored show
            raise
    except BlockedByNetworkMode as exc:
        raise TaskInterrupted(OFFLINE_NOTE) from exc
    except ProviderError as exc:
        if exc.code in _RESUMABLE:
            raise TaskInterrupted(_stopped_note(exc)) from exc
        await asyncio.to_thread(_record_error, ectx, plan, exc.code, exc.message)
        raise


def sync_handler(ectx: "EngineContext") -> TaskHandler:
    async def run(tc: TaskContext, params: dict[str, Any]) -> None:
        await run_sync(ectx, tc, params)

    return run


# -- the symbol refresh task ----------------------------------------------------------


async def run_refresh_symbols(
    ectx: "EngineContext", tc: TaskContext, params: dict[str, Any]
) -> None:
    """The `refresh_symbol_universe` task. params: provider."""
    provider = get_provider(ectx, str(params["provider"]))
    try:
        _ensure_online(ectx)
        tc.progress(0.1, "Fetching the symbol list")
        refs = await provider.list_symbols()
    except BlockedByNetworkMode as exc:
        raise TaskInterrupted(OFFLINE_NOTE) from exc
    except ProviderError as exc:
        if exc.code in _RESUMABLE:
            raise TaskInterrupted(_stopped_note(exc)) from exc
        raise
    await tc.checkpoint({})
    count = await asyncio.to_thread(ectx.symbols.replace, provider.id, refs)
    tc.set_result({"provider": provider.id, "symbols": count})


def refresh_handler(ectx: "EngineContext") -> TaskHandler:
    async def run(tc: TaskContext, params: dict[str, Any]) -> None:
        await run_refresh_symbols(ectx, tc, params)

    return run


# -- submitting ---------------------------------------------------------------------


def submit_syncs(
    ectx: "EngineContext",
    pairs: list[tuple[int, str]],
    *,
    start_ms: int | None = None,
    priority: Priority = "background",
    follow: bool = False,
) -> list[str]:
    """One sync task per (instrument_id, tf); an active sync for a pair is reused.

    `follow` marks the catch-up syncs the app runs for the chart on screen: each one first
    deletes the pair's earlier finished follow tasks, so the task list keeps one row per
    followed dataset. Returns the task ids in the order of `pairs`. Call on the event loop
    thread.
    """
    active = {
        (r.params.get("instrument_id"), r.params.get("tf")): r.id
        for r in ectx.queue.active(SYNC_TASK)
    }
    estimate = dataclasses.replace(SYNC_ESTIMATE, priority=priority)
    ids = []
    for iid, tf in pairs:
        if (iid, tf) not in active:
            params: dict[str, Any] = {"instrument_id": iid, "tf": tf}
            if start_ms is not None:
                params["start_ms"] = start_ms
            if follow:
                params["follow"] = True
                ectx.queue.forget_finished(SYNC_TASK, params)
            active[(iid, tf)] = ectx.queue.submit(SYNC_TASK, params, priority, estimate)
        ids.append(active[(iid, tf)])
    return ids


def submit_refresh(ectx: "EngineContext", provider_id: str) -> str:
    """Refresh a provider's symbol list; an active refresh of it is reused. Loop thread."""
    for rec in ectx.queue.active(REFRESH_TASK):
        if rec.params.get("provider") == provider_id:
            return rec.id
    return ectx.queue.submit(
        REFRESH_TASK, {"provider": provider_id}, "maintenance", REFRESH_ESTIMATE
    )


def require_online(
    ectx: "EngineContext", refused: str = "Quantora is offline, so nothing was synced."
) -> None:
    """Refuse to start network work while offline (409 network.blocked). `refused` says
    what didn't happen."""
    if NetworkMode(ectx.settings_cache.network_mode) is NetworkMode.OFFLINE:
        raise BlockedByNetworkMode(
            refused,
            "Switch the network mode to Sync in Settings to fetch data.",
        )


def plan_pairs(
    ectx: "EngineContext", instrument_ids: list[int], timeframes: list[str]
) -> list[tuple[int, str]]:
    """Check every instrument and timeframe before anything is submitted. Blocking."""
    for tf in timeframes:
        check_timeframe(tf)
    for iid in instrument_ids:
        inst = ectx.instruments.get(iid)
        get_provider(ectx, inst.provider, inst.symbol)
    return [(iid, tf) for iid in dict.fromkeys(instrument_ids) for tf in dict.fromkeys(timeframes)]


def _timeframes_of(ectx: "EngineContext", iid: int, provider_id: str) -> list[str]:
    """The timeframes an instrument already has from its provider (synced or derived)."""
    have = {
        c.timeframe
        for c in ectx.coverage.get(iid)
        if c.source == provider_id or c.derived_from == provider_id
    }
    return [tf for tf in TIMEFRAMES if tf in have] or [ectx.settings_cache.default_tf]


def _item_pairs(
    ectx: "EngineContext", instrument_ids: list[int], timeframes: list[str] | None
) -> tuple[list[tuple[int, str]], list[int]]:
    """(pairs, skipped): items gone from the library or without a provider are skipped."""
    pairs: list[tuple[int, str]] = []
    skipped: list[int] = []
    for iid in dict.fromkeys(instrument_ids):
        try:
            inst = ectx.instruments.get(iid)
        except NotFound:
            continue  # a stale watchlist entry
        if inst.provider not in ectx.providers:
            skipped.append(iid)
            continue
        tfs = timeframes if timeframes is not None else _timeframes_of(ectx, iid, inst.provider)
        pairs += [(iid, tf) for tf in dict.fromkeys(tfs)]
    return pairs, skipped


def watchlist_pairs(
    ectx: "EngineContext", watchlist_id: int, timeframes: list[str] | None
) -> tuple[list[tuple[int, str]], list[int]]:
    """The (instrument, tf) pairs to sync for one watchlist, and the items skipped. Blocking.

    Without `timeframes`, each instrument's existing timeframes, else the default one.
    """
    for tf in timeframes or []:
        check_timeframe(tf)
    if not ectx.app_db.execute("SELECT 1 FROM watchlists WHERE id = ?", (watchlist_id,)):
        raise NotFound("That watchlist doesn't exist.", code="watchlists.not_found")
    rows = ectx.app_db.execute(
        "SELECT instrument_id FROM watchlist_items WHERE watchlist_id = ? "
        "ORDER BY sort, instrument_id",
        (watchlist_id,),
    )
    return _item_pairs(ectx, [int(r["instrument_id"]) for r in rows], timeframes)


def _launch_pairs(ectx: "EngineContext") -> list[tuple[int, str]]:
    rows = ectx.app_db.execute(
        "SELECT i.instrument_id FROM watchlist_items i JOIN watchlists w "
        "ON w.id = i.watchlist_id ORDER BY w.sort, w.id, i.sort, i.instrument_id"
    )
    return _item_pairs(ectx, [int(r["instrument_id"]) for r in rows], None)[0]


async def refresh_watchlists_on_launch(ectx: "EngineContext") -> list[str]:
    """At startup, with `refresh_on_launch` on and the mode not offline: a maintenance
    sync of every watchlist item (its existing timeframes, else the default one)."""
    settings = ectx.settings_cache
    if not settings.refresh_on_launch:
        return []
    if NetworkMode(settings.network_mode) is NetworkMode.OFFLINE:
        return []
    pairs = await asyncio.to_thread(_launch_pairs, ectx)
    ids = submit_syncs(ectx, pairs, priority="maintenance")
    if ids:
        log.info("Refreshing %d watchlist dataset(s) on launch.", len(set(ids)))
    return ids
