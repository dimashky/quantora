"""Forecast limits, volume, evidence, and wording."""

import numpy as np
import pytest
from pydantic import ValidationError

from quantora_engine.data.flags import MISSING_VOLUME_BIT
from quantora_engine.models.contract import (
    LAB_DEFAULTS,
    Calibration,
    ForecastEvidence,
    check_request_limits,
    context_hash,
    count_output_problems,
    forbidden_forecast_words,
)
from quantora_engine.models.errors import ModelError
from quantora_engine.models.inputs import build_model_input


def test_lab_defaults_match_locked_table() -> None:
    assert LAB_DEFAULTS["1m"] == (256, 12)
    assert LAB_DEFAULTS["30m"] == (256, 12)
    assert LAB_DEFAULTS["1h"] == (512, 24)
    assert LAB_DEFAULTS["4h"] == (512, 24)
    assert LAB_DEFAULTS["1D"] == (256, 20)
    assert LAB_DEFAULTS["1W"] == (400, 12)


def test_context_above_512_refused_not_truncated() -> None:
    with pytest.raises(ModelError) as caught:
        check_request_limits(513, 12, 10, 512, 120, min_context=1)
    assert caught.value.code == "models.context_too_long"


def test_context_below_min_context_is_refused() -> None:
    with pytest.raises(ModelError) as caught:
        check_request_limits(4, 12, 10, 512, 120, min_context=8)
    assert caught.value.code == "models.not_enough_bars"


def test_sample_count_outside_1_to_100_is_a_request_error() -> None:
    for samples in (0, 101):
        with pytest.raises(ModelError) as caught:
            check_request_limits(8, 12, samples, 512, 120, min_context=1)
        assert caught.value.code == "request.invalid"
        assert caught.value.status == 422
        assert "1 to 100" in caught.value.message


def test_calibrated_requires_evaluation_id() -> None:
    with pytest.raises(ValidationError):
        Calibration(calibrated=True, evaluation_id=None)
    ok = Calibration(calibrated=True, evaluation_id="eval-1")
    assert ok.calibrated is True


def test_requested_id_equals_used_id() -> None:
    with pytest.raises(ValidationError):
        ForecastEvidence(
            engine_version="0.1.0",
            instrument_id=1,
            timeframe="1m",
            source="binance",
            adjust="split",
            sessions="all",
            volume_scope="single_venue",
            context_bars=8,
            context_hash="abc",
            volume_used=False,
            volume_reason="omitted",
            missing_volume_bars=1,
            caveats=["A sample is not a promise."],
            requested_id="a",
            used_id="b",
            backend_used="cpu",
        )


def test_wording_scan_rejects_forbidden_words() -> None:
    assert forbidden_forecast_words("The model will buy the target.") == ["will", "buy", "target"]
    assert forbidden_forecast_words("These are possible paths sampled from a model.") == []


def test_no_lookahead_context_hash() -> None:
    ts = np.arange(6, dtype=np.int64) * 60_000
    ohlcv = np.arange(30, dtype=np.float64).reshape(6, 5)
    flags = np.zeros(6, dtype=np.uint8)
    first = build_model_input(
        ts, ohlcv, flags, as_of=int(ts[3]), context_bars=4, future_ts=ts[4:6], volume_mode="auto"
    )
    changed = ohlcv.copy()
    changed[5] = 999
    second = build_model_input(
        ts, changed, flags, as_of=int(ts[3]), context_bars=4, future_ts=ts[4:6], volume_mode="auto"
    )
    assert first.context_hash == second.context_hash
    assert first.ts_context[-1] == ts[3]


def test_volume_omitted_when_any_bar_missing() -> None:
    ts = np.arange(4, dtype=np.int64)
    ohlcv = np.ones((4, 5), dtype=np.float64)
    ohlcv[:, 4] = 0
    flags = np.zeros(4, dtype=np.uint8)
    flags[1] = MISSING_VOLUME_BIT
    built = build_model_input(
        ts,
        ohlcv,
        flags,
        as_of=int(ts[-1]),
        context_bars=4,
        future_ts=np.array([4]),
        volume_mode="auto",
    )
    assert built.volume_used is False
    assert built.missing_volume_bars == 1
    assert built.ohlcv.shape[1] == 4
    assert built.context_hash == context_hash(built.ohlcv)


def test_volume_used_when_all_measured() -> None:
    ts = np.arange(3, dtype=np.int64)
    ohlcv = np.ones((3, 5), dtype=np.float64)
    flags = np.zeros(3, dtype=np.uint8)
    built = build_model_input(
        ts, ohlcv, flags, as_of=2, context_bars=3, future_ts=np.array([3]), volume_mode="auto"
    )
    assert built.volume_used is True
    assert built.ohlcv.shape[1] == 5


def test_ohlc_invalid_output_counted_not_repaired() -> None:
    values = np.array([[[10, 9, 8, 10]]], dtype=np.float64)
    invalid, negative = count_output_problems(values, ["open", "high", "low", "close"])
    assert invalid == 1 and negative == 0
    assert values[0, 0, 1] == 9


def test_nonfinite_output_fails_run() -> None:
    values = np.array([[[np.nan]]], dtype=np.float64)
    with pytest.raises(ModelError) as caught:
        count_output_problems(values, ["close"])
    assert caught.value.code == "models.bad_output"
