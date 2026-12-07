"""The manager loads a fake worker under a model lease and unloads it on Economy."""

import hashlib

import numpy as np
import pytest

from quantora_engine.context import EngineContext
from quantora_engine.models.catalog import CATALOG, ModelSpec, WeightFile
from quantora_engine.models.contract import ForecastRequest
from quantora_engine.models.errors import ModelError
from quantora_engine.models.install import weight_path


def _spec(body: bytes, *, worker: str | None) -> ModelSpec:
    return ModelSpec(
        id="fake-model",
        name="Fake",
        family="fake",
        variant="base",
        licence="test",
        outputs="sample_paths",
        channels=("close",),
        uses_volume=False,
        max_context=512,
        min_context=8,
        max_horizon=48,
        weights=(
            WeightFile(
                "org/model",
                "b" * 40,
                "config.json",
                hashlib.sha256(body).hexdigest(),
                len(body),
            ),
        ),
        worker=worker,
        peak_mb=32,
    )


def _pin(ctx: EngineContext, spec: ModelSpec, body: bytes, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(CATALOG, spec.id, spec)
    path = weight_path(ctx.paths.models, spec, spec.weights[0])
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(body)


async def test_kronos_base_load_says_no_worker(ctx: EngineContext) -> None:
    with pytest.raises(ModelError) as caught:
        await ctx.models.load("kronos-base", "cpu")
    assert caught.value.code == "models.no_worker"


async def test_load_no_worker(ctx: EngineContext, monkeypatch: pytest.MonkeyPatch) -> None:
    spec = _spec(b"{}", worker=None)
    _pin(ctx, spec, b"{}", monkeypatch)
    with pytest.raises(ModelError) as caught:
        await ctx.models.load(spec.id, "cpu")
    assert caught.value.code == "models.no_worker"


async def test_load_forecast_and_economy_unload(
    ctx: EngineContext, monkeypatch: pytest.MonkeyPatch
) -> None:
    spec = _spec(b"{}", worker="fake")
    _pin(ctx, spec, b"{}", monkeypatch)
    loaded = await ctx.models.load(spec.id, "cpu")
    assert loaded["state"] == "ready"
    assert ctx.rm.snapshot()["model_used_mb"] == 40  # ceil(32 * 1.25)
    result = await ctx.models.forecast(
        ForecastRequest(
            model_id=spec.id,
            instrument_id=1,
            tf="1m",
            context_bars=8,
            horizon=3,
            samples=2,
            seed=7,
            backend="cpu",
        ),
        np.zeros((8, 5)),
        ["close"],
    )
    assert result.requested_id == result.used_id == spec.id
    assert result.values[0, 0, 0] == 7
    assert result.evidence.kind == "model_forecast"
    assert ctx.models.status(spec.id)["state"] == "installed"
    assert ctx.rm.snapshot()["model_used_mb"] == 0


async def test_mps_unsupported_restarts_on_cpu(
    ctx: EngineContext, monkeypatch: pytest.MonkeyPatch
) -> None:
    spec = _spec(b"{}", worker="fake")
    _pin(ctx, spec, b"{}", monkeypatch)
    scenario = ctx.paths.models / spec.id / "scenario.json"
    scenario.write_text('{"mps_unsupported": true}')
    loaded = await ctx.models.load(spec.id, "auto")
    assert loaded["state"] == "ready"
    assert loaded["backend"] == "cpu"
    await ctx.models.unload(spec.id)
    assert ctx.rm.snapshot()["model_used_mb"] == 0
