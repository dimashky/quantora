"""forecast_run: one forecast under a small io lease. A restart does not continue it."""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import Awaitable, Callable
from typing import TYPE_CHECKING, Any

import numpy as np

from quantora_engine.models.catalog import get_spec
from quantora_engine.models.contract import ForecastRequest
from quantora_engine.models.inputs import load_context
from quantora_engine.resources.manager import ResourceEstimate

if TYPE_CHECKING:
    from quantora_engine.context import EngineContext
    from quantora_engine.tasks.queue import TaskContext

FORECAST_TASK = "forecast_run"
FORECAST_ESTIMATE = ResourceEstimate(32, "io", "background")


def submit_forecast(
    ectx: EngineContext, request: ForecastRequest, values: np.ndarray, channels: list[str]
) -> str:
    """Queue a forecast. There is no public route; tests and later phases call this."""
    key = uuid.uuid4().hex
    ectx.models.stash(key, values, channels)
    return ectx.queue.submit(
        FORECAST_TASK,
        {"key": key, "request": request.model_dump()},
        "background",
        FORECAST_ESTIMATE,
    )


def submit_forecast_request(ectx: EngineContext, request: ForecastRequest) -> str:
    """Queue a forecast that reads its context from the store. No public route."""
    return ectx.queue.submit(
        FORECAST_TASK,
        {"request": request.model_dump()},
        "background",
        FORECAST_ESTIMATE,
    )


def forecast_handler(
    ectx: EngineContext,
) -> Callable[[TaskContext, dict[str, Any]], Awaitable[None]]:
    async def handler(task: TaskContext, params: dict[str, Any]) -> None:
        request = ForecastRequest.model_validate(params["request"])
        if "key" in params:
            values, channels = ectx.models.pop_input(str(params["key"]))
            result = await ectx.models.forecast(request, values, channels, run_lease=task.lease)
        else:
            spec = get_spec(request.model_id)
            built = await asyncio.to_thread(load_context, ectx, request, spec)
            result = await ectx.models.forecast_input(
                request, built, list(spec.channels), run_lease=task.lease
            )
        saved = await ectx.models.sink.save(result)
        task.set_result({"run_id": saved})

    return handler
