"""Forecast request, result, and the honesty rules around a sample distribution."""

from __future__ import annotations

import hashlib
import re
from typing import Literal

import numpy as np
from pydantic import BaseModel, ConfigDict, Field, model_validator

from quantora_engine.models.errors import ModelError
from quantora_engine.models.sizing import (
    PLATFORM_MAX_CONTEXT,
    PLATFORM_MAX_HORIZON,
    PLATFORM_MAX_SAMPLES,
)

# R2. Weekly and monthly stay at the design's 400 and 12.
LAB_DEFAULTS: dict[str, tuple[int, int]] = {
    "1m": (256, 12),
    "5m": (256, 12),
    "15m": (256, 12),
    "30m": (256, 12),
    "1h": (512, 24),
    "4h": (512, 24),
    "1D": (256, 20),
    "1W": (400, 12),
    "1M": (400, 12),
}

CAVEAT_PATHS = (
    "These are possible paths sampled from a model. They are not calibrated probabilities "
    "unless an evaluation says so, and they say nothing certain about what follows."
)
CAVEAT_QUANTILES = (
    "These are quantile levels from a model. They are not calibrated probabilities, "
    "and they say nothing certain about what follows."
)
QUANTILE_SAMPLES_NOTE = "The requested sample count is not used. These rows are quantile levels."
CAVEAT_AGREEMENT = "Agreement between models is not evidence that either is right."

_FORBIDDEN = re.compile(
    r"\b(buy|sell|target|signal|recommend|guarantee|will|going to)\b",
    re.IGNORECASE,
)


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Sampling(BaseModel):
    model_config = ConfigDict(extra="forbid")
    temperature: float = 1.0
    top_p: float = 0.9
    top_k: int = 0


class ForecastRequest(_Strict):
    model_id: str
    instrument_id: int
    tf: str
    source: str | None = None
    adjust: Literal["raw", "split"] = "split"
    sessions: Literal["regular", "all"] = "regular"
    as_of: int | None = None
    context_bars: int
    horizon: int
    samples: int | None = None
    sample_batch: int | None = None
    sampling: Sampling = Field(default_factory=Sampling)
    seed: int | None = None
    volume: Literal["auto", "omit"] = "auto"
    backend: Literal["auto", "cpu"] = "auto"
    quantiles: list[float] | None = None


class Calibration(_Strict):
    calibrated: bool = False
    evaluation_id: str | None = None
    statement: str = CAVEAT_PATHS

    @model_validator(mode="after")
    def _needs_evaluation(self) -> Calibration:
        if self.calibrated and not self.evaluation_id:
            raise ValueError("A calibrated forecast needs an evaluation id.")
        return self


class ForecastEvidence(_Strict):
    kind: Literal["model_forecast", "statistical_estimate"] = "model_forecast"
    engine_version: str
    schema_version: int = 1
    instrument_id: int
    timeframe: str
    source: str
    adjust: str
    sessions: str
    volume_scope: Literal["single_venue", "consolidated", "unknown"]
    context_bars: int
    context_hash: str
    flagged_counts: dict[str, int] = Field(default_factory=dict)
    volume_used: bool
    volume_reason: str
    missing_volume_bars: int
    calibrated: bool = False
    evaluation_id: str | None = None
    caveats: list[str]
    ohlc_invalid_outputs: int = 0
    negative_volume_outputs: int = 0
    requested_id: str
    used_id: str
    backend_used: str
    seed: int | None = None
    fallback: dict[str, str | int] | None = None
    tz: str = "UTC"
    turnover_kind: Literal["measured", "derived_by_model", "none"] = "none"
    versions: dict[str, str] = Field(default_factory=dict)
    device: str = ""
    sample_batches: list[int] = Field(default_factory=list)
    first_bar_ts: int | None = None
    last_bar_ts: int | None = None
    weights_revisions: dict[str, str] = Field(default_factory=dict)
    code_commit: str | None = None
    quantile_levels: list[float] | None = None

    @model_validator(mode="after")
    def _ids_and_calibration(self) -> ForecastEvidence:
        if self.requested_id != self.used_id:
            raise ValueError("The model that ran must be the model that was requested.")
        if self.calibrated and not self.evaluation_id:
            raise ValueError("A calibrated forecast needs an evaluation id.")
        return self


def effective_max_context(max_context: int) -> int:
    return min(max_context, PLATFORM_MAX_CONTEXT)


def check_request_limits(
    context_bars: int,
    horizon: int,
    samples: int,
    max_context: int,
    max_horizon: int,
    *,
    min_context: int,
) -> None:
    if context_bars < min_context:
        raise ModelError(
            "models.not_enough_bars",
            f"This model needs at least {min_context} bars.",
            "Choose a longer context. Quantora does not pad it.",
            status=422,
        )
    if context_bars > effective_max_context(max_context):
        raise ModelError(
            "models.context_too_long",
            f"Context is limited to {effective_max_context(max_context)} bars.",
            "Shorten the context. Quantora does not truncate it.",
            status=422,
        )
    if horizon < 1 or horizon > min(max_horizon, PLATFORM_MAX_HORIZON):
        raise ModelError(
            "models.horizon_beyond_calendar",
            "That horizon is longer than this model can cover.",
            "Choose a shorter horizon.",
            status=422,
        )
    if samples < 1 or samples > PLATFORM_MAX_SAMPLES:
        raise ModelError(
            "request.invalid",
            f"The count must be from 1 to {PLATFORM_MAX_SAMPLES}.",
            "Choose a count in that range.",
            status=422,
        )


def resolve_quantile_levels(
    trained: tuple[float, ...], requested: list[float] | None
) -> list[float]:
    """`None` means every trained level, in order. Any other level is refused."""
    if requested is None:
        return [float(level) for level in trained]
    if not requested:
        raise ModelError(
            "request.invalid",
            "Name at least one quantile level.",
            "Leave quantiles empty to use every trained level.",
            status=422,
        )
    chosen: list[float] = []
    for level in requested:
        match = _match_level(float(level), trained)
        if match is None:
            raise ModelError(
                "request.invalid",
                "That quantile level is not one this model returns.",
                "Leave quantiles empty to use every trained level.",
                status=422,
            )
        chosen.append(match)
    return chosen


def _match_level(level: float, trained: tuple[float, ...]) -> float | None:
    for item in trained:
        if abs(level - float(item)) <= 1e-6:
            return float(item)
    return None


def context_hash(values: np.ndarray) -> str:
    return hashlib.sha256(np.ascontiguousarray(values).tobytes()).hexdigest()


def forbidden_forecast_words(text: str) -> list[str]:
    return [match.group(0).lower() for match in _FORBIDDEN.finditer(text)]


def count_output_problems(values: np.ndarray, channels: list[str]) -> tuple[int, int]:
    """Count OHLC-invalid rows and negative volumes. Nothing is repaired."""
    if not np.isfinite(values).all():
        raise ModelError(
            "models.bad_output",
            "The model returned a value that is not a finite number.",
            "The run was discarded.",
            status=422,
        )
    names = {name: index for index, name in enumerate(channels)}
    invalid = 0
    negative = 0
    if {"open", "high", "low", "close"} <= set(names):
        opens = values[:, :, names["open"]]
        highs = values[:, :, names["high"]]
        lows = values[:, :, names["low"]]
        closes = values[:, :, names["close"]]
        bad = (highs < opens) | (highs < closes) | (highs < lows) | (lows > opens) | (lows > closes)
        invalid = int(bad.sum())
    if "volume" in names:
        negative = int((values[:, :, names["volume"]] < 0).sum())
    return invalid, negative
