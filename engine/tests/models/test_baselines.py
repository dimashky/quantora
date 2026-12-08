"""Numpy baselines stay in process and say they are estimates."""

from __future__ import annotations

import numpy as np
import pytest

from quantora_engine.models.baselines import (
    CAVEAT_DRIFT,
    CAVEAT_ESTIMATE,
    POINT_NOTE,
    SHORT_SEASON_NOTE,
    VOLUME_NOTE,
    forecast_baseline,
    seasonal_length,
)
from quantora_engine.models.contract import ForecastRequest, forbidden_forecast_words
from quantora_engine.models.errors import ModelError
from quantora_engine.models.evaluation import WINDOW_CAPPED, WINDOW_FULL
from quantora_engine.models.inputs import ModelInput
from quantora_engine.store.forecasts import _history_full


def _built(closes: list[float], *, tz: str = "UTC", volume: bool = False) -> ModelInput:
    count = len(closes)
    values = np.array(closes, dtype=np.float64)
    ohlc = np.column_stack([values, values, values, values])
    if volume:
        ohlc = np.column_stack([ohlc, np.full(count, 5.0)])
    return ModelInput(
        ts_context=np.arange(count, dtype=np.int64),
        ohlcv=ohlc,
        flags=np.zeros(count, dtype=np.uint8),
        ts_future=np.array([count, count + 1], dtype=np.int64),
        volume_used=volume,
        volume_reason="Volume was left out of this fixture.",
        missing_volume_bars=0,
        context_hash="abc",
        tz=tz,
        last_ts=count - 1,
        first_ts=0,
    )


def _request(model_id: str, **over: object) -> ForecastRequest:
    data: dict[str, object] = {
        "model_id": model_id,
        "instrument_id": 1,
        "tf": "1D",
        "context_bars": 4,
        "horizon": 2,
        "samples": 4,
        "seed": 7,
        "backend": "cpu",
    }
    data.update(over)
    return ForecastRequest.model_validate(data)


def test_season_lengths_are_a_stated_convention() -> None:
    assert seasonal_length("1D", "UTC") == 5
    assert seasonal_length("1D", "America/New_York") == 5
    assert seasonal_length("1m", "UTC") == 1440
    assert seasonal_length("1m", "America/New_York") == 390
    assert seasonal_length("1W", "UTC") == 4
    assert seasonal_length("1M", "America/New_York") == 12


def test_point_baselines_have_one_path_and_last_close_repeats() -> None:
    built = _built([1, 2, 3, 10])
    result = forecast_baseline(_request("baseline:last"), built, 4)
    assert result.evidence.kind == "statistical_estimate"
    assert result.distribution == "point"
    assert result.values.shape[0] == 1
    assert result.values[0, :, 3].tolist() == [10, 10]
    assert POINT_NOTE in result.notes
    assert result.evidence.calibrated is False


def test_moving_average_uses_the_last_window() -> None:
    built = _built([1, 3, 5, 7])
    result = forecast_baseline(_request("baseline:ma"), built, 4)
    assert result.values[0, :, 3].tolist() == [4, 4]


def test_drift_on_a_line_is_the_line_and_draws_several_paths() -> None:
    built = _built([10, 11, 12, 13])
    result = forecast_baseline(_request("baseline:drift"), built, 4)
    assert result.distribution == "sample_paths"
    assert result.values.shape == (4, 2, 4)
    assert result.values[:, :, 3].tolist() == [[14, 15]] * 4
    assert result.evidence.seed == 7


def test_short_season_repeats_the_last_close() -> None:
    built = _built([4, 5], tz="UTC")
    result = forecast_baseline(_request("baseline:seasonal", tf="1D", context_bars=2), built, 1)
    assert SHORT_SEASON_NOTE in result.notes
    assert result.values[0, :, 3].tolist() == [5, 5]


def test_a_non_finite_close_is_refused() -> None:
    built = _built([1, 2, 3, float("nan")])
    with pytest.raises(ModelError) as caught:
        forecast_baseline(_request("baseline:last"), built, 1)
    assert caught.value.code == "models.bad_output"


def test_volume_is_carried_forward_when_it_was_measured() -> None:
    built = _built([1, 2, 3, 4], volume=True)
    result = forecast_baseline(_request("baseline:last"), built, 1)
    assert result.channels[-1] == "volume"
    assert VOLUME_NOTE in result.notes
    assert result.values[0, :, 4].tolist() == [5, 5]


def test_new_forecast_strings_have_no_forbidden_words() -> None:
    texts = [
        CAVEAT_ESTIMATE,
        CAVEAT_DRIFT,
        POINT_NOTE,
        SHORT_SEASON_NOTE,
        VOLUME_NOTE,
        _history_full().message,
        _history_full().hint or "",
        "This evaluation is stored. Its forecasts stay uncalibrated.",
        "That forecast is not stored.",
        "That evaluation is not stored.",
        "Name the source this evaluation reads.",
        "An evaluation reads one stored source.",
        "A stored forecast needs a finite count, horizon and channels.",
        "The run was discarded.",
        WINDOW_CAPPED,
        WINDOW_FULL,
        "Quantora has no baseline named baseline:missing.",
    ]
    for text in texts:
        assert forbidden_forecast_words(text) == [], text
    with pytest.raises(ModelError):
        seasonal_length("2m", "UTC")
