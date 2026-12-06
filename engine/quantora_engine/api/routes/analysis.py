"""Indicator series as an Arrow IPC stream, the indicator registry and the cache control.

Small uncached work runs inline under an interactive lease; larger work becomes a
`compute_analysis` task (202 with its id) and the same request is repeated once it is done.
Every blocking step (DuckDB, numeric work) runs in a worker thread, never on the event loop.
"""

import asyncio
from typing import Literal

import pyarrow as pa
from fastapi import APIRouter, Response
from pydantic import BaseModel, ConfigDict

from quantora_engine.analysis import chunks
from quantora_engine.analysis.errors import DataChanged
from quantora_engine.analysis.evidence import EvidenceMeta
from quantora_engine.analysis.registry import REGISTRY, IndicatorDef, Spec, validate_specs
from quantora_engine.analysis.service import Plan, PlanOutdated, SeriesRequest
from quantora_engine.analysis.task import (
    COMPUTE_TASK,
    MAX_PLAN_ATTEMPTS,
    active_compute,
    estimate,
    interactive_ceiling_rows,
    request_params,
    submit_compute,
)
from quantora_engine.api.deps import Ctx
from quantora_engine.api.routes.bars import ARROW_MEDIA_TYPE, Timeframe, _ipc_bytes, _NoData
from quantora_engine.context import EngineContext
from quantora_engine.data.sync import SYNC_TASK

router = APIRouter(prefix="/analysis", tags=["analysis"])

EXTRA_EXPOSED_HEADERS = ["X-Provisional"]


class SeriesBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    instrument_id: int
    tf: Timeframe
    source: str | None = None  # default: the dataset's primary source
    adjust: Literal["raw", "split"] = "split"
    sessions: Literal["regular", "all"] = "all"
    start: int  # epoch ms, inclusive
    end: int
    specs: list[Spec]


class TaskStarted(BaseModel):
    task_id: str


class CacheCleared(BaseModel):
    cleared_bytes: int


@router.get("/indicators")
def list_indicators() -> list[IndicatorDef]:
    return list(REGISTRY.values())


def _resolve(ctx: EngineContext, body: SeriesBody) -> tuple[str, str, bool]:
    """(source, volume_scope, history_floor_set) for the requested dataset. Blocking."""
    instrument = ctx.instruments.get(body.instrument_id)  # 404 for an unknown id
    coverage = ctx.coverage.get(body.instrument_id)
    source = body.source
    if source is None:
        source = next((c.source for c in coverage if c.timeframe == body.tf and c.is_primary), None)
    dataset = next((c for c in coverage if c.timeframe == body.tf and c.source == source), None)
    if source is None or dataset is None:
        raise _NoData(
            f"There are no {body.tf} bars for {instrument.symbol} yet.",
            hint="Sync this timeframe or import a file.",
        )
    floor = ctx.coverage.history_floor(body.instrument_id, body.tf, source)
    return source, dataset.volume_scope, floor is not None


def _provisional(ctx: EngineContext, body: SeriesBody, floor_set: bool) -> bool:
    if floor_set:
        return True
    return any(
        r.params.get("instrument_id") == body.instrument_id and r.params.get("tf") == body.tf
        for r in ctx.queue.active(SYNC_TASK)
    )


def _finished_notes(ctx: EngineContext, req: SeriesRequest) -> list[str]:
    """Notes of the latest finished background task for this exact request (a pressure hold,
    for example), so the evidence says how the result was made."""
    params = request_params(req)
    records, _ = ctx.queue.page(("completed",), COMPUTE_TASK, limit=20)
    for rec in records:
        if rec.params == params:
            return list(rec.notes)
    return []


def _run_inline(
    ctx: EngineContext, plan: Plan, provisional: bool, notes: list[str], max_chunks: int
) -> tuple[pa.Table, EvidenceMeta] | None:
    """Compute at most `max_chunks` chunks, then read. None when chunks are still stale (the
    work is larger than the interactive ceiling): the caller starts a task instead."""
    ctx.analysis.execute(plan, max_chunks=max_chunks)
    if plan.stale_chunks:
        return None
    return ctx.analysis.read(plan, provisional=provisional, notes=notes)


def _response(table: pa.Table, evidence: EvidenceMeta, adjust: str, provisional: bool) -> Response:
    headers = {
        "X-Evidence-Kind": "calculated",
        "X-Source": evidence.source,
        "X-Volume-Scope": evidence.volume_scope,
        "X-Adjust": adjust,
        "X-Provisional": "true" if provisional else "false",
    }
    return Response(_ipc_bytes(table), media_type=ARROW_MEDIA_TYPE, headers=headers)


@router.post(
    "/series",
    response_class=Response,
    responses={
        200: {"content": {ARROW_MEDIA_TYPE: {}}},
        202: {"model": TaskStarted, "description": "Too much to calculate now: a task started."},
    },
)
async def post_series(body: SeriesBody, ctx: Ctx) -> Response:
    specs = validate_specs(body.specs, tf=body.tf)
    source, _scope, floor_set = await asyncio.to_thread(_resolve, ctx, body)
    req = SeriesRequest(
        instrument_id=body.instrument_id,
        tf=body.tf,
        source=source,
        adjust=body.adjust,
        sessions=body.sessions,
        start=body.start,
        end=body.end,
        specs=tuple(specs),
    )
    svc = ctx.analysis
    await asyncio.to_thread(svc.check_window, req)  # refuse before spending any compute
    ceiling = interactive_ceiling_rows(ctx.rm.profile)
    for _attempt in range(MAX_PLAN_ATTEMPTS):
        plan = await asyncio.to_thread(svc.plan, req)
        provisional = _provisional(ctx, body, floor_set)
        # `stale_chunks` is an upper bound for rolling specs (one evicted chunk marks every
        # later chunk stale until `execute` compares keys), so an over-ceiling plan still runs
        # a bounded amount of work here and only becomes a task if chunks are still stale.
        over = plan.stale_chunks * chunks.CHUNK_BARS > ceiling
        budget = ceiling // chunks.CHUNK_BARS if over else max(1, len(plan.chunks))
        if over:
            active = active_compute(ctx, req)
            if active is not None:
                return _accepted(active)  # already being calculated: no inline work
        notes: list[str] = []
        if plan.stale_chunks == 0:
            notes = _finished_notes(ctx, req)
        result: tuple[pa.Table, EvidenceMeta] | None = None
        if budget > 0:
            est = estimate(req, ctx.rm.profile.batch_rows, "interactive")
            try:
                async with ctx.rm.lease(est):
                    result = await asyncio.to_thread(
                        _run_inline, ctx, plan, provisional, notes, budget
                    )
            except PlanOutdated:
                continue  # a sync landed in between: plan again
        if result is None:
            background = estimate(req, ctx.rm.profile.batch_rows, "background")
            ctx.rm.check_budget(background)  # an immediate 422, not a failed task later
            return _accepted(submit_compute(ctx, req))
        table, evidence = result
        return _response(table, evidence, body.adjust, provisional)
    raise DataChanged(
        "The data changed several times while Quantora was calculating the indicators, "
        "so it stopped.",
        "The data changed while calculating; try again",
    )


def _accepted(task_id: str) -> Response:
    return Response(
        TaskStarted(task_id=task_id).model_dump_json(),
        status_code=202,
        media_type="application/json",
    )


@router.post("/cache/clear")
async def clear_cache(ctx: Ctx) -> CacheCleared:
    def work() -> int:
        size = ctx.analysis_cache.size_bytes()
        ctx.analysis_cache.clear()
        return size

    cleared = await asyncio.to_thread(work)
    # The action only: no payload, no counts.
    await asyncio.to_thread(ctx.app_db.audit, "settings", "analysis_cache_clear")
    return CacheCleared(cleared_bytes=cleared)
