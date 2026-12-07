"""The `scan_run` background task: walk a universe in batches, describe each instrument and keep
the ones that satisfy the conditions (`analysis/scan.py` holds the definitions).

`prepare` (blocking) validates a request and resolves its universe once, so the task params
(the instrument ids, the instruments that cannot be scanned, the newest last bar) are fixed and
a resumed task walks exactly the same list. The task holds one lease for its whole run, sized
for one batch; before every batch it reads `lease.batch_rows` (halved under memory pressure) to
decide how many instruments the batch takes (`DEFAULT_BATCH` at the normal size). Within a
batch the instruments are read and turned into numbers one at a time, so one instrument's bars
are resident at once, never the universe's. After each batch `checkpoint` saves the index
reached, the counts and the best `MAX_HITS` hits so far; pause, cancel, pressure holds and
shutdown take effect there. Only a finished scan writes a run (in one transaction, with the
pruning of old runs and the audit row), so a cancelled or interrupted scan leaves nothing.

A scan reads local data only; it never syncs and does not depend on the network mode.
"""

import asyncio
import logging
import time
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any

import numpy as np
import pyarrow as pa

from quantora_engine.analysis import scan
from quantora_engine.analysis.errors import BadParams
from quantora_engine.analysis.scan import (
    DEFINITIONS_VERSION,
    MIN_BARS,
    NOTES,
    WINDOW_BARS,
    BenchmarkFrame,
    ScanBody,
    Universe,
    compute_features,
    evaluate,
    sort_key,
)
from quantora_engine.analysis.stats import StatBars
from quantora_engine.core.errors import NotFound, _FixedCodeError
from quantora_engine.data.flags import GAP_BIT, KIND_BITS, MISSING_VOLUME_BIT
from quantora_engine.data.sync import SYNC_TASK
from quantora_engine.resources.manager import HALVED_NOTE, ResourceEstimate
from quantora_engine.tasks.model import CancelToken, TaskState
from quantora_engine.tasks.queue import CHECKPOINT_PARAM, TaskContext, TaskHandler

if TYPE_CHECKING:
    from quantora_engine.context import EngineContext

log = logging.getLogger(__name__)

SCAN_TASK = "scan_run"
DEFAULT_BATCH = 8
# The kept hits (up to about 0.4 MB of JSON) go to SQLite every this many batches, and at the
# end; the batches between keep the state in memory, where pause, cancel and pressure holds
# still take effect. An interruption writes the latest state, so only a crash redoes batches.
SAVE_EVERY = 5
MAX_HITS = scan.MAX_HITS
# One batch's bars and numbers are far under this; the floor of every lease is 32 MB.
ESTIMATE = ResourceEstimate(32, "io", "background")
UNREADABLE = "The bars could not be read."

_EPOCH = datetime(1970, 1, 1, tzinfo=UTC)
_FLAG_MASK = GAP_BIT
for _bit in KIND_BITS.values():
    _FLAG_MASK |= _bit

Hit = dict[str, Any]


def _ms(value: datetime) -> int:
    return (value - _EPOCH) // timedelta(milliseconds=1)


def _primary_datasets(ectx: "EngineContext", tf: str) -> dict[int, int]:
    """{instrument id: last bar open time} of every primary dataset at `tf` with bars."""
    with ectx.market_db.cursor() as cur:
        rows = cur.execute(
            "SELECT instrument_id, end_ts FROM coverage "
            "WHERE timeframe = ? AND is_primary AND bar_count > 0 AND end_ts IS NOT NULL",
            [tf],
        ).fetchall()
    return {int(r[0]): _ms(r[1]) for r in rows}


def _newest_regular(ectx: "EngineContext", tf: str, ids: list[int]) -> int | None:
    """The open time of the newest regular-session (or 24/7) bar among `ids`' primary datasets
    at `tf`: the reference for `stale_bars` when a scan reads regular sessions only, so that
    stored pre- and post-market bars do not make every row look behind. The last week before
    each dataset's end is searched first (the usual case), then all of it."""
    base = (
        "SELECT max(b.ts) FROM bars b JOIN coverage c ON b.instrument_id = c.instrument_id "
        "AND b.timeframe = c.timeframe AND b.source = c.source "
        "WHERE c.timeframe = ? AND c.is_primary AND b.session IN ('regular', 'na') "
        "AND b.instrument_id IN (SELECT unnest(?::BIGINT[]))"
    )
    with ectx.market_db.cursor() as cur:
        for extra in (" AND b.ts >= c.end_ts - INTERVAL 7 DAY", ""):
            row = cur.execute(base + extra, [tf, ids]).fetchone()
            if row is not None and row[0] is not None:
                return _ms(row[0])
    return None


def _members(ectx: "EngineContext", universe: Universe, with_data: set[int]) -> list[int]:
    """The universe's instrument ids in the order they are scanned."""
    if universe.kind == "all":
        return [i.id for i in ectx.instruments.list() if i.id in with_data]
    if universe.id is None:
        raise BadParams("Choose which watchlist to scan.", "Pick a watchlist, or scan everything.")
    if not ectx.app_db.execute("SELECT 1 FROM watchlists WHERE id = ?", (universe.id,)):
        raise NotFound("That watchlist doesn't exist.", code="watchlists.not_found")
    rows = ectx.app_db.execute(
        "SELECT instrument_id FROM watchlist_items WHERE watchlist_id = ? "
        "ORDER BY sort, instrument_id",
        (universe.id,),
    )
    known = {i.id for i in ectx.instruments.list()}
    return [int(r["instrument_id"]) for r in rows if int(r["instrument_id"]) in known]


def prepare(ectx: "EngineContext", body: ScanBody) -> dict[str, Any]:
    """Validate a request and resolve it to task params. Blocking (DuckDB, SQLite). Raises
    `BadParams` (422) or `NotFound` (404) in plain language."""
    scan.validate_conditions(body.conditions, body.benchmark_id)
    scan.validate_sort(body.sort, body.benchmark_id)
    tf = body.tf
    datasets = _primary_datasets(ectx, tf)
    members = _members(ectx, body.universe, set(datasets))
    scan.check_universe_size(len(members))
    ids = [i for i in members if i in datasets]
    if not ids:
        raise BadParams(
            f"None of these instruments has {tf} bars yet, so there is nothing to scan.",
            "Sync that timeframe, or choose another timeframe or universe.",
        )
    if body.benchmark_id is not None:
        bench = ectx.instruments.get(body.benchmark_id)  # 404 for an unknown id
        if body.benchmark_id not in datasets:
            raise BadParams(
                f"{bench.symbol} has no {tf} bars, so it cannot be the benchmark.",
                "Choose a benchmark that has data at this timeframe.",
            )
    symbols = {i.id: i.symbol for i in ectx.instruments.list()}
    skipped = [
        {"instrument_id": i, "symbol": symbols[i], "reason": f"no {tf} bars"}
        for i in members
        if i not in datasets
    ]
    config = body.model_dump(mode="json")
    config["sort"] = scan.effective_sort(body.sort, body.conditions)
    config["sort_dir"] = scan.effective_sort_dir(body.sort_dir, config["sort"], body.conditions)
    newest: int | None = max(datasets[i] for i in ids)
    if body.sessions == "regular":
        newest = _newest_regular(ectx, tf, ids)
    return {
        "config": config,
        "instrument_ids": ids,
        "skipped": skipped,
        "newest_last_ts": newest,
    }


def _stat_bars(page: pa.Table, flags: "np.ndarray[Any, Any]") -> StatBars:
    return StatBars(
        ts=page.column("ts").cast(pa.int64()).to_numpy(),
        high=page.column("high").to_numpy(),
        low=page.column("low").to_numpy(),
        close=page.column("close").to_numpy(),
        volume=page.column("volume").to_numpy(zero_copy_only=False),
        volume_missing=(flags & MISSING_VOLUME_BIT) != 0,
    )


def _load_benchmark(ectx: "EngineContext", cfg: ScanBody) -> BenchmarkFrame | None:
    assert cfg.benchmark_id is not None
    inst = ectx.instruments.get(cfg.benchmark_id)
    source = ectx.coverage.primary_source(inst.id, cfg.tf)
    if source is None:
        return None
    page, _ = ectx.analysis.read_latest(
        inst.id, cfg.tf, source, adjust=cfg.adjust, sessions=cfg.sessions, n=WINDOW_BARS
    )
    if page.num_rows == 0:
        return None
    return BenchmarkFrame(
        instrument_id=inst.id,
        ts=page.column("ts").cast(pa.int64()).to_numpy(),
        close=page.column("close").to_numpy(),
        asset_class=inst.asset_class,
    )


class _Batch:
    def __init__(self) -> None:
        self.done = 0  # instruments finished, in order
        self.scanned = 0
        self.hits: list[Hit] = []
        self.skipped: list[dict[str, Any]] = []


def _scan_one(
    ectx: "EngineContext",
    cfg: ScanBody,
    iid: int,
    syncing: set[tuple[Any, Any]],
    bench: BenchmarkFrame | None,
    newest: int | None,
) -> tuple[Hit | None, dict[str, Any] | None, bool]:
    """(hit, skipped, scanned) for one instrument; at most its latest 400 bars are resident."""
    tf = cfg.tf
    try:
        inst = ectx.instruments.get(iid)
    except NotFound:
        return (
            None,
            {"instrument_id": iid, "symbol": f"#{iid}", "reason": "no longer in the library"},
            False,
        )
    skip = {"instrument_id": iid, "symbol": inst.symbol}
    cov = next(
        (c for c in ectx.coverage.get(iid) if c.timeframe == tf and c.is_primary and c.bar_count),
        None,
    )
    if cov is None:
        return None, {**skip, "reason": f"no {tf} bars"}, False
    try:
        page, flags = ectx.analysis.read_latest(
            iid, tf, cov.source, adjust=cfg.adjust, sessions=cfg.sessions, n=WINDOW_BARS
        )
        floor_set = ectx.coverage.history_floor(iid, tf, cov.source) is not None
    except Exception:
        log.exception("Reading one instrument's bars for a scan failed.")
        return None, {**skip, "reason": UNREADABLE}, False
    n = page.num_rows
    if n < MIN_BARS:
        reason = f"Only {n} {tf} bars; at least {MIN_BARS} are needed."
        return None, {**skip, "reason": reason}, False
    bars = _stat_bars(page, flags)
    flagged = int(((flags & _FLAG_MASK) != 0).sum())
    del page, flags
    feats = compute_features(
        bars, inst.asset_class, tf, bench if bench and bench.instrument_id != iid else None,
        flagged_bars=flagged, newest_last_ts=newest,
    )  # fmt: skip
    if not evaluate(feats, cfg.conditions):
        return None, None, True
    caveats = {
        "flagged_bars": flagged,
        "stale_bars": feats["stale_bars"],
        "provisional": floor_set or (iid, tf) in syncing,
        "volume_scope": cov.volume_scope
        if cov.volume_scope in ("single_venue", "consolidated")
        else "unknown",
        "last_ts": feats["last_ts"],
    }
    return (
        {"instrument_id": iid, "symbol": inst.symbol, "features": feats, "caveats": caveats},
        None,
        True,
    )


def _scan_batch(
    ectx: "EngineContext",
    cfg: ScanBody,
    chunk: list[int],
    syncing: set[tuple[Any, Any]],
    bench: BenchmarkFrame | None,
    newest: int | None,
    token: CancelToken,
) -> _Batch:
    """Scan `chunk` one instrument at a time. Stops early once the task is cancelled (an
    instrument interrupted by the stop is not counted as done)."""
    out = _Batch()
    for iid in chunk:
        if token.cancelled:
            break
        try:
            hit, skipped, scanned = _scan_one(ectx, cfg, iid, syncing, bench, newest)
        except Exception:
            if token.cancelled:  # the stop interrupted the read: not the instrument's fault
                break
            raise
        if token.cancelled and skipped is not None and skipped["reason"] == UNREADABLE:
            break
        out.done += 1
        out.scanned += int(scanned)
        if hit is not None:
            out.hits.append(hit)
        if skipped is not None:
            out.skipped.append(skipped)
    return out


def merge_hits(
    hits: list[Hit], new: list[Hit], sort: str | None, descending: bool = True
) -> list[Hit]:
    """The best `MAX_HITS` of both lists: highest (or lowest) `sort` value first, nulls last,
    then by symbol and id."""
    merged = [*hits, *new]
    merged.sort(
        key=lambda h: sort_key(h["features"], h["symbol"], h["instrument_id"], sort, descending)
    )
    return merged[:MAX_HITS]


async def run_scan(ectx: "EngineContext", tc: TaskContext, params: dict[str, Any]) -> None:
    """The `scan_run` task. params: see `prepare`; _checkpoint?"""
    cfg = ScanBody.model_validate(params["config"])
    ids: list[int] = [int(i) for i in params["instrument_ids"]]
    newest = params.get("newest_last_ts")
    ck = params.get(CHECKPOINT_PARAM) or {}
    index = int(ck.get("next_index", 0))
    hits: list[Hit] = list(ck.get("hits", []))
    matched = int(ck.get("matched", 0))
    scanned = int(ck.get("scanned", 0))
    skipped: list[dict[str, Any]] = list(ck.get("skipped", []))
    bench = await asyncio.to_thread(_load_benchmark, ectx, cfg) if cfg.benchmark_id else None
    total = len(ids)
    batches = 0
    reduced = False
    base_rows = max(1, ectx.rm.profile.batch_rows)
    while index < total:
        size = max(1, DEFAULT_BATCH * tc.lease.batch_rows // base_rows)
        reduced = reduced or size < DEFAULT_BATCH
        chunk = ids[index : index + size]
        syncing = {
            (r.params.get("instrument_id"), r.params.get("tf"))
            for r in ectx.queue.active(SYNC_TASK)
        }
        batch = await asyncio.to_thread(
            _scan_batch, ectx, cfg, chunk, syncing, bench, newest, tc.token
        )
        index += batch.done
        scanned += batch.scanned
        matched += len(batch.hits)
        skipped += batch.skipped
        hits = merge_hits(hits, batch.hits, cfg.sort, cfg.sort_dir != "asc")
        batches += 1
        await tc.checkpoint(  # stops here when cancelled, sits out a pause or a pressure hold
            {
                "next_index": index,
                "hits": hits,
                "matched": matched,
                "scanned": scanned,
                "skipped": skipped,
            },
            save=batches % SAVE_EVERY == 0 or index >= total or batch.done == 0,
        )
        tc.progress(index / total, f"{index:,} of {total:,} instruments")
        if batch.done == 0:
            break  # nothing was processed (stopped); the checkpoint above has raised or paused
    if not reduced:  # pressure may have been seen, but every batch ran at full size
        tc.drop_note(HALVED_NOTE)
    all_skipped = [*params.get("skipped", []), *skipped]
    notes = list(NOTES)
    if matched > len(hits):
        notes.append(f"Showing the first {len(hits):,} of {matched:,} matches.")
    if all_skipped:
        notes.append(
            f"{len(all_skipped):,} instruments were not scanned; the reason is listed for each."
        )
    run_id = await asyncio.to_thread(
        ectx.scans.finish_run,
        created_at=int(time.time() * 1000),
        config=params["config"],
        matched=matched,
        scanned=scanned,
        hits=hits,
        skipped=all_skipped,
        definitions_version=DEFINITIONS_VERSION,
        notes=notes,
    )
    tc.set_result(
        {"run_id": run_id, "matched": matched, "scanned": scanned, "skipped": len(all_skipped)}
    )


def scan_handler(ectx: "EngineContext") -> TaskHandler:
    async def run(tc: TaskContext, params: dict[str, Any]) -> None:
        await run_scan(ectx, tc, params)

    return run


class ScanBusy(_FixedCodeError):
    status = 409
    default_code = "scan.busy"


BUSY = "A scan is already running, so this one was not started."
_BUSY_HINT = "Wait for it to finish, or cancel it on the Scanner screen, then run this scan."


@dataclass(frozen=True)
class ScanStarted:
    task_id: str
    reused: bool  # the active scan asks the same question and was returned instead
    resumed: bool  # that scan was paused and has been resumed


def submit_scan(ectx: "EngineContext", params: dict[str, Any]) -> ScanStarted:
    """Start a scan. One runs at a time: when one is active and asks the same question (the
    same resolved config), it is returned instead, and resumed if paused, since a new request
    means the result is wanted; when it asks another question the request is refused
    (`ScanBusy`). Call on the event loop thread."""
    for rec in ectx.queue.active(SCAN_TASK):
        if rec.params.get("config") != params["config"]:
            raise ScanBusy(BUSY, _BUSY_HINT)
        resumed = rec.state is TaskState.PAUSED
        if resumed:
            ectx.queue.resume(rec.id)
        return ScanStarted(rec.id, reused=True, resumed=resumed)
    return ScanStarted(
        ectx.queue.submit(SCAN_TASK, params, "background", ESTIMATE), reused=False, resumed=False
    )


def check_resumable(ectx: "EngineContext", task_id: str) -> None:
    """Refuse to resume a scan while another scan is active, so one runs at a time also when
    an interrupted scan is resumed from System Monitor. Other tasks are left to the queue."""
    try:
        rec = ectx.queue.get(task_id)
    except NotFound:
        return
    if rec.type != SCAN_TASK:
        return
    if any(other.id != task_id for other in ectx.queue.active(SCAN_TASK)):
        raise ScanBusy(
            "Another scan is running, so this one was not resumed.",
            "Wait for it to finish, or cancel it, then resume this scan.",
        )
