"""Walk-forward evaluation. One task, one io lease, a checkpoint between origins.

Each origin and the resume cursor commit together. A crash cannot leave a forecast row
ahead of the cursor the next start will read.
"""

from __future__ import annotations

import asyncio
import json
import time
import uuid
from typing import Any

import numpy as np
import pyarrow as pa

from quantora_engine.data.bars import MAX_LIMIT, read_bars
from quantora_engine.models.baselines import baseline_spec, forecast_baseline, is_baseline
from quantora_engine.models.catalog import get_spec
from quantora_engine.models.contract import ForecastRequest
from quantora_engine.models.errors import ModelError
from quantora_engine.models.inputs import load_context
from quantora_engine.models.manager import ForecastResult
from quantora_engine.models.metrics import add_origin, empty_accum, metrics_from, origin_indexes
from quantora_engine.resources.manager import ResourceEstimate
from quantora_engine.tasks.model import TaskCancelled, TaskInterrupted
from quantora_engine.tasks.queue import CHECKPOINT_PARAM, TaskContext

EVAL_TASK = "forecast_eval"
EVAL_ESTIMATE = ResourceEstimate(32, "io", "background")

WINDOW_CAPPED = "This walk scored the latest stored bars in this window. Older bars were left out."
WINDOW_FULL = "This walk scored every stored bar of this source."


def submit_evaluation(ectx: Any, request: ForecastRequest) -> str:
    """Queue a walk-forward run. The route returns the task id."""
    return str(
        ectx.queue.submit(
            EVAL_TASK,
            {"request": request.model_dump()},
            "background",
            EVAL_ESTIMATE,
        )
    )


def interrupt_abandoned(ectx: Any) -> None:
    """A walk still marked running after its task was left in flight becomes interrupted."""
    rows = ectx.app_db.execute(
        "SELECT checkpoint FROM tasks WHERE type = ? AND state = 'interrupted'",
        (EVAL_TASK,),
    )
    for row in rows:
        raw = row["checkpoint"]
        if not raw:
            continue
        try:
            body = json.loads(raw)
        except json.JSONDecodeError:
            continue
        evaluation_id = body.get("evaluation_id") if isinstance(body, dict) else None
        if isinstance(evaluation_id, str):
            ectx.forecasts.set_status(evaluation_id, "interrupted", only_if="running")


def evaluation_handler(ectx: Any) -> Any:
    async def handler(task: TaskContext, params: dict[str, Any]) -> None:
        request = ForecastRequest.model_validate(params["request"])
        task_id = getattr(task, "task_id", None)
        if not isinstance(task_id, str):
            task_id = None
        stored = params.get(CHECKPOINT_PARAM)
        fresh = not (isinstance(stored, dict) and stored.get("evaluation_id"))
        if fresh:
            snapshot = await asyncio.to_thread(load_series, ectx, request)
            evaluation_id = uuid.uuid4().hex
            next_index = 0
            accum = empty_accum()
            prior = 0.0
        else:
            assert isinstance(stored, dict)
            evaluation_id = str(stored["evaluation_id"])
            next_index = int(stored["next_index"])
            accum = dict(stored["accum"])
            prior = float(stored.get("elapsed_ms") or 0.0)
            raw_snapshot = stored.get("snapshot")
            if isinstance(raw_snapshot, dict):
                snapshot = raw_snapshot
            else:
                found = await asyncio.to_thread(ectx.forecasts.snapshot, evaluation_id)
                if not isinstance(found, dict):
                    raise ModelError(
                        "models.unknown",
                        "That evaluation is not stored.",
                        "Start the evaluation again.",
                        status=404,
                    )
                snapshot = found
            await asyncio.to_thread(ectx.forecasts.drop_from, evaluation_id, next_index)
        indexes = origin_indexes(len(snapshot["ts"]), request.context_bars, request.horizon)
        window = _window(snapshot)
        started = time.perf_counter()
        try:
            if fresh:
                cursor = _cursor(evaluation_id, 0, accum, prior)
                await asyncio.to_thread(
                    ectx.forecasts.create_evaluation,
                    evaluation_id,
                    {"request": request.model_dump(), "window": window},
                    snapshot=snapshot,
                    task_id=task_id,
                    checkpoint=cursor,
                )
                await task.checkpoint({**cursor, "snapshot": snapshot}, save=False)
                if window["capped"]:
                    note = getattr(task, "note", None)
                    if note is not None:
                        note(str(window["note"]))
            for position in range(next_index, len(indexes)):
                as_of = int(snapshot["ts"][indexes[position]])
                result, actual, last_close = await _one_origin(
                    ectx, task, request, as_of, snapshot, evaluation_id
                )
                if actual is None:
                    accum["pending"] = int(accum["pending"]) + 1
                else:
                    _score(accum, result, actual, last_close)
                elapsed = prior + (time.perf_counter() - started) * 1000
                body = _metrics(accum, evaluation_id, request.horizon, elapsed, window)
                nxt = position + 1
                result.origin_index = position
                cursor = _cursor(evaluation_id, nxt, accum, elapsed)
                await asyncio.to_thread(
                    ectx.forecasts.commit_origin,
                    result,
                    task_id=task_id,
                    checkpoint=cursor,
                    metrics=body,
                    small_sample=bool(body["small_sample"]),
                    next_index=nxt,
                )
                task.progress(
                    nxt / len(indexes) if indexes else 1.0, f"Origin {nxt} of {len(indexes)}"
                )
                await task.checkpoint({**cursor, "snapshot": snapshot}, save=False)
            elapsed = prior + (time.perf_counter() - started) * 1000
            body = _metrics(accum, evaluation_id, request.horizon, elapsed, window)
            await asyncio.to_thread(
                ectx.forecasts.update_evaluation,
                evaluation_id,
                status="completed",
                origin_index=len(indexes),
                metrics=body,
                small_sample=bool(body["small_sample"]),
            )
            task.set_result({"evaluation_id": evaluation_id})
        except ModelError:
            await asyncio.to_thread(ectx.forecasts.set_status, evaluation_id, "failed")
            raise
        except TaskInterrupted:
            await asyncio.to_thread(ectx.forecasts.set_status, evaluation_id, "interrupted")
            raise
        except TaskCancelled:
            await asyncio.to_thread(ectx.forecasts.set_status, evaluation_id, "cancelled")
            raise
        except Exception:
            await asyncio.to_thread(ectx.forecasts.set_status, evaluation_id, "failed")
            raise

    return handler


def load_series(ectx: Any, request: ForecastRequest) -> dict[str, Any]:
    """The bars the walk is scored against. A resumed walk keeps the copy it already stored.

    The read is the latest `MAX_LIMIT` bars. When older bars exist, the snapshot says so.
    """
    if not request.source:
        raise ModelError(
            "request.invalid",
            "Name the source this evaluation reads.",
            "An evaluation reads one stored source.",
            status=422,
        )
    page = _page(ectx, request, limit=MAX_LIMIT)
    ts = [int(value) for value in page.column("ts").cast(pa.int64()).to_pylist()]
    close = [float(value) for value in page.column("close").to_pylist()]
    capped = False
    if len(ts) >= MAX_LIMIT:
        older = _page(ectx, request, limit=1, before=ts[0])
        capped = older.num_rows > 0
    return {"ts": ts, "close": close, "capped": capped}


def _page(
    ectx: Any, request: ForecastRequest, *, limit: int, before: int | None = None
) -> pa.Table:
    assert request.source is not None
    return read_bars(
        ectx.market_db,
        request.instrument_id,
        request.tf,
        request.source,
        limit=limit,
        before=before,
        sessions=request.sessions,
        adjust=request.adjust,
    )


def _window(snapshot: dict[str, Any]) -> dict[str, Any]:
    ts = snapshot["ts"]
    capped = bool(snapshot.get("capped"))
    return {
        "start_ts": None if not ts else int(ts[0]),
        "end_ts": None if not ts else int(ts[-1]),
        "bars": len(ts),
        "capped": capped,
        "cap": MAX_LIMIT,
        "note": WINDOW_CAPPED if capped else WINDOW_FULL,
    }


def _cursor(
    evaluation_id: str, next_index: int, accum: dict[str, Any], elapsed_ms: float
) -> dict[str, Any]:
    return {
        "evaluation_id": evaluation_id,
        "next_index": next_index,
        "accum": dict(accum),
        "elapsed_ms": elapsed_ms,
    }


def _metrics(
    accum: dict[str, Any],
    evaluation_id: str,
    step: int,
    elapsed_ms: float,
    window: dict[str, Any],
) -> dict[str, Any]:
    body = metrics_from(accum, evaluation_id=evaluation_id, step=step, elapsed_ms=elapsed_ms)
    body["window"] = window
    return body


async def _one_origin(
    ectx: Any,
    task: TaskContext,
    request: ForecastRequest,
    as_of: int,
    snapshot: dict[str, Any],
    evaluation_id: str,
) -> tuple[ForecastResult, np.ndarray | None, float]:
    origin = request.model_copy(update={"as_of": as_of})
    if is_baseline(origin.model_id):
        spec = baseline_spec(origin.model_id)
        samples = 1 if spec.point else (origin.samples or ectx.rm.profile.default_samples)
        built = await asyncio.to_thread(load_context, ectx, origin, spec)
        result = forecast_baseline(origin, built, samples)
    else:
        spec_model = get_spec(origin.model_id)
        samples = origin.samples or ectx.rm.profile.default_samples
        origin = origin.model_copy(update={"samples": samples})
        built = await asyncio.to_thread(load_context, ectx, origin, spec_model)
        result = await ectx.models.forecast_input(
            origin, built, list(spec_model.channels), run_lease=task.lease
        )
    result.evaluation_id = evaluation_id
    lookup = {
        int(ts): float(close) for ts, close in zip(snapshot["ts"], snapshot["close"], strict=True)
    }
    future = result.ts_future if result.ts_future is not None else np.zeros(0, dtype=np.int64)
    actuals: list[float] = []
    for ts in future:
        key = int(ts)
        if key not in lookup:
            return result, None, float(built.ohlcv[-1, _close_at(built.ohlcv.shape[1])])
        actuals.append(lookup[key])
    last = float(built.ohlcv[-1, _close_at(built.ohlcv.shape[1])])
    return result, np.asarray(actuals, dtype=np.float64), last


def _score(
    accum: dict[str, Any], result: ForecastResult, actual: np.ndarray, last_close: float
) -> None:
    channels = result.channels or ["close"]
    index = channels.index("close") if "close" in channels else len(channels) - 1
    closes = np.asarray(result.values[:, :, index], dtype=np.float64)
    interval_low = interval_high = None
    if result.distribution == "quantiles":
        levels = list(result.evidence.quantile_levels or [])
        predicted, lows, highs, interval_low, interval_high = _quantile_view(closes, levels)
    else:
        predicted = np.median(closes, axis=0)
        lows = highs = None
        if closes.shape[0] >= 2:
            lows = closes.min(axis=0)
            highs = closes.max(axis=0)
    elapsed = result.timings.get("forecast_ms") or 0.0
    add_origin(
        accum,
        predicted=predicted,
        actual=actual,
        last_close=last_close,
        lows=lows,
        highs=highs,
        forecast_ms=float(elapsed),
        peak_mb=result.peak_footprint_mb,
        interval_low=interval_low,
        interval_high=interval_high,
    )


def _close_at(width: int) -> int:
    if width >= 4:
        return 3
    return width - 1


def _quantile_view(
    closes: np.ndarray, levels: list[float]
) -> tuple[np.ndarray, np.ndarray | None, np.ndarray | None, float | None, float | None]:
    """Point is the stored level nearest 0.5. Coverage uses the outer stored levels."""
    if not levels or closes.shape[0] != len(levels):
        return np.median(closes, axis=0), None, None, None, None
    point = min(range(len(levels)), key=lambda index: (abs(float(levels[index]) - 0.5), index))
    low = min(range(len(levels)), key=lambda index: (float(levels[index]), index))
    high = max(range(len(levels)), key=lambda index: (float(levels[index]), index))
    return (
        closes[point],
        closes[low],
        closes[high],
        float(levels[low]),
        float(levels[high]),
    )
