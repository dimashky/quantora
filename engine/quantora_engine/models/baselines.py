"""In-process statistical baselines. They do not load a model worker."""

from __future__ import annotations

import secrets
from dataclasses import dataclass
from typing import TYPE_CHECKING, Literal, cast

import numpy as np

from quantora_engine.models.contract import (
    CAVEAT_AGREEMENT,
    ForecastEvidence,
    ForecastRequest,
    check_request_limits,
    count_output_problems,
)
from quantora_engine.models.errors import ModelError
from quantora_engine.models.inputs import ModelInput
from quantora_engine.models.seeds import seed_for

if TYPE_CHECKING:
    from quantora_engine.models.manager import ForecastResult

CAVEAT_ESTIMATE = (
    "This is a statistical estimate from past bars. It is not a calibrated probability, "
    "and it says nothing certain about what follows."
)
CAVEAT_DRIFT = (
    "These are paths drawn from a drift random walk. They are not calibrated probabilities, "
    "and they say nothing certain about what follows."
)
POINT_NOTE = "This method has one path."
SHORT_SEASON_NOTE = "The context is shorter than one season, so this path repeats the last close."
VOLUME_NOTE = "Volume on this path is the last measured volume carried forward."

MA_WINDOW = 20


@dataclass(frozen=True)
class BaselineSpec:
    id: str
    name: str
    min_context: int
    max_context: int
    max_horizon: int
    point: bool


BASELINES: dict[str, BaselineSpec] = {
    "baseline:last": BaselineSpec("baseline:last", "Last close", 1, 512, 120, True),
    "baseline:drift": BaselineSpec("baseline:drift", "Drift random walk", 2, 512, 120, False),
    "baseline:ma": BaselineSpec("baseline:ma", "Moving average", 1, 512, 120, True),
    "baseline:seasonal": BaselineSpec("baseline:seasonal", "Seasonal naive", 1, 512, 120, True),
}


def is_baseline(model_id: str) -> bool:
    return model_id in BASELINES


def baseline_spec(model_id: str) -> BaselineSpec:
    try:
        return BASELINES[model_id]
    except KeyError as exc:
        raise ModelError(
            "models.unknown",
            f"Quantora has no baseline named {model_id}.",
            "Use last, drift, ma, or seasonal.",
            status=404,
        ) from exc


def seasonal_length(tf: str, tz: str) -> int:
    """Bars in one stated season. Daily is 5. Intraday is one session, not a fitted period."""
    crypto = tz == "UTC"
    table = {
        "1m": 1440 if crypto else 390,
        "5m": 288 if crypto else 78,
        "15m": 96 if crypto else 26,
        "30m": 48 if crypto else 13,
        "1h": 24 if crypto else 7,
        "4h": 6 if crypto else 2,
        "1D": 5,
        "1W": 4,
        "1M": 12,
    }
    if tf not in table:
        raise ModelError(
            "request.invalid",
            f"Quantora has no season length for {tf}.",
            "Choose a timeframe the baselines know.",
            status=422,
        )
    return table[tf]


def forecast_baseline(request: ForecastRequest, built: ModelInput, samples: int) -> ForecastResult:
    """One baseline forecast from bars already limited to `as_of`."""
    spec = baseline_spec(request.model_id)
    check_request_limits(
        request.context_bars,
        request.horizon,
        samples,
        spec.max_context,
        spec.max_horizon,
        min_context=spec.min_context,
    )
    close_i = _close_index(built.ohlcv.shape[1])
    close = np.asarray(built.ohlcv[:, close_i], dtype=np.float64)
    if close.size < spec.min_context:
        raise ModelError(
            "models.not_enough_bars",
            f"This baseline needs at least {spec.min_context} bars.",
            "Choose a longer context. Quantora does not pad it.",
            status=422,
        )
    seed = request.seed if request.seed is not None else secrets.randbits(31)
    notes: list[str] = []
    season = seasonal_length(request.tf, built.tz)
    from quantora_engine.models.manager import ForecastResult

    if spec.id == "baseline:last":
        path = np.full(request.horizon, close[-1], dtype=np.float64)
        paths = path.reshape(1, request.horizon)
    elif spec.id == "baseline:ma":
        window = min(MA_WINDOW, close.size)
        path = np.full(request.horizon, float(np.mean(close[-window:])), dtype=np.float64)
        paths = path.reshape(1, request.horizon)
    elif spec.id == "baseline:seasonal":
        if close.size < season:
            notes.append(SHORT_SEASON_NOTE)
        path = np.array(
            [_seasonal_value(close, step, season) for step in range(request.horizon)],
            dtype=np.float64,
        )
        paths = path.reshape(1, request.horizon)
    else:
        paths = _drift_paths(close, request.horizon, samples, seed)
    if spec.point:
        notes.append(POINT_NOTE)
    volume = _volume_column(built, paths.shape[0], request.horizon)
    if volume is not None:
        notes.append(VOLUME_NOTE)
    values = _bars(paths, float(close[-1]), point=spec.point, volume=volume)
    channels = ["open", "high", "low", "close"] + (["volume"] if volume is not None else [])
    invalid, negative = count_output_problems(values, channels)
    evidence = ForecastEvidence(
        kind="statistical_estimate",
        engine_version="0.1.0",
        instrument_id=request.instrument_id,
        timeframe=request.tf,
        source=built.source or request.source or "primary",
        adjust=request.adjust,
        sessions=request.sessions,
        volume_scope=_scope(built.volume_scope),
        context_bars=int(built.ts_context.shape[0]),
        context_hash=built.context_hash,
        flagged_counts=dict(built.flagged_counts),
        volume_used=built.volume_used and volume is not None,
        volume_reason=built.volume_reason,
        missing_volume_bars=built.missing_volume_bars,
        ohlc_invalid_outputs=invalid,
        negative_volume_outputs=negative,
        caveats=[CAVEAT_ESTIMATE if spec.point else CAVEAT_DRIFT, CAVEAT_AGREEMENT],
        requested_id=request.model_id,
        used_id=request.model_id,
        backend_used="cpu",
        seed=seed,
        tz=built.tz,
        turnover_kind="none",
        first_bar_ts=built.first_ts,
        last_bar_ts=built.last_ts,
    )
    resolved = request.model_dump()
    resolved["samples"] = 1 if spec.point else samples
    resolved["seed"] = seed
    resolved["source"] = evidence.source
    resolved["as_of"] = built.last_ts
    return ForecastResult(
        run_id=secrets.token_hex(16),
        requested_id=request.model_id,
        used_id=request.model_id,
        evidence=evidence,
        values=values,
        notes=notes,
        timings={"load_ms": None, "forecast_ms": 0.0, "per_batch_ms": []},
        peak_footprint_mb=None,
        channels=channels,
        ts_future=np.ascontiguousarray(built.ts_future, dtype=np.int64),
        request=resolved,
        distribution="point" if spec.point else "sample_paths",
        resources={"peak_footprint_mb": None, "notes": notes},
        model_name=spec.name,
        backend_requested=request.backend,
        backend_used="cpu",
    )


def _close_index(width: int) -> int:
    if width >= 4:
        return 3
    return width - 1


def _scope(name: str) -> Literal["single_venue", "consolidated", "unknown"]:
    if name in {"single_venue", "consolidated", "unknown"}:
        return cast(Literal["single_venue", "consolidated", "unknown"], name)
    return "unknown"


def _seasonal_value(series: np.ndarray, step: int, season: int) -> float:
    if series.size < season:
        return float(series[-1])
    return float(series[series.size - season + (step % season)])


def _drift_paths(close: np.ndarray, horizon: int, samples: int, seed: int) -> np.ndarray:
    diffs = np.diff(close)
    drift = float(np.mean(diffs)) if diffs.size else 0.0
    sigma = float(np.std(diffs)) if diffs.size else 0.0
    last = float(close[-1])
    paths = np.empty((samples, horizon), dtype=np.float64)
    for index in range(samples):
        rng = np.random.default_rng(seed_for(seed, index))
        shocks = rng.normal(0.0, sigma, size=horizon) if sigma > 0 else np.zeros(horizon)
        paths[index] = last + np.cumsum(drift + shocks)
    return paths


def _volume_column(built: ModelInput, count: int, horizon: int) -> np.ndarray | None:
    if not built.volume_used or built.ohlcv.shape[1] < 5:
        return None
    last = float(built.ohlcv[-1, 4])
    return np.full((count, horizon), last, dtype=np.float64)


def _bars(
    paths: np.ndarray, last_close: float, *, point: bool, volume: np.ndarray | None
) -> np.ndarray:
    """OHLC from the close path. A point path is flat. A drift path opens at the previous close."""
    count, horizon = paths.shape
    width = 5 if volume is not None else 4
    values = np.empty((count, horizon, width), dtype=np.float64)
    if point or horizon == 0:
        opens = paths.copy()
    else:
        opens = np.empty_like(paths)
        opens[:, 0] = last_close
        if horizon > 1:
            opens[:, 1:] = paths[:, :-1]
    values[:, :, 0] = opens
    values[:, :, 1] = np.maximum(opens, paths)
    values[:, :, 2] = np.minimum(opens, paths)
    values[:, :, 3] = paths
    if volume is not None:
        values[:, :, 4] = volume
    return values
