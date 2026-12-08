"""Walk-forward resumes from the stored origin and scores only classified origins."""

from __future__ import annotations

import json
from dataclasses import replace

import numpy as np
import pytest

from quantora_engine.context import EngineContext
from quantora_engine.models.baselines import forecast_baseline
from quantora_engine.models.contract import ForecastEvidence, ForecastRequest
from quantora_engine.models.evaluation import (
    _score,
    evaluation_handler,
    interrupt_abandoned,
    load_series,
    submit_evaluation,
)
from quantora_engine.models.inputs import load_context
from quantora_engine.models.manager import ForecastResult
from quantora_engine.models.metrics import empty_accum, metrics_from
from quantora_engine.tasks.model import TaskInterrupted
from tests.api.seed import add_instrument, seed_bars
from tests.models.test_baselines import _built
from tests.models.test_baselines import _request as _baseline_request
from tests.models.test_manager import _pin, _spec, _until


class _Task:
    def __init__(self) -> None:
        self.states: list[dict[str, object]] = []
        self.result: dict[str, object] | None = None
        self.lease = None

    async def checkpoint(self, state: dict[str, object], *, save: bool = True) -> None:
        self.states.append(state)
        if state["next_index"] == 1:
            raise TaskInterrupted("stopped after the first origin")

    def set_result(self, result: dict[str, object]) -> None:
        self.result = result

    def progress(self, frac: float, msg: str = "") -> None:
        return None


def _request(iid: int, model_id: str, **over: object) -> ForecastRequest:
    data: dict[str, object] = {
        "model_id": model_id,
        "instrument_id": iid,
        "tf": "1m",
        "source": "binance",
        "adjust": "raw",
        "sessions": "all",
        "context_bars": 4,
        "horizon": 2,
        "samples": 4,
        "seed": 11,
        "backend": "cpu",
    }
    data.update(over)
    return ForecastRequest.model_validate(data)


async def test_walk_resumes_at_the_next_origin_and_does_not_reread_the_series(
    ctx: EngineContext, monkeypatch: pytest.MonkeyPatch
) -> None:
    iid = add_instrument(ctx, "BTCUSDT", "crypto")
    seed_bars(ctx, iid, "1m", "binance", 12, step=60_000, session="na", scope="single_venue")
    request = _request(iid, "baseline:drift")
    series_calls = {"n": 0}
    as_ofs: list[int] = []
    real_series = load_series
    real_load = load_context

    def series(ectx: EngineContext, body: ForecastRequest) -> dict[str, object]:
        series_calls["n"] += 1
        return real_series(ectx, body)

    def load(ectx: EngineContext, body: ForecastRequest, spec: object) -> object:
        assert body.as_of is not None
        as_ofs.append(body.as_of)
        return real_load(ectx, body, spec)  # type: ignore[arg-type]

    monkeypatch.setattr("quantora_engine.models.evaluation.load_series", series)
    monkeypatch.setattr("quantora_engine.models.evaluation.load_context", load)
    handler = evaluation_handler(ctx)
    task = _Task()
    with pytest.raises(TaskInterrupted):
        await handler(task, {"request": request.model_dump()})
    assert series_calls["n"] == 1
    first_as_of = as_ofs[0]
    state = task.states[-1]
    assert int(state["next_index"]) == 1
    paused = ctx.forecasts.get_evaluation(str(state["evaluation_id"]))
    assert paused is not None
    assert paused.status == "interrupted"
    stray = forecast_baseline(_baseline_request("baseline:last"), _built([1, 2, 3, 4]), 1)
    ctx.forecasts.save(replace(stray, evaluation_id=paused.id, origin_index=1))
    as_ofs.clear()
    await handler(task, {"request": request.model_dump(), "_checkpoint": state})
    assert series_calls["n"] == 1
    assert first_as_of not in as_ofs
    row = ctx.forecasts.get_evaluation(str(task.result["evaluation_id"]))
    assert row is not None
    assert row.status == "completed"
    assert row.metrics is not None
    assert row.small_sample is True
    assert row.metrics["interval_coverage"] == pytest.approx(1)
    assert row.metrics["interval_low"] is None
    assert row.metrics["interval_high"] is None
    assert row.metrics["mae"] == pytest.approx(0)
    assert row.metrics["calibration"]["calibrated"] is False
    assert row.metrics["elapsed_ms"] >= float(state["elapsed_ms"])
    assert row.metrics["window"]["capped"] is False
    stored = ctx.app_db.execute(
        "SELECT COUNT(*) AS n FROM forecasts WHERE evaluation_id = ?", (row.id,)
    )
    assert int(stored[0]["n"]) == 4


async def test_missing_future_bars_stay_pending(ctx: EngineContext) -> None:
    iid = add_instrument(ctx, "ETHUSDT", "crypto")
    seed_bars(ctx, iid, "1m", "binance", 12, step=120_000, session="na", scope="single_venue")
    task = _Task()
    task.checkpoint = _allow  # type: ignore[method-assign]
    await evaluation_handler(ctx)(
        task, {"request": _request(iid, "baseline:last", samples=1).model_dump()}
    )
    row = ctx.forecasts.get_evaluation(str(task.result["evaluation_id"]))
    assert row is not None and row.metrics is not None
    assert row.metrics["classified_origins"] == 0
    assert row.metrics["pending_origins"] > 0
    assert row.metrics["mae"] is None
    assert row.metrics["interval_coverage"] is None
    assert row.small_sample is True


async def _allow(state: dict[str, object], *, save: bool = True) -> None:
    return None


async def test_a_capped_window_names_the_bars_it_scored(
    ctx: EngineContext, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("quantora_engine.models.evaluation.MAX_LIMIT", 5)
    iid = add_instrument(ctx, "ADAUSDT", "crypto")
    ts = seed_bars(ctx, iid, "1m", "binance", 8, step=60_000, session="na", scope="single_venue")
    task = _Task()
    task.checkpoint = _allow  # type: ignore[method-assign]
    await evaluation_handler(ctx)(
        task, {"request": _request(iid, "baseline:last", samples=1).model_dump()}
    )
    row = ctx.forecasts.get_evaluation(str(task.result["evaluation_id"]))
    assert row is not None and row.metrics is not None
    window = row.metrics["window"]
    assert window["capped"] is True
    assert window["bars"] == 5
    assert window["start_ts"] == ts[3]
    assert window["start_ts"] != ts[0]
    assert row.config["window"]["capped"] is True


def test_an_abandoned_walk_is_marked_interrupted(ctx: EngineContext) -> None:
    ctx.forecasts.create_evaluation("left-running", {"model_id": "baseline:last"})
    ctx.app_db.execute(
        "INSERT INTO tasks (id, type, params, state, priority, progress, notes, checkpoint, "
        "created_at, estimate) VALUES (?, 'forecast_eval', '{}', 'interrupted', 'background', 0, "
        "'[]', ?, ?, ?)",
        (
            "task-left",
            json.dumps({"evaluation_id": "left-running", "next_index": 0}),
            "2026-12-08T10:00:00+00:00",
            json.dumps({"memory_mb": 32, "kind": "io", "priority": "background"}),
        ),
    )
    interrupt_abandoned(ctx)
    row = ctx.forecasts.get_evaluation("left-running")
    assert row is not None
    assert row.status == "interrupted"


async def test_fake_worker_walk_completes(
    ctx: EngineContext, monkeypatch: pytest.MonkeyPatch
) -> None:
    spec = _spec(b"{}", worker="fake")
    _pin(ctx, spec, b"{}", monkeypatch)
    iid = add_instrument(ctx, "SOLUSDT", "crypto")
    seed_bars(ctx, iid, "1m", "binance", 24, step=60_000, session="na", scope="single_venue")
    request = _request(iid, spec.id, context_bars=8, samples=1)
    task_id = submit_evaluation(ctx, request)
    await _until(lambda: ctx.queue.get(task_id).state.finished, timeout=20)
    record = ctx.queue.get(task_id)
    assert record.state.value == "completed", record.error
    assert record.result is not None
    row = ctx.forecasts.get_evaluation(str(record.result["evaluation_id"]))
    assert row is not None
    assert row.status == "completed"
    assert row.metrics is not None
    assert row.metrics["classified_origins"] > 0
    snap = ctx.rm.snapshot()
    assert snap["model_used_mb"] == 0
    assert snap["used_mb"] == 0
    assert snap["active"] == []


def test_quantile_walk_scores_the_half_level_and_names_the_outer_levels() -> None:
    levels = [0.1, 0.5, 0.9]
    values = np.array([[[5.0], [5.0]], [[0.0], [0.0]], [[6.0], [6.0]]], dtype=np.float64)
    actual = np.array([0.0, 0.0], dtype=np.float64)
    for samples in (10, 50):
        evidence = ForecastEvidence(
            engine_version="0.1.0",
            instrument_id=1,
            timeframe="1m",
            source="binance",
            adjust="raw",
            sessions="all",
            volume_scope="single_venue",
            context_bars=4,
            context_hash="abc",
            volume_used=False,
            volume_reason="This model reads the close only, so volume was left out.",
            missing_volume_bars=0,
            caveats=["These are quantile levels from a model."],
            requested_id="chronos-bolt-small",
            used_id="chronos-bolt-small",
            backend_used="cpu",
            quantile_levels=list(levels),
        )
        result = ForecastResult(
            "run",
            "chronos-bolt-small",
            "chronos-bolt-small",
            evidence,
            values,
            channels=["close"],
            distribution="quantiles",
            request={"samples": samples},
        )
        accum = empty_accum()
        _score(accum, result, actual, 1.0)
        metrics = metrics_from(accum, evaluation_id="walk", step=2, elapsed_ms=1.0)
        assert metrics["mae"] == 0
        assert metrics["interval_low"] == 0.1
        assert metrics["interval_high"] == 0.9
