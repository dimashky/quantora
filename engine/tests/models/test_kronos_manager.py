"""Kronos load checks, worker command, evidence, and a store-backed forecast run."""

import json
from dataclasses import replace

import numpy as np
import pyarrow as pa
import pytest

from quantora_engine.context import EngineContext
from quantora_engine.data.bars import merge_bars
from quantora_engine.models.catalog import CATALOG
from quantora_engine.models.contract import (
    ForecastRequest,
    context_hash,
    forbidden_forecast_words,
)
from quantora_engine.models.errors import ModelError
from quantora_engine.models.inputs import ModelInput
from quantora_engine.models.registry import worker_command, worker_root
from quantora_engine.models.sizing import SAMPLE_BATCH
from quantora_engine.models.task import submit_forecast_request
from tests.api.seed import add_instrument
from tests.models.test_manager import _pin, _spec


def test_sample_batch_is_one_draw_on_every_profile() -> None:
    assert SAMPLE_BATCH == {"economy": 1, "balanced": 1, "performance": 1}


def test_worker_command_for_kronos_points_at_its_venv() -> None:
    python, args = worker_command(CATALOG["kronos-base"])
    assert python == worker_root("kronos") / ".venv" / "bin" / "python"
    assert args == ["-m", "quantora_kronos"]


def test_worker_command_rejects_an_unknown_worker() -> None:
    spec = _spec(b"{}", worker="missing")
    with pytest.raises(ModelError) as caught:
        worker_command(spec)
    assert caught.value.code == "models.no_worker"
    assert forbidden_forecast_words(caught.value.message) == []


async def test_load_kronos_without_environment_is_env_missing(
    ctx: EngineContext, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("quantora_engine.models.manager.matching", lambda _path, _weight: True)
    monkeypatch.setattr(
        "quantora_engine.models.registry.environment_ready", lambda _model_id: False
    )
    with pytest.raises(ModelError) as caught:
        await ctx.models.load("kronos-base", "cpu")
    assert caught.value.code == "models.env_missing"
    assert caught.value.status == 409
    assert caught.value.message == "The Kronos environment is not set up."
    assert caught.value.hint == "Run `make setup-models` in a terminal, then load again."
    assert forbidden_forecast_words(caught.value.message) == []
    assert forbidden_forecast_words(caught.value.hint or "") == []


async def test_load_missing_worker_module_stays_no_worker(
    ctx: EngineContext, monkeypatch: pytest.MonkeyPatch
) -> None:
    spec = _spec(b"{}", worker="missing", model_id="kronos-base")
    _pin(ctx, spec, b"{}", monkeypatch)
    with pytest.raises(ModelError) as caught:
        await ctx.models.load("kronos-base", "cpu")
    assert caught.value.code == "models.no_worker"


def _input(*, columns: int, turnover: bool, tz: str) -> ModelInput:
    rows = 8
    values = np.arange(rows * columns, dtype=np.float64).reshape(rows, columns) + 1.0
    amount = np.arange(rows, dtype=np.float64) + 5.0 if turnover else None
    return ModelInput(
        ts_context=np.arange(rows, dtype=np.int64),
        ohlcv=values,
        flags=np.zeros(rows, dtype=np.uint8),
        ts_future=np.arange(100, 103, dtype=np.int64),
        volume_used=columns == 5,
        volume_reason="Every context bar has a measured volume, so volume was sent to the model.",
        missing_volume_bars=0,
        context_hash=context_hash(values),
        turnover=amount,
        turnover_kind="measured" if turnover else "none",
        tz=tz,
        volume_scope="single_venue",
        source="binance",
        first_ts=0,
        last_ts=rows - 1,
    )


def _forecast(model_id: str) -> ForecastRequest:
    return ForecastRequest(
        model_id=model_id,
        instrument_id=1,
        tf="1m",
        source="alpaca",
        context_bars=8,
        horizon=3,
        samples=3,
        seed=7,
        backend="cpu",
    )


async def test_fake_files_include_turnover_only_when_the_input_has_it(
    ctx: EngineContext, monkeypatch: pytest.MonkeyPatch
) -> None:
    spec = _spec(b"{}", worker="fake")
    _pin(ctx, spec, b"{}", monkeypatch)
    with_amount = await ctx.models.forecast_input(
        _forecast(spec.id),
        _input(columns=5, turnover=True, tz="America/New_York"),
        ["close"],
    )
    recorded = json.loads((ctx.paths.models / spec.id / "files.json").read_text())
    assert set(recorded["files"]) == {"context", "timestamps", "future", "turnover"}
    assert recorded["context_columns"] == 5
    assert recorded["tz"] == "America/New_York"
    without = await ctx.models.forecast_input(
        _forecast(spec.id),
        _input(columns=4, turnover=False, tz="UTC"),
        ["close"],
    )
    recorded = json.loads((ctx.paths.models / spec.id / "files.json").read_text())
    assert set(recorded["files"]) == {"context", "timestamps", "future"}
    assert recorded["context_columns"] == 4
    assert with_amount.evidence.turnover_kind == "measured"
    assert without.evidence.turnover_kind == "none"


async def test_evidence_carries_ready_versions_and_the_input(
    ctx: EngineContext, monkeypatch: pytest.MonkeyPatch
) -> None:
    spec = replace(_spec(b"{}", worker="fake"), code_commit="a" * 40)
    _pin(ctx, spec, b"{}", monkeypatch)
    built = _input(columns=5, turnover=True, tz="America/New_York")
    result = await ctx.models.forecast_input(_forecast(spec.id), built, ["close"])
    assert result.evidence.versions == {"python": "3.12", "torch": "none", "adapter": "fake"}
    assert result.evidence.device == "cpu"
    assert result.evidence.tz == "America/New_York"
    assert result.evidence.turnover_kind == "measured"
    assert result.evidence.sample_batches == [1, 1, 1]
    assert result.evidence.code_commit == "a" * 40
    assert result.evidence.weights_revisions == {spec.weights[0].repo_id: spec.weights[0].revision}
    assert result.evidence.first_bar_ts == 0
    assert result.evidence.last_bar_ts == 7
    assert result.evidence.volume_scope == "single_venue"
    assert result.peak_footprint_mb is not None and result.peak_footprint_mb > 0
    assert result.timings["load_ms"] == 1
    assert result.timings["per_batch_ms"] == [1.0, 1.0, 1.0]
    for text in (*result.evidence.caveats, result.evidence.volume_reason):
        assert forbidden_forecast_words(text) == []


async def test_store_forecast_completes_and_releases_leases(
    ctx: EngineContext, monkeypatch: pytest.MonkeyPatch
) -> None:
    spec = _spec(b"{}", worker="fake")
    _pin(ctx, spec, b"{}", monkeypatch)
    iid = add_instrument(ctx, "BTCUSDT", "crypto")
    ts = [1_700_000_000_000 + i * 60_000 for i in range(8)]
    closes = [100.0 + i for i in range(8)]
    merge_bars(
        ctx.market_db,
        iid,
        "1m",
        "binance",
        pa.table(
            {
                "ts": pa.array(ts, pa.int64()).cast(pa.timestamp("ms", tz="UTC")),
                "open": closes,
                "high": [c + 1 for c in closes],
                "low": [c - 1 for c in closes],
                "close": closes,
                "volume": [1000.0] * 8,
                "session": ["na"] * 8,
            }
        ),
    )
    ctx.coverage.upsert_from_bars(
        iid, "1m", "binance", volume_scope="single_venue", turnover_kind="none"
    )
    request = ForecastRequest(
        model_id=spec.id,
        instrument_id=iid,
        tf="1m",
        source="binance",
        context_bars=8,
        horizon=2,
        samples=1,
        seed=7,
        backend="cpu",
        adjust="raw",
        sessions="all",
    )
    task_id = submit_forecast_request(ctx, request)
    import asyncio

    async with asyncio.timeout(20):
        while not ctx.queue.get(task_id).state.finished:
            await asyncio.sleep(0.01)
    record = ctx.queue.get(task_id)
    assert record.state.value == "completed", record.error
    assert ctx.forecasts.get(str(record.result["run_id"])) is not None
    snap = ctx.rm.snapshot()
    assert snap["model_used_mb"] == 0
    assert snap["used_mb"] == 0
    assert snap["active"] == []
