"""Quantile forecasts keep nine levels when the profile asked for more samples."""

from __future__ import annotations

import json

import numpy as np
import pytest

from quantora_engine.context import EngineContext
from quantora_engine.models.catalog import CATALOG
from quantora_engine.models.contract import (
    CAVEAT_QUANTILES,
    QUANTILE_SAMPLES_NOTE,
    ForecastRequest,
    forbidden_forecast_words,
)
from quantora_engine.models.errors import ModelError
from tests.models.test_manager import _pin, _scenario, _spec

_LEVELS = (0.1, 0.2, 0.3, 0.4, 0.5, 0.6, 0.7, 0.8, 0.9)


def _quantile_spec():
    spec = _spec(b"{}", worker="fake", model_id="quantile-fake")
    return spec.__class__(
        **{
            **spec.__dict__,
            "outputs": "quantiles",
            "quantile_levels": _LEVELS,
            "max_context": 32,
            "max_horizon": 8,
            "channels": ("close",),
            "uses_volume": False,
        }
    )


def test_new_quantile_strings_have_no_forbidden_words() -> None:
    assert forbidden_forecast_words(CAVEAT_QUANTILES) == []
    assert forbidden_forecast_words(QUANTILE_SAMPLES_NOTE) == []
    reason = "This model reads the close only, so volume was left out."
    assert forbidden_forecast_words(reason) == []


async def test_nine_quantile_rows_are_kept_when_the_profile_asks_for_twenty_samples(
    ctx: EngineContext, monkeypatch: pytest.MonkeyPatch
) -> None:
    spec = _quantile_spec()
    _pin(ctx, spec, b"{}", monkeypatch)
    _scenario(ctx, spec.id, json.dumps({"quantile_levels": list(_LEVELS)}))
    await ctx.apply_profile("balanced")
    assert ctx.rm.profile.default_samples == 20
    values = np.zeros((8, 5), dtype=np.float64)
    values[:, 3] = np.arange(8, dtype=np.float64)
    result = await ctx.models.forecast(
        ForecastRequest(
            model_id=spec.id,
            instrument_id=1,
            tf="1m",
            context_bars=8,
            horizon=3,
            seed=7,
            backend="cpu",
        ),
        values,
        ["close"],
    )
    assert result.distribution == "quantiles"
    assert result.channels == ["close"]
    assert result.values.shape == (9, 3, 1)
    assert result.evidence.quantile_levels == [float(level) for level in _LEVELS]
    assert CAVEAT_QUANTILES in result.evidence.caveats
    assert QUANTILE_SAMPLES_NOTE in result.evidence.caveats
    assert result.request["samples"] == 20
    assert result.request["quantiles"] == [float(level) for level in _LEVELS]
    ctx.forecasts.save(result)
    stored = ctx.app_db.execute(
        "SELECT distribution, channels_json, n, h, c FROM forecasts WHERE id = ?",
        (result.run_id,),
    )
    assert stored[0]["distribution"] == "quantiles"
    assert json.loads(stored[0]["channels_json"]) == ["close"]
    assert (stored[0]["n"], stored[0]["h"], stored[0]["c"]) == (9, 3, 1)
    recorded = json.loads((ctx.paths.models / spec.id / "files.json").read_text())
    assert recorded["context_columns"] == 4
    await ctx.models.unload(spec.id)


async def test_an_untrained_quantile_is_422(ctx: EngineContext) -> None:
    with pytest.raises(ModelError) as caught:
        await ctx.models.forecast(
            ForecastRequest(
                model_id="chronos-bolt-small",
                instrument_id=1,
                tf="1m",
                context_bars=8,
                horizon=4,
                samples=10,
                quantiles=[0.05],
                backend="cpu",
            ),
            np.zeros((8, 4)),
            ["close"],
        )
    assert caught.value.status == 422


async def test_chronos_context_past_the_cap_is_context_too_long(ctx: EngineContext) -> None:
    cap = CATALOG["chronos-bolt-small"].max_context
    with pytest.raises(ModelError) as caught:
        await ctx.models.forecast(
            ForecastRequest(
                model_id="chronos-bolt-small",
                instrument_id=1,
                tf="1m",
                context_bars=cap + 1,
                horizon=4,
                samples=1,
                backend="cpu",
            ),
            np.zeros((cap + 1, 4)),
            ["close"],
        )
    assert caught.value.code == "models.context_too_long"


async def test_kronos_still_rejects_513_bars(ctx: EngineContext) -> None:
    with pytest.raises(ModelError) as caught:
        await ctx.models.forecast(
            ForecastRequest(
                model_id="kronos-base",
                instrument_id=1,
                tf="1m",
                context_bars=513,
                horizon=1,
                samples=1,
                backend="cpu",
            ),
            np.zeros((513, 5)),
            ["close"],
        )
    assert caught.value.code == "models.context_too_long"
