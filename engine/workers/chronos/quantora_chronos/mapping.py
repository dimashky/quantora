"""Torch-free Chronos checks. One quantile batch, and no truncation."""

from __future__ import annotations

import math

import numpy as np

from quantora_chronos.errors import AdapterError, NetworkAttempt
from quantora_chronos.pins import CONTEXT_LENGTH, PREDICTION_LENGTH

_UNIMPLEMENTED = (
    "not currently implemented",
    "not implemented",
    "unimplemented",
    "unsupported",
)


def close_series(context: np.ndarray, context_length: int = CONTEXT_LENGTH) -> np.ndarray:
    """The close column. A longer series is refused, never shortened."""
    table = np.asarray(context)
    if table.ndim == 1:
        series = table
    elif table.ndim == 2 and table.shape[1] >= 1:
        index = 3 if table.shape[1] >= 4 else int(table.shape[1]) - 1
        series = table[:, index]
    else:
        raise AdapterError("bad_input", "The context has no close series.")
    values = np.asarray(series, dtype=np.float64).reshape(-1)
    if values.size < 1:
        raise AdapterError("bad_input", "The context has no close series.")
    if not bool(np.isfinite(values).all()):
        raise AdapterError("bad_input", "The context has a non-finite value.")
    if int(values.size) > context_length:
        raise AdapterError("bad_input", "The context is longer than this model can read.")
    return values


def check_horizon(horizon: int, prediction_length: int = PREDICTION_LENGTH) -> None:
    """A longer horizon is refused. Chronos would otherwise forecast again."""
    if horizon < 1 or horizon > prediction_length:
        raise AdapterError(
            "bad_input", "The horizon is longer than this model was trained to forecast."
        )


def select_levels(requested: list[float] | None, trained: tuple[float, ...] = ()) -> list[float]:
    """`None` means every trained level, in order. Any other level is refused."""
    if requested is None:
        return [float(level) for level in trained]
    if not requested:
        raise AdapterError("bad_input", "Name at least one quantile level.")
    chosen: list[float] = []
    for level in requested:
        match = _match(float(level), trained)
        if match is None:
            raise AdapterError("bad_input", "That quantile level is not one this model returns.")
        chosen.append(match)
    return chosen


def quantile_batch(
    prediction: np.ndarray,
    trained: tuple[float, ...],
    requested: list[float] | None,
    horizon: int,
) -> np.ndarray:
    """One `[Q, H, 1]` array. Rows follow the selected levels."""
    table = np.asarray(prediction, dtype=np.float64)
    if table.ndim == 3 and int(table.shape[0]) == 1:
        table = table[0]
    if table.ndim != 2:
        raise AdapterError("bad_output", "The forecast returned an unexpected table.")
    chosen = select_levels(requested, trained)
    if int(table.shape[0]) != len(trained) or int(table.shape[1]) < horizon:
        raise AdapterError("bad_output", "The forecast returned an unexpected table.")
    indexes = [_index(level, trained) for level in chosen]
    rows = np.asarray(table[indexes, :horizon], dtype=np.float64)
    if not bool(np.isfinite(rows).all()):
        raise AdapterError("bad_output", "The forecast returned a non-finite value.")
    return rows.reshape(len(chosen), horizon, 1)


def classify_error(exc: BaseException, backend: str) -> tuple[str, bool]:
    """`(code, retryable_on_cpu)` for an exception raised while forecasting."""
    if isinstance(exc, NetworkAttempt):
        return ("network_attempt", False)
    if isinstance(exc, ValueError):
        return ("bad_input", False)
    if isinstance(exc, (RuntimeError, NotImplementedError)):
        text = str(exc).lower()
        if "mps" in text and any(phrase in text for phrase in _UNIMPLEMENTED):
            return ("mps_unsupported_op", True)
        if "out of memory" in text:
            if backend == "mps":
                return ("mps_oom", True)
            if backend == "cpu":
                return ("oom", False)
    return ("internal", False)


def _match(level: float, trained: tuple[float, ...]) -> float | None:
    for item in trained:
        if math.isclose(level, float(item), rel_tol=0.0, abs_tol=1e-6):
            return float(item)
    return None


def _index(level: float, trained: tuple[float, ...]) -> int:
    for index, item in enumerate(trained):
        if math.isclose(level, float(item), rel_tol=0.0, abs_tol=1e-6):
            return index
    raise AdapterError("bad_input", "That quantile level is not one this model returns.")
