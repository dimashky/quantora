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
from quantora_engine.analysis.errors import BadParams, WindowTooLarge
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
from quantora_engine.analysis.mtf import DEFINITIONS_VERSION as MTF_VERSION
from quantora_engine.analysis.mtf import NOTES as MTF_NOTES
from quantora_engine.analysis.mtf import (
    WINDOW_BARS,
    MtfResponse,
    MtfSeries,
    Omitted,
    agreement,
    summarize,
)
from quantora_engine.analysis.patterns import DEFINITIONS_VERSION as PATTERNS_VERSION
from quantora_engine.analysis.patterns import KINDS as PATTERN_KINDS
from quantora_engine.analysis.patterns import NOTES as PATTERN_NOTES
from quantora_engine.analysis.patterns import RULES as PATTERN_RULES
from quantora_engine.analysis.patterns import (
    Detection,
    HistoryRow,
    Kind,
    compute_patterns,
)
from quantora_engine.analysis.regimes import DEFINITIONS_VERSION as REGIMES_VERSION
from quantora_engine.analysis.regimes import RegimesCore, compute_regimes
from quantora_engine.analysis.registry import REGISTRY, IndicatorDef, Spec, validate_specs
from quantora_engine.analysis.relationships import DEFINITIONS_VERSION as CORR_VERSION
from quantora_engine.analysis.relationships import CorrelationCore, Frame, compute_correlation
from quantora_engine.analysis.scan import FEATURES as SCAN_FEATURES
from quantora_engine.analysis.scan import FeatureDef, ScanBody
from quantora_engine.analysis.scan_task import prepare as prepare_scan
from quantora_engine.analysis.scan_task import submit_scan
from quantora_engine.analysis.service import (
    MAX_WINDOW_BARS,
    CacheEvicted,
    Plan,
    PlanOutdated,
    SeriesRequest,
)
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
from quantora_engine.core.errors import NotFound
from quantora_engine.data.flags import GAP_BIT, KIND_BITS, MISSING_VOLUME_BIT
from quantora_engine.data.providers.base import TF_MS
from quantora_engine.data.sync import SYNC_TASK
from quantora_engine.store.duckdb import CACHE_SCHEMA_VERSION
from quantora_engine.store.scans import RunRow as ScanRunRow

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


class PatternsBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    instrument_id: int
    tf: Timeframe
    source: str | None = None
    adjust: Literal["raw", "split"] = "split"
    sessions: Literal["regular", "all"] = "all"
    start: int
    end: int
    k: int = Field(default=5, ge=2, le=50)  # pivot window
    kinds: list[Kind] = Field(
        default_factory=lambda: list(PATTERN_KINDS), max_length=len(PATTERN_KINDS)
    )
    horizon: int = Field(default=20, ge=1, le=100)  # bars of the outcome window


class PatternsResponse(BaseModel):
    detections: list[Detection]
    history: list[HistoryRow]
    rules: dict[str, str]
    definitions_version: str
    evidence: EvidenceMeta


class MtfBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    instrument_id: int
    source: str | None = None  # default: each timeframe's primary dataset
    adjust: Literal["raw", "split"] = "split"
    sessions: Literal["regular", "all"] = "all"
    timeframes: list[Timeframe] | None = Field(default=None, max_length=9)  # default: all


class CorrelationBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    instrument_ids: list[int] = Field(min_length=2, max_length=12)  # the first is the base
    tf: Timeframe
    adjust: Literal["raw", "split"] = "split"
    sessions: Literal["regular", "all"] = "all"
    start: int
    end: int
    window: int = Field(default=60, ge=10, le=500)  # rolling and recent/prior length, returns
    benchmark_id: int | None = None  # default: the second instrument
    sources: dict[int, str] | None = None  # default: each dataset's primary source


class CorrelationResponse(CorrelationCore):
    definitions_version: str
    evidence: list[EvidenceMeta]  # one per instrument, in `instrument_ids` order


class RegimesBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    instrument_id: int
    tf: Timeframe
    source: str | None = None
    adjust: Literal["raw", "split"] = "split"
    sessions: Literal["regular", "all"] = "all"
    start: int
    end: int


class RegimesResponse(RegimesCore):
    definitions_version: str
    evidence: EvidenceMeta


class TaskStarted(BaseModel):
    task_id: str


class ScanStarted(TaskStarted):
    reused: bool  # an active scan asking the same question was returned instead
    resumed: bool  # that scan was paused and has been resumed


class CacheCleared(BaseModel):
    cleared_bytes: int


@router.get("/indicators")
def list_indicators() -> list[IndicatorDef]:
    return list(REGISTRY.values())


def _dataset(
    ctx: EngineContext, instrument_id: int, tf: str, source: str | None
) -> tuple[str, str, bool]:
    """(source, volume_scope, history_floor_set) of an instrument's dataset. Blocking."""
    instrument = ctx.instruments.get(instrument_id)  # 404 for an unknown id
    coverage = ctx.coverage.get(instrument_id)
    named = source is not None
    if source is None:
        source = next((c.source for c in coverage if c.timeframe == tf and c.is_primary), None)
    dataset = next((c for c in coverage if c.timeframe == tf and c.source == source), None)
    if source is None or dataset is None:
        raise _NoData(
            f"There are no {tf} bars for {instrument.symbol}"
            + (f" from {source}." if named else " yet."),
            hint="Sync this timeframe or import a file.",
        )
    floor = ctx.coverage.history_floor(instrument_id, tf, source)
    return source, dataset.volume_scope, floor is not None


def _resolve(
    ctx: EngineContext,
    body: SeriesBody | StatsBody | LevelsBody | PatternsBody | RegimesBody,
) -> tuple[str, str, bool]:
    """(source, volume_scope, history_floor_set) for the requested dataset. Blocking."""
    return _dataset(ctx, body.instrument_id, body.tf, body.source)


def _provisional(
    ctx: EngineContext,
    body: SeriesBody | StatsBody | LevelsBody | PatternsBody | RegimesBody,
    floor_set: bool,
) -> bool:
    return _tf_provisional(ctx, body.instrument_id, body.tf, floor_set)


def _tf_provisional(ctx: EngineContext, instrument_id: int, tf: str, floor_set: bool) -> bool:
    if floor_set:
        return True
    return any(
        r.params.get("instrument_id") == instrument_id and r.params.get("tf") == tf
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


def _patterns_work(
    ctx: EngineContext, req: SeriesRequest, body: PatternsBody, scope: str, provisional: bool
) -> PatternsResponse:
    page, flags = ctx.analysis.read_window(req)
    bars = _stat_bars(page, flags)
    core = compute_patterns(
        bars, tf=body.tf, k=body.k, kinds=list(dict.fromkeys(body.kinds)), horizon=body.horizon
    )
    notes = [
        f"Pivots use {body.k} bars each side; outcomes look {body.horizon} bars past the "
        "confirming bar."
    ]
    notes += PATTERN_NOTES
    notes.append(f"Volume scope of this dataset: {scope.replace('_', ' ')}.")
    evidence = _window_evidence(req, scope, provisional, bars.ts, flags, notes)
    return PatternsResponse(
        detections=core.detections,
        history=core.history,
        rules={kd: PATTERN_RULES[kd] for kd in PATTERN_KINDS if kd in body.kinds},
        definitions_version=PATTERNS_VERSION,
        evidence=evidence,
    )


@router.post("/patterns", response_model=PatternsResponse)
async def post_patterns(body: PatternsBody, ctx: Ctx) -> Response:
    """Chart patterns of one bounded window with their measured history. Inline only, never
    cached."""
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
        result = await asyncio.to_thread(_patterns_work, ctx, req, body, scope, provisional)
    text = json.dumps(result.model_dump(mode="json"), allow_nan=False)
    return Response(text, media_type="application/json")


def _by_length(tfs: set[str]) -> list[str]:
    return sorted(tfs, key=lambda tf: TF_MS[tf], reverse=True)


def _mtf_work(ctx: EngineContext, body: MtfBody) -> MtfResponse:
    instrument = ctx.instruments.get(body.instrument_id)  # 404 for an unknown id
    available = ctx.analysis.datasets(body.instrument_id, body.source)
    if not available:
        raise _NoData(
            f"There are no bars for {instrument.symbol} yet"
            + (f" from {body.source}." if body.source else "."),
            hint="Sync a timeframe or import a file.",
        )
    wanted = list(dict.fromkeys(body.timeframes)) if body.timeframes is not None else None
    chosen = [tf for tf in available if wanted is None or tf in wanted]
    has_bars = {c.timeframe for c in ctx.coverage.get(body.instrument_id) if c.bar_count > 0}

    def missing(tf: str) -> Omitted:
        # with no source named only the primary dataset of a timeframe is read
        non_primary = body.source is None and tf in has_bars
        return Omitted(tf=tf, reason="no primary dataset" if non_primary else "no data")

    omitted = [
        missing(tf)
        for tf in (wanted if wanted is not None else _by_length(has_bars - set(available)))
        if tf not in available
    ]
    series: list[MtfSeries] = []
    ts_all: list[NDArray[np.int64]] = []
    flag_all: list[NDArray[np.uint8]] = []
    for tf in chosen:
        cov = available[tf]
        page, flags = ctx.analysis.read_latest(
            body.instrument_id, tf, cov.source,
            adjust=body.adjust, sessions=body.sessions, n=WINDOW_BARS,
        )  # fmt: skip
        if page.num_rows == 0:
            omitted.append(Omitted(tf=tf, reason="no data"))
            continue
        floor_set = ctx.coverage.history_floor(body.instrument_id, tf, cov.source) is not None
        mask = GAP_BIT
        for b in KIND_BITS.values():
            mask |= b
        series.append(
            MtfSeries(
                tf=tf,
                source=cov.source,
                bars=_stat_bars(page, flags),
                flagged_bars=int(((flags & mask) != 0).sum()),
                provisional=_tf_provisional(ctx, body.instrument_id, tf, floor_set),
            )
        )
        ts_all.append(series[-1].bars.ts)
        flag_all.append(flags)
    rows = [summarize(s) for s in series]
    scopes = {available[s.tf].volume_scope for s in series}
    flagged: dict[str, int] = {}
    for fl in flag_all:
        for name, bit in {"gap": GAP_BIT, **KIND_BITS}.items():
            flagged[name] = flagged.get(name, 0) + int(((fl & bit) != 0).sum())
    sources = {s.source for s in series}
    any_prov = any(s.provisional for s in series)
    evidence = EvidenceMeta(
        engine_version=fp.ENGINE_VERSION,
        schema_version=CACHE_SCHEMA_VERSION,
        instrument_id=body.instrument_id,
        timeframe=",".join(s.tf for s in series),
        source=next(iter(sources)) if len(sources) == 1 else "primary per timeframe",
        adjust=body.adjust,
        sessions=body.sessions,
        volume_scope=next(iter(scopes)) if len(scopes) == 1 else "unknown",  # type: ignore[arg-type]
        range_start=min((int(t[0]) for t in ts_all), default=None),
        range_end=max((int(t[-1]) for t in ts_all), default=None),
        flagged_counts={k: v for k, v in flagged.items() if v},
        notes=list(MTF_NOTES),
        provisional=Provisional(active=any_prov, message=PROVISIONAL_MESSAGE)
        if any_prov
        else Provisional(),
    )
    return MtfResponse(
        timeframes=rows,
        omitted=omitted,
        agreement=agreement(rows),
        definitions_version=MTF_VERSION,
        evidence=evidence,
    )


@router.post("/mtf", response_model=MtfResponse)
async def post_mtf(body: MtfBody, ctx: Ctx) -> Response:
    """Per-timeframe trend, momentum and volatility of one instrument. Inline only, never
    cached; at most 400 bars per timeframe."""
    specs = validate_specs([Spec(id="sma", params={"n": 50})], tf="1D")
    est_req = SeriesRequest(
        instrument_id=body.instrument_id, tf="1D", source="", adjust=body.adjust,
        sessions=body.sessions, start=0, end=0, specs=tuple(specs),
    )  # fmt: skip
    est = estimate(est_req, ctx.rm.profile.batch_rows, "interactive")
    async with ctx.rm.lease(est):
        result = await asyncio.to_thread(_mtf_work, ctx, body)
    text = json.dumps(result.model_dump(mode="json"), allow_nan=False)
    return Response(text, media_type="application/json")


def _regimes_work(
    ctx: EngineContext, req: SeriesRequest, scope: str, provisional: bool
) -> RegimesResponse:
    page, flags = ctx.analysis.read_window(req)
    bars = _stat_bars(page, flags)
    core = compute_regimes(bars, req.tf)
    notes = [f"Volume scope of this dataset: {scope.replace('_', ' ')}."]
    evidence = _window_evidence(req, scope, provisional, bars.ts, flags, notes)
    return RegimesResponse(
        **core.model_dump(), definitions_version=REGIMES_VERSION, evidence=evidence
    )


@router.post("/regimes", response_model=RegimesResponse)
async def post_regimes(body: RegimesBody, ctx: Ctx) -> Response:
    """Causal trend, volatility, momentum and drawdown labels of one bounded window. Inline
    only, never cached."""
    source, scope, floor_set = await asyncio.to_thread(_resolve, ctx, body)
    specs = validate_specs(
        [
            Spec(id="sma", params={"n": 50}),
            Spec(id="atr", params={"n": 14}),
            Spec(id="roc", params={"n": 12}),
        ],
        tf=body.tf,
    )
    req = SeriesRequest(
        instrument_id=body.instrument_id, tf=body.tf, source=source, adjust=body.adjust,
        sessions=body.sessions, start=body.start, end=body.end, specs=tuple(specs),
    )  # fmt: skip
    await asyncio.to_thread(ctx.analysis.check_window, req)  # refuse before any lease
    provisional = _provisional(ctx, body, floor_set)
    est = estimate(req, ctx.rm.profile.batch_rows, "interactive")
    async with ctx.rm.lease(est):
        result = await asyncio.to_thread(_regimes_work, ctx, req, scope, provisional)
    text = json.dumps(result.model_dump(mode="json"), allow_nan=False)
    return Response(text, media_type="application/json")


def _check_correlation_body(body: CorrelationBody) -> int:
    """The benchmark's id (the second instrument when none is named); plain errors for a
    repeated instrument, a benchmark outside the list and sources for strangers."""
    ids = body.instrument_ids
    if len(set(ids)) != len(ids):
        raise BadParams(
            "An instrument appears more than once in the list.",
            "Pick each instrument once.",
        )
    benchmark = body.benchmark_id if body.benchmark_id is not None else ids[1]
    if benchmark not in ids[1:]:
        raise BadParams(
            "The benchmark must be one of the other instruments in the list.",
            "Choose a benchmark from the comparison instruments, not the base instrument.",
        )
    if body.sources and not set(body.sources) <= set(ids):
        raise BadParams(
            "A source was named for an instrument that is not in the list.",
            "Name sources only for the instruments you are comparing.",
        )
    return benchmark


def _correlation_work(
    ctx: EngineContext, body: CorrelationBody, benchmark: int
) -> CorrelationResponse:
    frames: list[Frame] = []
    classes: list[str] = []
    evidence: list[EvidenceMeta] = []
    for iid in body.instrument_ids:  # one instrument at a time: only ts and close are kept
        instrument = ctx.instruments.get(iid)  # 404 for an unknown id
        source, scope, floor_set = _dataset(ctx, iid, body.tf, (body.sources or {}).get(iid))
        req = SeriesRequest(
            instrument_id=iid, tf=body.tf, source=source, adjust=body.adjust,
            sessions=body.sessions, start=body.start, end=body.end, specs=(),
        )  # fmt: skip
        try:
            page, flags = ctx.analysis.read_window(req)
        except WindowTooLarge as exc:  # say which instrument went over, the range is shared
            raise WindowTooLarge(
                f"{instrument.symbol} holds more than {MAX_WINDOW_BARS:,} {body.tf} bars in "
                "that range.",
                "Ask for a shorter range, or leave out the instrument with the most bars.",
            ) from exc
        ts = page.column("ts").cast(pa.int64()).to_numpy()
        close = page.column("close").to_numpy()
        evidence.append(
            _window_evidence(
                req, scope, _tf_provisional(ctx, iid, body.tf, floor_set), ts, flags, []
            )
        )
        frames.append(Frame(instrument_id=iid, symbol=instrument.symbol, ts=ts, close=close))
        classes.append(instrument.asset_class)
    core = compute_correlation(
        frames, classes, tf=body.tf, window=body.window,
        benchmark=body.instrument_ids.index(benchmark),
    )  # fmt: skip
    return CorrelationResponse(**core.model_dump(), definitions_version=CORR_VERSION,
                               evidence=evidence)  # fmt: skip


@router.post("/correlation", response_model=CorrelationResponse)
async def post_correlation(body: CorrelationBody, ctx: Ctx) -> Response:
    """Correlation, beta and rolling correlation of the aligned returns of 2 to 12
    instruments. Inline only, never cached."""
    benchmark = _check_correlation_body(body)
    specs = validate_specs([Spec(id="sma", params={"n": 50})], tf=body.tf)
    est_req = SeriesRequest(
        instrument_id=body.instrument_ids[0], tf=body.tf, source="", adjust=body.adjust,
        sessions=body.sessions, start=body.start, end=body.end, specs=tuple(specs),
    )  # fmt: skip
    est = estimate(est_req, ctx.rm.profile.batch_rows, "interactive")
    async with ctx.rm.lease(est):
        result = await asyncio.to_thread(_correlation_work, ctx, body, benchmark)
    text = json.dumps(result.model_dump(mode="json"), allow_nan=False)
    return Response(text, media_type="application/json")


def _accepted(task_id: str) -> Response:
    return Response(
        TaskStarted(task_id=task_id).model_dump_json(),
        status_code=202,
        media_type="application/json",
    )


class ScanCaveats(BaseModel):
    flagged_bars: int
    stale_bars: int | None
    provisional: bool
    volume_scope: Literal["single_venue", "consolidated", "unknown"]
    last_ts: int


class ScanHit(BaseModel):
    instrument_id: int
    symbol: str
    features: dict[str, float | int | None]  # counts and times stay integers
    caveats: ScanCaveats


class ScanSkipped(BaseModel):
    instrument_id: int
    symbol: str
    reason: str


class ScanRunConfig(ScanBody):
    """A stored run's request, read back leniently: a key the request model has since dropped
    is ignored, so an old run still opens (a new request is still validated strictly)."""

    model_config = ConfigDict(extra="ignore")


class ScanRun(BaseModel):
    id: int
    created_at: int  # epoch ms: when the scan finished; values are as of then
    status: Literal["completed"]
    config: ScanRunConfig
    matched: int
    scanned: int
    skipped_count: int
    definitions_version: str


class ScanRunDetail(BaseModel):
    run: ScanRun
    hits: list[ScanHit]
    skipped: list[ScanSkipped]
    notes: list[str]


def _json(value: BaseModel | list[BaseModel]) -> Response:
    data = (
        [v.model_dump(mode="json") for v in value]
        if isinstance(value, list)
        else value.model_dump(mode="json")
    )
    # Strict JSON: an undefined number is null, and a NaN slipping through is an error.
    return Response(json.dumps(data, allow_nan=False), media_type="application/json")


def _scan_run(row: ScanRunRow) -> ScanRun:
    return ScanRun(
        id=row.id,
        created_at=row.created_at,
        status="completed",
        config=ScanRunConfig.model_validate(row.config),
        matched=row.matched,
        scanned=row.scanned,
        skipped_count=row.skipped_count,
        definitions_version=row.definitions_version,
    )


@router.get("/scan/features", response_model=list[FeatureDef])
def list_scan_features() -> Response:
    """The scanner's feature registry (id, label, unit, whether it needs volume), so the
    screen never hardcodes it."""
    return _json(list(SCAN_FEATURES.values()))


@router.post("/scan", status_code=202, response_model=ScanStarted)
async def post_scan(body: ScanBody, ctx: Ctx) -> Response:
    """Start a research scan as a background task (202 with its id). Everything is checked
    first, in plain language; one scan runs at a time, so a request while one is active gets
    the active task's id."""
    params = await asyncio.to_thread(prepare_scan, ctx, body)
    started = submit_scan(ctx, params)
    return Response(
        ScanStarted(
            task_id=started.task_id, reused=started.reused, resumed=started.resumed
        ).model_dump_json(),
        status_code=202,
        media_type="application/json",
    )


@router.get("/scan/runs", response_model=list[ScanRun])
async def list_scan_runs(ctx: Ctx) -> Response:
    """The last finished scans, newest first."""
    rows = await asyncio.to_thread(ctx.scans.list_runs)
    return _json([_scan_run(r) for r in rows])


def _scan_detail(ctx: EngineContext, run_id: int) -> ScanRunDetail:
    row = ctx.scans.get_run(run_id)
    if row is None:
        raise NotFound(
            "That scan is no longer stored; only the last 10 are kept.",
            hint="Run the scan again.",
            code="scan.not_found",
        )
    return ScanRunDetail(
        run=_scan_run(row),
        hits=[ScanHit.model_validate(h) for h in ctx.scans.hits(run_id)],
        skipped=[ScanSkipped.model_validate(s) for s in ctx.scans.skipped(run_id)],
        notes=row.notes,
    )


@router.get("/scan/runs/{run_id}", response_model=ScanRunDetail)
async def get_scan_run(run_id: int, ctx: Ctx) -> Response:
    """One finished scan: its rows (as they were when it ran), the instruments it could not
    scan and the notes."""
    return _json(await asyncio.to_thread(_scan_detail, ctx, run_id))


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
