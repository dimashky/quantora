"""Scores for one walk-forward origin. Pending origins are left out."""

from __future__ import annotations

import math
from typing import Any

import numpy as np

SMALL_SAMPLE = 20


def origin_indexes(count: int, context: int, horizon: int) -> list[int]:
    """Last-bar indexes. The step is the horizon, so the future windows do not overlap."""
    indexes: list[int] = []
    cursor = context - 1
    while cursor + horizon < count:
        indexes.append(cursor)
        cursor += horizon
    return indexes


def empty_accum() -> dict[str, Any]:
    return {
        "abs_error": 0.0,
        "sq_error": 0.0,
        "points": 0,
        "dir_hits": 0,
        "dir_points": 0,
        "covered": 0,
        "cover_points": 0,
        "classified": 0,
        "pending": 0,
        "forecast_ms": 0.0,
        "peak_mb": None,
    }


def add_origin(
    accum: dict[str, Any],
    *,
    predicted: np.ndarray,
    actual: np.ndarray,
    last_close: float,
    lows: np.ndarray | None,
    highs: np.ndarray | None,
    forecast_ms: float,
    peak_mb: int | None,
    interval_low: float | None = None,
    interval_high: float | None = None,
) -> None:
    """Fold one classified origin into `accum`. `predicted` and `actual` are one close per step."""
    error = predicted.astype(np.float64) - actual.astype(np.float64)
    accum["abs_error"] = float(accum["abs_error"]) + float(np.abs(error).sum())
    accum["sq_error"] = float(accum["sq_error"]) + float(np.square(error).sum())
    accum["points"] = int(accum["points"]) + int(error.size)
    pred_change = np.diff(np.concatenate([np.array([last_close]), predicted.astype(np.float64)]))
    act_change = np.diff(np.concatenate([np.array([last_close]), actual.astype(np.float64)]))
    accum["dir_hits"] = int(accum["dir_hits"]) + int(
        np.sum(np.sign(pred_change) == np.sign(act_change))
    )
    accum["dir_points"] = int(accum["dir_points"]) + int(pred_change.size)
    if lows is not None and highs is not None:
        inside = (actual.astype(np.float64) >= lows) & (actual.astype(np.float64) <= highs)
        accum["covered"] = int(accum["covered"]) + int(np.sum(inside))
        accum["cover_points"] = int(accum["cover_points"]) + int(actual.size)
    accum["classified"] = int(accum["classified"]) + 1
    accum["forecast_ms"] = float(accum["forecast_ms"]) + float(forecast_ms)
    if peak_mb is not None:
        previous = accum["peak_mb"]
        accum["peak_mb"] = int(peak_mb) if previous is None else max(int(previous), int(peak_mb))
    if interval_low is not None:
        accum["interval_low"] = float(interval_low)
    if interval_high is not None:
        accum["interval_high"] = float(interval_high)


def metrics_from(
    accum: dict[str, Any], *, evaluation_id: str, step: int, elapsed_ms: float
) -> dict[str, Any]:
    points = int(accum["points"])
    classified = int(accum["classified"])
    cover_points = int(accum["cover_points"])
    dir_points = int(accum["dir_points"])
    return {
        "mae": None if points == 0 else float(accum["abs_error"]) / points,
        "rmse": None if points == 0 else math.sqrt(float(accum["sq_error"]) / points),
        "directional_accuracy": None if dir_points == 0 else float(accum["dir_hits"]) / dir_points,
        "interval_coverage": None if cover_points == 0 else float(accum["covered"]) / cover_points,
        "classified_origins": classified,
        "pending_origins": int(accum["pending"]),
        "small_sample": classified < SMALL_SAMPLE,
        "step": step,
        "forecast_ms": float(accum["forecast_ms"]),
        "elapsed_ms": elapsed_ms,
        "peak_mb": accum["peak_mb"],
        "interval_low": accum.get("interval_low"),
        "interval_high": accum.get("interval_high"),
        "calibration": {
            "calibrated": False,
            "evaluation_id": evaluation_id,
            "statement": "This evaluation is stored. Its forecasts stay uncalibrated.",
        },
    }


def join_outcomes(
    ts_future: np.ndarray, found_ts: np.ndarray, found_close: np.ndarray
) -> list[dict[str, object]]:
    """Match stored bars onto forecast timestamps. A missing timestamp stays pending."""
    lookup = {int(ts): float(close) for ts, close in zip(found_ts, found_close, strict=True)}
    rows: list[dict[str, object]] = []
    for ts in ts_future:
        key = int(ts)
        if key in lookup:
            rows.append({"ts": key, "close": lookup[key], "pending": False})
        else:
            rows.append({"ts": key, "close": None, "pending": True})
    return rows
