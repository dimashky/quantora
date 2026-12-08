"""Forecast rows, retention, and outcomes joined at read time."""

from __future__ import annotations

import json
from dataclasses import replace

import numpy as np
import pyarrow as pa
import pytest
from pydantic import ValidationError

from quantora_engine.context import EngineContext
from quantora_engine.data.bars import merge_bars
from quantora_engine.models.baselines import forecast_baseline
from quantora_engine.models.contract import ForecastEvidence, ForecastRequest
from quantora_engine.models.errors import ModelError
from quantora_engine.models.inputs import build_model_input, load_context
from quantora_engine.store import forecasts as forecast_mod
from tests.api.seed import add_instrument, seed_bars
from tests.models.test_baselines import _built, _request


def test_calibrated_without_an_evaluation_id_is_rejected() -> None:
    with pytest.raises(ValidationError):
        ForecastEvidence.model_validate(
            {
                "engine_version": "0.1.0",
                "instrument_id": 1,
                "timeframe": "1m",
                "source": "binance",
                "adjust": "raw",
                "sessions": "all",
                "volume_scope": "single_venue",
                "context_bars": 4,
                "context_hash": "abc",
                "volume_used": False,
                "volume_reason": "Volume was omitted.",
                "missing_volume_bars": 0,
                "caveats": ["A note."],
                "requested_id": "baseline:last",
                "used_id": "baseline:last",
                "backend_used": "cpu",
                "calibrated": True,
            }
        )


def test_unknown_evaluation_id_is_rejected(ctx: EngineContext) -> None:
    result = forecast_baseline(_request("baseline:last"), _built([1, 2, 3, 4]), 1)
    bad = replace(
        result,
        evidence=result.evidence.model_copy(
            update={"calibrated": True, "evaluation_id": "missing"}
        ),
    )
    with pytest.raises(ModelError) as caught:
        ctx.forecasts.save(bad)
    assert caught.value.code == "models.unknown"
    assert ctx.forecasts.get(result.run_id) is None


def test_interactive_history_keeps_the_last_200(ctx: EngineContext) -> None:
    first = ""
    for index in range(forecast_mod.KEEP_INTERACTIVE + 1):
        result = forecast_baseline(
            _request("baseline:last", seed=index), _built([1, 2, 3, float(index)]), 1
        )
        saved = ctx.forecasts.save(result)
        if index == 0:
            first = saved
    rows = ctx.forecasts.list_interactive()
    assert len(rows) == forecast_mod.KEEP_INTERACTIVE
    assert ctx.forecasts.get(first) is None
    assert rows[0].id != first


def test_clear_audits_and_leaves_evaluation_rows(ctx: EngineContext) -> None:
    interactive = forecast_baseline(_request("baseline:last"), _built([1, 2, 3, 4]), 1)
    ctx.forecasts.save(interactive)
    ctx.forecasts.create_evaluation("eval-1", {"model_id": "baseline:last"})
    kept = forecast_baseline(_request("baseline:ma"), _built([1, 2, 3, 4]), 1)
    ctx.forecasts.save(replace(kept, evaluation_id="eval-1"))
    deleted = ctx.forecasts.clear_interactive()
    assert deleted == 1
    assert ctx.forecasts.get(interactive.run_id) is None
    assert ctx.forecasts.get(kept.run_id) is not None
    assert ctx.forecasts.get_evaluation("eval-1") is not None
    audit = ctx.app_db.execute(
        "SELECT kind, action FROM audit_log WHERE kind = 'forecasts' AND action = 'clear'"
    )
    assert len(audit) == 1


def test_evaluation_byte_cap_keeps_origins_it_already_stored(
    ctx: EngineContext, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(forecast_mod, "MAX_FORECAST_BYTES", 48)
    ctx.forecasts.create_evaluation("eval-cap", {"model_id": "baseline:last"})
    first = forecast_baseline(_request("baseline:last"), _built([1, 2, 3, 4], volume=True), 1)
    ctx.forecasts.save(replace(first, evaluation_id="eval-cap"))
    second = forecast_baseline(
        _request("baseline:last", seed=2), _built([1, 2, 3, 5], volume=True), 1
    )
    with pytest.raises(ModelError) as caught:
        ctx.forecasts.save(replace(second, evaluation_id="eval-cap"))
    assert caught.value.code == "models.history_full"
    assert ctx.forecasts.get(first.run_id) is not None
    assert ctx.forecasts.get(second.run_id) is None


def test_evaluations_keep_the_last_10(ctx: EngineContext) -> None:
    ctx.forecasts.create_evaluation("still-running", {"n": -1})
    kept_id = ""
    for index in range(forecast_mod.KEEP_EVALUATIONS + 1):
        evaluation_id = f"e{index}"
        ctx.forecasts.create_evaluation(evaluation_id, {"n": index})
        result = forecast_baseline(_request("baseline:last", seed=index), _built([1, 2, 3, 4]), 1)
        saved = ctx.forecasts.save(replace(result, evaluation_id=evaluation_id))
        ctx.forecasts.update_evaluation(
            evaluation_id,
            status="completed",
            origin_index=1,
            metrics={"mae": 0.0},
            small_sample=True,
        )
        if index == 0:
            kept_id = saved
    assert ctx.forecasts.get_evaluation("e0") is None
    assert ctx.forecasts.get(kept_id) is None
    running = ctx.forecasts.get_evaluation("still-running")
    assert running is not None
    assert running.status == "running"
    assert ctx.forecasts.get_evaluation(f"e{forecast_mod.KEEP_EVALUATIONS}") is not None


def test_commit_origin_writes_the_forecast_and_the_cursor_together(ctx: EngineContext) -> None:
    ctx.app_db.execute(
        "INSERT INTO tasks (id, type, params, state, priority, progress, notes, checkpoint, "
        "created_at, estimate) VALUES (?, 'forecast_eval', '{}', 'running', 'background', 0, "
        "'[]', ?, ?, ?)",
        (
            "task-origin",
            json.dumps({"next_index": 0}),
            "2026-12-08T10:00:00+00:00",
            json.dumps({"memory_mb": 32, "kind": "io", "priority": "background"}),
        ),
    )
    ctx.forecasts.create_evaluation("eval-origin", {"model_id": "baseline:last"})
    result = forecast_baseline(_request("baseline:last"), _built([1, 2, 3, 4]), 1)
    stored = replace(result, evaluation_id="eval-origin", origin_index=0)
    ctx.forecasts.commit_origin(
        stored,
        task_id="task-origin",
        checkpoint={"evaluation_id": "eval-origin", "next_index": 1, "accum": {}, "elapsed_ms": 0},
        metrics={"mae": 0.0, "small_sample": True},
        small_sample=True,
        next_index=1,
    )
    row = ctx.app_db.execute("SELECT checkpoint FROM tasks WHERE id = 'task-origin'")
    assert json.loads(row[0]["checkpoint"])["next_index"] == 1
    assert ctx.forecasts.get(stored.run_id) is not None
    missing = forecast_baseline(_request("baseline:last", seed=2), _built([1, 2, 3, 5]), 1)
    with pytest.raises(ModelError) as caught:
        ctx.forecasts.commit_origin(
            replace(missing, evaluation_id="missing-eval", origin_index=0),
            task_id="task-origin",
            checkpoint={"next_index": 9},
            metrics={"mae": 1.0},
            small_sample=True,
            next_index=9,
        )
    assert caught.value.code == "models.unknown"
    again = ctx.app_db.execute("SELECT checkpoint FROM tasks WHERE id = 'task-origin'")
    assert json.loads(again[0]["checkpoint"])["next_index"] == 1
    assert ctx.forecasts.get(missing.run_id) is None


def test_save_rejects_a_non_finite_value(ctx: EngineContext) -> None:
    result = forecast_baseline(_request("baseline:last"), _built([1, 2, 3, 4]), 1)
    values = np.array(result.values, dtype=np.float32).copy()
    values[0, 0, 0] = np.nan
    with pytest.raises(ModelError) as caught:
        ctx.forecasts.save(replace(result, values=values))
    assert caught.value.code == "models.bad_output"
    assert ctx.forecasts.get(result.run_id) is None


def test_a_later_bar_does_not_change_the_context_or_the_stored_forecast(ctx: EngineContext) -> None:
    iid = add_instrument(ctx, "BTCUSDT", "crypto")
    ts = seed_bars(ctx, iid, "1m", "binance", 8, step=60_000, session="na", scope="single_venue")
    request = ForecastRequest(
        model_id="baseline:last",
        instrument_id=iid,
        tf="1m",
        source="binance",
        adjust="raw",
        sessions="all",
        as_of=ts[3],
        context_bars=4,
        horizon=2,
        samples=1,
        seed=3,
        backend="cpu",
    )
    from quantora_engine.models.baselines import baseline_spec

    first = load_context(ctx, request, baseline_spec(request.model_id))
    stored = forecast_baseline(request, first, 1)
    ctx.forecasts.save(stored)
    page = pa.table(
        {
            "ts": pa.array([ts[6]], pa.int64()).cast(pa.timestamp("ms", tz="UTC")),
            "open": [50.0],
            "high": [51.0],
            "low": [49.0],
            "close": [50.0],
            "volume": [1000.0],
            "session": ["na"],
        }
    )
    merge_bars(ctx.market_db, iid, "1m", "binance", page)
    second = load_context(ctx, request, baseline_spec(request.model_id))
    again = forecast_baseline(request, second, 1)
    assert second.context_hash == first.context_hash
    assert again.values.tolist() == stored.values.tolist()
    row = ctx.forecasts.get(stored.run_id)
    assert row is not None and row.values is not None and row.ts_future is not None
    before = row.values.tobytes()
    future_ts = int(row.ts_future[0])
    revised = pa.table(
        {
            "ts": pa.array([future_ts], pa.int64()).cast(pa.timestamp("ms", tz="UTC")),
            "open": [80.0],
            "high": [81.0],
            "low": [79.0],
            "close": [80.0],
            "volume": [1000.0],
            "session": ["na"],
        }
    )
    merge_bars(ctx.market_db, iid, "1m", "binance", revised)
    joined = ctx.forecasts.get(stored.run_id)
    assert joined is not None and joined.values is not None
    assert joined.values.tobytes() == before
    from quantora_engine.api.routes.forecasts import _outcomes

    outcomes = _outcomes(ctx, joined, joined.ts_future)
    assert outcomes[0]["close"] == 80.0
    assert outcomes[0]["pending"] is False


def test_build_model_input_drops_bars_after_as_of() -> None:
    ts = np.array([1, 2, 3], dtype=np.int64)
    values = np.arange(15, dtype=np.float64).reshape(3, 5)
    built = build_model_input(
        ts,
        values,
        np.zeros(3, dtype=np.uint8),
        as_of=2,
        context_bars=4,
        future_ts=np.array([3], dtype=np.int64),
        volume_mode="omit",
    )
    assert built.ts_context.tolist() == [1, 2]
    assert built.context_hash != ""
