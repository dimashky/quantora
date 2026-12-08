"""Torch-free forecast mapping. Numpy and pandas only."""

from __future__ import annotations

from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import numpy as np
import pandas as pd

from quantora_kronos.errors import AdapterError, NetworkAttempt
from quantora_kronos.pins import MAX_CONTEXT

_UNIMPLEMENTED = (
    "not currently implemented",
    "not implemented",
    "unimplemented",
    "unsupported",
)


def seed_for(run_seed: int, first_sample: int) -> int:
    """31-bit mix. The same pair always returns the same seed."""
    mixed = (int(run_seed) * 0x9E3779B1) ^ (int(first_sample) * 0x85EBCA6B)
    return mixed & 0x7FFFFFFF


def plan_batches(samples: int, sample_batch: int) -> list[tuple[int, int]]:
    """`(first_sample, count)` pairs that cover `samples` without overlapping."""
    if sample_batch < 1:
        raise AdapterError("bad_input", "The sample batch is not usable.")
    batches: list[tuple[int, int]] = []
    first = 0
    remaining = samples
    while remaining > 0:
        count = min(sample_batch, remaining)
        batches.append((first, count))
        first += count
        remaining -= count
    return batches


def wallclock(ts_ms: np.ndarray, tz: str) -> pd.Series[pd.Timestamp]:
    """Naive datetimes whose clock shows `tz`. Names must be zoneinfo names."""
    try:
        ZoneInfo(tz)
    except ZoneInfoNotFoundError as exc:
        raise AdapterError("bad_input", "The timezone is not a known zone name.") from exc
    utc = pd.to_datetime(np.asarray(ts_ms, dtype=np.int64), unit="ms", utc=True)
    # tz_localize(None) keeps the local clock. tz_convert(None) would switch it to UTC.
    local = pd.Series(utc).dt.tz_convert(tz).dt.tz_localize(None)
    return local


def build_frame(context: np.ndarray, turnover: np.ndarray | None) -> pd.DataFrame:
    """OHLC, plus volume when the context has it, plus amount only when turnover is given."""
    frame = pd.DataFrame(
        {
            "open": context[:, 0],
            "high": context[:, 1],
            "low": context[:, 2],
            "close": context[:, 3],
        }
    )
    if context.shape[1] == 5:
        frame["volume"] = context[:, 4]
    if turnover is not None:
        frame["amount"] = np.asarray(turnover, dtype=np.float64)
    return frame


def check_inputs(
    context: np.ndarray,
    timestamps: np.ndarray,
    future: np.ndarray,
    turnover: np.ndarray | None,
    horizon: int,
    *,
    min_context: int,
) -> None:
    """Reject a context this worker must not hand to Kronos. Never truncate."""
    table = np.asarray(context)
    if table.ndim != 2 or table.shape[1] not in (4, 5):
        raise AdapterError("bad_input", "The context must have four or five columns.")
    rows = int(table.shape[0])
    if rows > MAX_CONTEXT:
        raise AdapterError("bad_input", "The context is longer than 512 bars.")
    if rows < min_context:
        raise AdapterError("bad_input", "The context is shorter than the minimum.")
    if not _finite(table):
        raise AdapterError("bad_input", "The context has a non-finite value.")
    stamps = np.asarray(timestamps)
    if stamps.ndim != 1 or int(stamps.shape[0]) != rows:
        raise AdapterError("bad_input", "The timestamps do not match the context.")
    if not _finite(stamps):
        raise AdapterError("bad_input", "The timestamps have a non-finite value.")
    ahead = np.asarray(future)
    if ahead.ndim != 1 or int(ahead.shape[0]) != horizon:
        raise AdapterError("bad_input", "The future timestamps do not match the horizon.")
    if not _finite(ahead):
        raise AdapterError("bad_input", "The future timestamps have a non-finite value.")
    if turnover is not None:
        amount = np.asarray(turnover)
        if amount.ndim != 1 or int(amount.shape[0]) != rows:
            raise AdapterError("bad_input", "The turnover does not match the context.")
        if not _finite(amount):
            raise AdapterError("bad_input", "The turnover has a non-finite value.")
    if rows > 1 and bool(np.any(np.diff(stamps) <= 0)):
        raise AdapterError("bad_input", "The timestamps are not increasing.")


def classify_error(exc: BaseException, backend: str) -> tuple[str, bool]:
    """`(code, retryable_on_cpu)` for an exception raised while drawing."""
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


def _finite(values: np.ndarray) -> bool:
    if values.size == 0:
        return True
    if not np.issubdtype(values.dtype, np.number):
        return False
    return bool(np.isfinite(values).all())
