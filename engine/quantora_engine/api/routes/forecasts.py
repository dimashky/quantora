"""Stored forecasts and walk-forward evaluations."""

from __future__ import annotations

import asyncio
from typing import Any, Literal, cast

import numpy as np
import pyarrow as pa
from fastapi import APIRouter
from pydantic import BaseModel, ConfigDict

from quantora_engine.api.deps import Ctx
from quantora_engine.core.errors import NotFound
from quantora_engine.data.bars import read_bars
from quantora_engine.models.baselines import is_baseline
from quantora_engine.models.catalog import get_spec
from quantora_engine.models.contract import ForecastRequest
from quantora_engine.models.errors import ModelError
from quantora_engine.models.evaluation import submit_evaluation
from quantora_engine.models.metrics import join_outcomes
from quantora_engine.models.task import submit_forecast_request
from quantora_engine.store.forecasts import EvaluationRow, ForecastRow

router = APIRouter(tags=["forecasts"])


class ForecastSummary(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: str
    created_at: int
    model_id: str
    model_name: str
    distribution: str
    channels: list[str]
    n: int
    h: int
    c: int
    checksum: str
    instrument_id: int
    tf: str
    source: str | None = None


class OutcomePoint(BaseModel):
    model_config = ConfigDict(extra="forbid")
    ts: int
    close: float | None
    pending: bool


class ForecastDetail(ForecastSummary):
    request: dict[str, Any]
    evidence: dict[str, Any]
    timings: dict[str, Any]
    resources: dict[str, Any]
    ts_future: list[int]
    values: list[list[list[float]]]
    outcomes: list[OutcomePoint]


class TaskAccepted(BaseModel):
    model_config = ConfigDict(extra="forbid")
    task_id: str


class ForecastsCleared(BaseModel):
    model_config = ConfigDict(extra="forbid")
    deleted: int


class EvaluationBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: str
    created_at: int
    status: str
    origin_index: int
    small_sample: bool
    config: dict[str, Any]
    metrics: dict[str, Any] | None
    forecast_ids: list[str]


def _summary(row: ForecastRow) -> ForecastSummary:
    request = row.request
    raw_source = request.get("source")
    return ForecastSummary(
        id=row.id,
        created_at=row.created_at,
        model_id=row.model_id,
        model_name=row.model_name,
        distribution=row.distribution,
        channels=row.channels,
        n=row.n,
        h=row.h,
        c=row.c,
        checksum=row.checksum,
        instrument_id=int(request.get("instrument_id", 0)),
        tf=str(request.get("tf", "")),
        source=None if raw_source in {None, ""} else str(raw_source),
    )


def _detail(ctx: Any, row: ForecastRow) -> ForecastDetail:
    future = np.zeros(0, dtype=np.int64) if row.ts_future is None else row.ts_future
    values = np.zeros((0, 0, 0), dtype=np.float32) if row.values is None else row.values
    outcomes = _outcomes(ctx, row, future)
    return ForecastDetail(
        **_summary(row).model_dump(),
        request=row.request,
        evidence=row.evidence,
        timings=row.timings or {},
        resources=row.resources or {},
        ts_future=[int(ts) for ts in future],
        values=values.astype(np.float64).tolist(),
        outcomes=[OutcomePoint.model_validate(item) for item in outcomes],
    )


def _outcomes(ctx: Any, row: ForecastRow, future: np.ndarray) -> list[dict[str, object]]:
    if future.size == 0:
        return []
    evidence = row.evidence
    sessions = evidence.get("sessions", "all")
    adjust = evidence.get("adjust", "raw")
    sessions_value: Literal["regular", "all"] = (
        "all" if sessions not in {"regular", "all"} else cast(Literal["regular", "all"], sessions)
    )
    adjust_value: Literal["raw", "split"] = (
        "raw" if adjust not in {"raw", "split"} else cast(Literal["raw", "split"], adjust)
    )
    page = read_bars(
        ctx.market_db,
        int(evidence["instrument_id"]),
        str(evidence["timeframe"]),
        str(evidence["source"]),
        start=int(future[0]),
        end=int(future[-1]),
        sessions=sessions_value,
        adjust=adjust_value,
    )
    found_ts = np.asarray(page.column("ts").cast(pa.int64()).to_numpy(), dtype=np.int64)
    found_close = np.asarray(page.column("close").to_numpy(), dtype=np.float64)
    return join_outcomes(future, found_ts, found_close)


def _evaluation(row: EvaluationRow, forecast_ids: list[str]) -> EvaluationBody:
    return EvaluationBody(
        id=row.id,
        created_at=row.created_at,
        status=row.status,
        origin_index=row.origin_index,
        small_sample=row.small_sample,
        config=row.config,
        metrics=row.metrics,
        forecast_ids=forecast_ids,
    )


@router.get("/forecasts", response_model=list[ForecastSummary])
async def list_forecasts(ctx: Ctx) -> list[ForecastSummary]:
    rows = await asyncio.to_thread(ctx.forecasts.list_interactive)
    return [_summary(row) for row in rows]


@router.get("/forecasts/{forecast_id}", response_model=ForecastDetail)
async def get_forecast(forecast_id: str, ctx: Ctx) -> ForecastDetail:
    row = await asyncio.to_thread(ctx.forecasts.get, forecast_id)
    if row is None:
        raise NotFound("That forecast is not stored.", hint="Run it again.")
    return await asyncio.to_thread(_detail, ctx, row)


@router.post("/forecasts", status_code=202, response_model=TaskAccepted)
async def create_forecast(body: ForecastRequest, ctx: Ctx) -> TaskAccepted:
    if not is_baseline(body.model_id):
        get_spec(body.model_id)
    task_id = submit_forecast_request(ctx, body)
    return TaskAccepted(task_id=task_id)


@router.post("/forecasts/clear", response_model=ForecastsCleared)
async def clear_forecasts(ctx: Ctx) -> ForecastsCleared:
    deleted = await asyncio.to_thread(ctx.forecasts.clear_interactive)
    return ForecastsCleared(deleted=deleted)


@router.post("/evaluations", status_code=202, response_model=TaskAccepted)
async def create_evaluation(body: ForecastRequest, ctx: Ctx) -> TaskAccepted:
    if not body.source:
        raise ModelError(
            "request.invalid",
            "Name the source this evaluation reads.",
            "An evaluation reads one stored source.",
            status=422,
        )
    if not is_baseline(body.model_id):
        get_spec(body.model_id)
    return TaskAccepted(task_id=submit_evaluation(ctx, body))


@router.get("/evaluations", response_model=list[EvaluationBody])
async def list_evaluations(ctx: Ctx) -> list[EvaluationBody]:
    def load() -> list[EvaluationBody]:
        rows = ctx.forecasts.list_evaluations()
        return [_evaluation(row, ctx.forecasts.forecast_ids(row.id)) for row in rows]

    return await asyncio.to_thread(load)


@router.get("/evaluations/{evaluation_id}", response_model=EvaluationBody)
async def get_evaluation(evaluation_id: str, ctx: Ctx) -> EvaluationBody:
    row = await asyncio.to_thread(ctx.forecasts.get_evaluation, evaluation_id)
    if row is None:
        raise NotFound("That evaluation is not stored.", hint="Start it again.")
    forecast_ids = await asyncio.to_thread(ctx.forecasts.forecast_ids, evaluation_id)
    return _evaluation(row, forecast_ids)
