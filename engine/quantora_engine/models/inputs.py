"""Turn stored bars into the arrays a worker sees. Zeros are not treated as measured volume."""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from quantora_engine.data.flags import MISSING_VOLUME_BIT
from quantora_engine.models.contract import context_hash


@dataclass(frozen=True)
class ModelInput:
    ts_context: np.ndarray
    ohlcv: np.ndarray
    flags: np.ndarray
    ts_future: np.ndarray
    volume_used: bool
    volume_reason: str
    missing_volume_bars: int
    context_hash: str


def build_model_input(
    ts: np.ndarray,
    ohlcv: np.ndarray,
    flags: np.ndarray,
    *,
    as_of: int,
    context_bars: int,
    future_ts: np.ndarray,
    volume_mode: str,
) -> ModelInput:
    """Keep bars at or before `as_of`. Later bars are not read into the hash."""
    chosen = ts <= as_of
    ts_c = ts[chosen][-context_bars:]
    values = ohlcv[chosen][-context_bars:]
    flag_c = flags[chosen][-context_bars:]
    missing = int(np.sum((flag_c.astype(np.uint32) & MISSING_VOLUME_BIT) != 0))
    if volume_mode == "omit" or missing:
        sent = values[:, :4] if values.shape[1] >= 5 else values
        used = False
        reason = (
            "Volume was omitted because you asked to leave it out."
            if volume_mode == "omit"
            else f"Volume was omitted because {missing} context bars have no measured volume."
        )
    else:
        sent = values
        used = True
        reason = "Every context bar has a measured volume, so volume was sent to the model."
    return ModelInput(
        ts_context=ts_c,
        ohlcv=sent,
        flags=flag_c,
        ts_future=future_ts,
        volume_used=used,
        volume_reason=reason,
        missing_volume_bars=missing,
        context_hash=context_hash(sent),
    )
