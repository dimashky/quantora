"""Provider sync, symbol refresh, file import and export. All run as tasks; progress and
results come from /tasks."""

import asyncio
from pathlib import Path

from fastapi import APIRouter
from pydantic import BaseModel, Field

from quantora_engine.api.deps import Ctx
from quantora_engine.data.exporter import EXPORT_TASK, ExportSpec, check_destination
from quantora_engine.data.importer import (
    IMPORT_TASK,
    ImportPreview,
    ImportSpec,
    import_estimate,
    prepare_import,
    preview_import,
)
from quantora_engine.data.sync import (
    get_provider,
    plan_pairs,
    require_online,
    submit_refresh,
    submit_syncs,
    watchlist_pairs,
)
from quantora_engine.resources.manager import ResourceEstimate
from quantora_engine.tasks.model import TaskRecord

router = APIRouter(tags=["jobs"])

_EXPORT_ESTIMATE = ResourceEstimate(memory_mb=200, kind="io", priority="background")


class PreviewRequest(BaseModel):
    path: Path


@router.post("/import/preview")
def preview(body: PreviewRequest, ctx: Ctx) -> ImportPreview:
    # A plain `def` route: DuckDB runs in FastAPI's threadpool, never on the event loop.
    return preview_import(ctx.market_db, body.path)


@router.post("/import")
async def start_import(spec: ImportSpec, ctx: Ctx) -> TaskRecord:
    """Validate the file in a task, then wait for POST /tasks/{id}/commit."""
    size = await asyncio.to_thread(prepare_import, ctx.market_db, spec)
    task_id = ctx.queue.submit(
        IMPORT_TASK, spec.model_dump(mode="json"), "background", import_estimate(size)
    )
    return ctx.queue.get(task_id)


@router.post("/export")
async def start_export(spec: ExportSpec, ctx: Ctx) -> TaskRecord:
    check_destination(spec.dest)
    task_id = ctx.queue.submit(
        EXPORT_TASK, spec.model_dump(mode="json"), "background", _EXPORT_ESTIMATE
    )
    return ctx.queue.get(task_id)


class SyncRequest(BaseModel):
    instrument_ids: list[int] = Field(min_length=1)
    timeframes: list[str] = Field(min_length=1)
    start_ms: int | None = None  # first sync only: where to start (epoch ms)
    # A catch-up for the chart on screen: keeps one finished task row per dataset.
    follow: bool | None = None


class WatchlistSyncRequest(BaseModel):
    # Omitted: each instrument's existing timeframes, else the default timeframe.
    timeframes: list[str] | None = Field(default=None, min_length=1)
    start_ms: int | None = None


class SyncSubmitted(BaseModel):
    task_ids: list[str]  # one per (instrument, timeframe); an active sync is reused
    skipped: list[int] = Field(default_factory=list)  # instruments with no provider connection


# Async routes: the queue must be called on the event loop; DuckDB reads go to a thread.


@router.post("/sync")
async def start_sync(body: SyncRequest, ctx: Ctx) -> SyncSubmitted:
    """Sync every (instrument, timeframe) pair. Refused while offline; all-or-nothing."""
    require_online(ctx)
    pairs = await asyncio.to_thread(plan_pairs, ctx, body.instrument_ids, body.timeframes)
    require_online(ctx)  # the mode may have changed while the pairs were checked
    return SyncSubmitted(
        task_ids=submit_syncs(ctx, pairs, start_ms=body.start_ms, follow=body.follow is True)
    )


@router.post("/sync/watchlist/{watchlist_id}")
async def sync_watchlist(
    watchlist_id: int, ctx: Ctx, body: WatchlistSyncRequest | None = None
) -> SyncSubmitted:
    """Sync every item of a watchlist. Items without a provider connection are skipped."""
    require_online(ctx)
    spec = body or WatchlistSyncRequest()
    pairs, skipped = await asyncio.to_thread(watchlist_pairs, ctx, watchlist_id, spec.timeframes)
    require_online(ctx)
    return SyncSubmitted(task_ids=submit_syncs(ctx, pairs, start_ms=spec.start_ms), skipped=skipped)


@router.post("/symbols/refresh/{provider}")
async def refresh_symbols(provider: str, ctx: Ctx) -> TaskRecord:
    """Fetch a provider's symbol list into the local, offline-searchable universe."""
    require_online(ctx, "Quantora is offline, so the symbol list wasn't fetched.")
    get_provider(ctx, provider)
    return ctx.queue.get(submit_refresh(ctx, provider))
