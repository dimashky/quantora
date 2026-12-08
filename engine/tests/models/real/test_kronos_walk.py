"""One real Kronos walk. Marked `model` and skipped without the worker and the weight cache."""

from __future__ import annotations

import pytest

from quantora_engine.context import EngineContext
from quantora_engine.models.contract import ForecastRequest
from quantora_engine.models.evaluation import submit_evaluation
from tests.models.test_manager import _until

pytestmark = pytest.mark.model


async def test_kronos_walk_stays_uncalibrated(kronos_ctx: tuple[EngineContext, int]) -> None:
    ctx, instrument_id = kronos_ctx
    request = ForecastRequest(
        model_id="kronos-base",
        instrument_id=instrument_id,
        tf="1h",
        source="binance",
        adjust="raw",
        sessions="all",
        context_bars=112,
        horizon=16,
        samples=1,
        seed=7,
        backend="cpu",
    )
    task_id = submit_evaluation(ctx, request)
    await _until(lambda: ctx.queue.get(task_id).state.finished, timeout=180)
    record = ctx.queue.get(task_id)
    assert record.state.value == "completed", record.error
    assert record.result is not None
    row = ctx.forecasts.get_evaluation(str(record.result["evaluation_id"]))
    assert row is not None and row.metrics is not None
    assert row.status == "completed"
    assert row.small_sample is True
    assert row.metrics["classified_origins"] == 1
    assert row.metrics["interval_coverage"] is None
    assert row.metrics["calibration"]["calibrated"] is False
