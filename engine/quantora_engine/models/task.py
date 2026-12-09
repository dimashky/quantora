"""forecast_run: one forecast under a small io lease. A restart does not continue it."""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import Awaitable, Callable
from typing import TYPE_CHECKING, Any

import numpy as np

from quantora_engine.models.baselines import baseline_spec, forecast_baseline, is_baseline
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
    """Queue a forecast that reads its context from the store."""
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
        task.progress(0.08, "Reading the stored bars.")
        if is_baseline(request.model_id):
            spec = baseline_spec(request.model_id)
            if "key" in params:
                values, _channels = ectx.models.pop_input(str(params["key"]))
                from quantora_engine.models.manager import prepare_input

                built = prepare_input(request, values)
            else:
                built = await asyncio.to_thread(load_context, ectx, request, spec)
            samples = request.samples or ectx.rm.profile.default_samples
            task.progress(0.35, "Running the model.")
            result = forecast_baseline(request, built, samples)
        elif "key" in params:
            values, channels = ectx.models.pop_input(str(params["key"]))
            task.progress(0.35, "Running the model.")
            result = await ectx.models.forecast(request, values, channels, run_lease=task.lease)
        else:
            spec_model = get_spec(request.model_id)
            built = await asyncio.to_thread(load_context, ectx, request, spec_model)
            task.progress(0.35, "Running the model.")
            result = await ectx.models.forecast_input(
                request, built, list(spec_model.channels), run_lease=task.lease
            )
        task.progress(0.92, "Saving the forecast.")
        saved = await ectx.models.sink.save(result)
        task.set_result({"run_id": saved})

    return handler
