"""Chronos mapping refuses a long context, a long horizon, and an untrained level."""

from __future__ import annotations

import numpy as np
import pytest
from quantora_chronos.errors import AdapterError
from quantora_chronos.mapping import (
    check_horizon,
    close_series,
    quantile_batch,
    select_levels,
)
from quantora_chronos.pins import CONTEXT_LENGTH, PREDICTION_LENGTH, QUANTILES

from quantora_engine.models.catalog import CATALOG
from quantora_engine.models.errors import ModelError
from quantora_engine.models.registry import require_environment, worker_command, worker_root


def test_a_series_longer_than_the_context_is_bad_input() -> None:
    series = np.arange(CONTEXT_LENGTH + 1, dtype=np.float64)
    with pytest.raises(AdapterError) as caught:
        close_series(series)
    assert caught.value.code == "bad_input"


def test_a_horizon_longer_than_the_trained_length_is_bad_input() -> None:
    with pytest.raises(AdapterError) as caught:
        check_horizon(PREDICTION_LENGTH + 1)
    assert caught.value.code == "bad_input"


def test_an_untrained_quantile_is_bad_input() -> None:
    with pytest.raises(AdapterError) as caught:
        select_levels([0.05], QUANTILES)
    assert caught.value.code == "bad_input"


def test_null_quantiles_mean_every_trained_level_in_order() -> None:
    assert select_levels(None, QUANTILES) == [float(level) for level in QUANTILES]


def test_the_batch_shape_is_quantile_horizon_channel() -> None:
    horizon = 4
    width = len(QUANTILES) * horizon
    prediction = np.arange(width, dtype=np.float64).reshape(1, len(QUANTILES), horizon)
    array = quantile_batch(prediction, QUANTILES, None, horizon)
    assert array.shape == (len(QUANTILES), horizon, 1)
    assert array.dtype == np.float64


def test_close_ignores_a_stored_volume_column() -> None:
    context = np.zeros((3, 5), dtype=np.float64)
    context[:, 3] = np.array([1.0, 2.0, 3.0])
    context[:, 4] = 0.0
    assert np.array_equal(close_series(context), np.array([1.0, 2.0, 3.0]))


def test_worker_command_points_at_the_chronos_venv() -> None:
    python, args = worker_command(CATALOG["chronos-bolt-small"])
    assert python == worker_root("chronos") / ".venv" / "bin" / "python"
    assert args == ["-m", "quantora_chronos"]


def test_missing_environment_names_the_model(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        "quantora_engine.models.registry.environment_ready", lambda _model_id: False
    )
    with pytest.raises(ModelError) as chronos:
        require_environment(CATALOG["chronos-bolt-small"])
    assert "Chronos-Bolt small" in chronos.value.message
    with pytest.raises(ModelError) as kronos:
        require_environment(CATALOG["kronos-base"])
    assert kronos.value.message == "The Kronos environment is not set up."
