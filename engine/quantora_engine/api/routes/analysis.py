"""Indicator series as an Arrow IPC stream, the indicator registry and the cache control.

Small uncached work runs inline under an interactive lease; larger work becomes a
`compute_analysis` task (202 with its id) and the same request is repeated once it is done.
Every blocking step (DuckDB, numeric work) runs in a worker thread, never on the event loop.
"""

import asyncio
import json
from typing import Literal

import numpy as np
import pyarrow as pa
from fastapi import APIRouter, Response
from numpy.typing import NDArray
from pydantic import BaseModel, ConfigDict, Field

from quantora_engine.analysis import chunks
from quantora_engine.analysis import fingerprint as fp
from quantora_engine.analysis.evidence import (
    PROVISIONAL_MESSAGE,
    EvidenceMeta,
    Provisional,
)
from quantora_engine.analysis.levels import (
    DEFINITIONS_VERSION,
    Level,
    PivotCounts,
    compute_levels,
)
from quantora_engine.analysis.levels import NOTES as LEVEL_NOTES
from quantora_engine.analysis.registry import REGISTRY, IndicatorDef, Spec, validate_specs
from quantora_engine.analysis.service import CacheEvicted, Plan, PlanOutdated, SeriesRequest
from quantora_engine.analysis.stats import (
    NOTES,
    BreakoutStats,
    ReturnStats,
    SlotVolume,
    StatBars,
    compute_stats,
)
from quantora_engine.analysis.task import (
    COMPUTE_TASK,
    MAX_PLAN_ATTEMPTS,
    active_compute,
    estimate,
    interactive_ceiling_rows,
    plan_exhausted,
    request_params,
    submit_compute,
)
from quantora_engine.api.deps import Ctx
from quantora_engine.api.routes.bars import ARROW_MEDIA_TYPE, Timeframe, _ipc_bytes, _NoData
from quantora_engine.context import EngineContext
from quantora_engine.data.flags import GAP_BIT, KIND_BITS, MISSING_VOLUME_BIT
from quantora_engine.data.sync import SYNC_TASK
from quantora_engine.store.duckdb import CACHE_SCHEMA_VERSION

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


class StatsBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    instrument_id: int
    tf: Timeframe
    source: str | None = None
    adjust: Literal["raw", "split"] = "split"
    sessions: Literal["regular", "all"] = "all"
    start: int
    end: int
    n: int = Field(default=20, ge=2, le=1000)  # breakout lookback


class StatsResponse(BaseModel):
    returns: ReturnStats
    volume_by_time: list[SlotVolume] | None
    breakouts: BreakoutStats
    evidence: EvidenceMeta


class LevelsBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    instrument_id: int
    tf: Timeframe
    source: str | None = None
    adjust: Literal["raw", "split"] = "split"
    sessions: Literal["regular", "all"] = "all"
    start: int
    end: int
    k: int = Field(default=5, ge=2, le=50)  # pivot window
    tolerance_atr: float = Field(default=0.5, gt=0, le=10)
    min_touches: int = Field(default=2, ge=2, le=50)


class LevelsResponse(BaseModel):
    levels: list[Level]
    pivots: PivotCounts
    definitions_version: str
    evidence: EvidenceMeta


class TaskStarted(BaseModel):
    task_id: str


class CacheCleared(BaseModel):
    cleared_bytes: int


@router.get("/indicators")
def list_indicators() -> list[IndicatorDef]:
    return list(REGISTRY.values())


def _resolve(
    ctx: EngineContext, body: SeriesBody | StatsBody | LevelsBody
) -> tuple[str, str, bool]:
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


def _provisional(
    ctx: EngineContext, body: SeriesBody | StatsBody | LevelsBody, floor_set: bool
) -> bool:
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
    source, _scope, floor_set = await asyncio.to_thread(_resolve, ctx, body)
    asset_class = (await asyncio.to_thread(ctx.instruments.get, body.instrument_id)).asset_class
    specs = validate_specs(body.specs, tf=body.tf, asset_class=asset_class)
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
    evicted = False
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
            except PlanOutdated as exc:
                evicted = isinstance(exc, CacheEvicted)
                continue  # a sync landed in between, or the cache dropped a chunk: plan again
        if result is None:
            background = estimate(req, ctx.rm.profile.batch_rows, "background")
            ctx.rm.check_budget(background)  # an immediate 422, not a failed task later
            return _accepted(submit_compute(ctx, req))
        table, evidence = result
        return _response(table, evidence, body.adjust, provisional)
    raise plan_exhausted(evicted)


def _window_evidence(
    req: SeriesRequest,
    scope: str,
    provisional: bool,
    ts: NDArray[np.int64],
    flags: NDArray[np.uint8],
    notes: list[str],
) -> EvidenceMeta:
    """The evidence block of a stateless computation over one bounded read."""
    flagged = {"gap": int(((flags & GAP_BIT) != 0).sum())}
    flagged.update({k: int(((flags & b) != 0).sum()) for k, b in KIND_BITS.items()})
    return EvidenceMeta(
        engine_version=fp.ENGINE_VERSION,
        schema_version=CACHE_SCHEMA_VERSION,
        instrument_id=req.instrument_id,
        timeframe=req.tf,
        source=req.source,
        adjust=req.adjust,
        sessions=req.sessions,
        volume_scope=scope,  # type: ignore[arg-type]
        range_start=int(ts[0]) if len(ts) else None,
        range_end=int(ts[-1]) if len(ts) else None,
        flagged_counts={k: v for k, v in flagged.items() if v},
        notes=notes,
        provisional=Provisional(active=provisional, message=PROVISIONAL_MESSAGE)
        if provisional
        else Provisional(),
    )


def _stat_bars(page: pa.Table, flags: NDArray[np.uint8]) -> StatBars:
    return StatBars(
        ts=page.column("ts").cast(pa.int64()).to_numpy(),
        high=page.column("high").to_numpy(),
        low=page.column("low").to_numpy(),
        close=page.column("close").to_numpy(),
        volume=page.column("volume").to_numpy(zero_copy_only=False),
        volume_missing=(flags & MISSING_VOLUME_BIT) != 0,
    )


def _stats_work(
    ctx: EngineContext, req: SeriesRequest, body: StatsBody, scope: str, provisional: bool
) -> StatsResponse:
    asset_class = ctx.instruments.get(req.instrument_id).asset_class
    page, flags = ctx.analysis.read_window(req)
    bars = _stat_bars(page, flags)
    core = compute_stats(bars, asset_class=asset_class, tf=body.tf, n=body.n)
    notes = [f"Breakout lookback is {body.n} bars; relative volume uses the previous 20 bars."]
    notes += NOTES
    notes.append(f"Volume scope of this dataset: {scope.replace('_', ' ')}.")
    evidence = _window_evidence(req, scope, provisional, bars.ts, flags, notes)
    return StatsResponse(
        returns=core.returns,
        volume_by_time=core.volume_by_time,
        breakouts=core.breakouts,
        evidence=evidence,
    )


@router.post("/stats", response_model=StatsResponse)
async def post_stats(body: StatsBody, ctx: Ctx) -> Response:
    """Return and volume statistics of one bounded window. Inline only, never cached."""
    source, scope, floor_set = await asyncio.to_thread(_resolve, ctx, body)
    spec = validate_specs([Spec(id="breakout", params={"n": body.n})], tf=body.tf)
    req = SeriesRequest(
        instrument_id=body.instrument_id, tf=body.tf, source=source, adjust=body.adjust,
        sessions=body.sessions, start=body.start, end=body.end, specs=tuple(spec),
    )  # fmt: skip
    await asyncio.to_thread(ctx.analysis.check_window, req)  # refuse before any lease
    provisional = _provisional(ctx, body, floor_set)
    est = estimate(req, ctx.rm.profile.batch_rows, "interactive")
    async with ctx.rm.lease(est):
        result = await asyncio.to_thread(_stats_work, ctx, req, body, scope, provisional)
    # Strict JSON: an undefined number is null, and a NaN slipping through is an error.
    text = json.dumps(result.model_dump(mode="json"), allow_nan=False)
    return Response(text, media_type="application/json")


def _levels_work(
    ctx: EngineContext, req: SeriesRequest, body: LevelsBody, scope: str, provisional: bool
) -> LevelsResponse:
    page, flags = ctx.analysis.read_window(req)
    bars = _stat_bars(page, flags)
    core = compute_levels(
        bars, tf=body.tf, k=body.k, tolerance_atr=body.tolerance_atr,
        min_touches=body.min_touches,
    )  # fmt: skip
    notes = [
        f"Pivots use {body.k} bars each side; levels group pivots within {body.tolerance_atr} "
        f"x ATR(14) and need at least {body.min_touches} pivots."
    ]
    notes += LEVEL_NOTES
    notes.append(f"Volume scope of this dataset: {scope.replace('_', ' ')}.")
    evidence = _window_evidence(req, scope, provisional, bars.ts, flags, notes)
    return LevelsResponse(
        levels=core.levels,
        pivots=core.pivots,
        definitions_version=DEFINITIONS_VERSION,
        evidence=evidence,
    )


@router.post("/levels", response_model=LevelsResponse)
async def post_levels(body: LevelsBody, ctx: Ctx) -> Response:
    """Support and resistance levels of one bounded window. Inline only, never cached."""
    source, scope, floor_set = await asyncio.to_thread(_resolve, ctx, body)
    specs = validate_specs(
        [Spec(id="swing", params={"k": body.k}), Spec(id="atr", params={"n": 14})], tf=body.tf
    )
    req = SeriesRequest(
        instrument_id=body.instrument_id, tf=body.tf, source=source, adjust=body.adjust,
        sessions=body.sessions, start=body.start, end=body.end, specs=tuple(specs),
    )  # fmt: skip
    await asyncio.to_thread(ctx.analysis.check_window, req)  # refuse before any lease
    provisional = _provisional(ctx, body, floor_set)
    est = estimate(req, ctx.rm.profile.batch_rows, "interactive")
    async with ctx.rm.lease(est):
        result = await asyncio.to_thread(_levels_work, ctx, req, body, scope, provisional)
    text = json.dumps(result.model_dump(mode="json"), allow_nan=False)
    return Response(text, media_type="application/json")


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
