"""Kernel input, carried state encoding and session anchor keys."""

import json
import math
import re
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any
from zoneinfo import ZoneInfo

import numpy as np
from numpy.typing import NDArray

State = dict[str, Any]  # JSON-able once encoded; floats travel as float.hex()

_HEX_FLOAT = re.compile(r"^-?0x[0-9a-f.]+p[+-]\d+$|^-?inf$|^nan$")
_NY = "America/New_York"
_HOUR_MS = 3_600_000


@dataclass(frozen=True)
class KernelInput:
    ts: NDArray[np.int64]
    high: NDArray[np.float64]
    low: NDArray[np.float64]
    close: NDArray[np.float64]
    volume: NDArray[np.float64]
    volume_missing: NDArray[np.bool_]
    anchor: NDArray[np.int64]  # session key for vwap (see anchor_keys)
    slot: NDArray[np.int64]  # minute of the exchange (or UTC) day, 0..1439 (see slot_keys)
    periods_per_year: float  # bars per year for this timeframe and asset class


def _enc(v: Any) -> Any:
    if isinstance(v, float):
        return v.hex() if math.isfinite(v) else repr(v)
    if isinstance(v, dict):
        return {k: _enc(x) for k, x in v.items()}
    if isinstance(v, list | tuple):
        return [_enc(x) for x in v]
    return v


def _dec(v: Any) -> Any:
    if isinstance(v, str) and _HEX_FLOAT.match(v):
        return float.fromhex(v)
    if isinstance(v, dict):
        return {k: _dec(x) for k, x in v.items()}
    if isinstance(v, list):
        return [_dec(x) for x in v]
    return v


def encode_state(s: State) -> str:
    return json.dumps(_enc(s), sort_keys=True, separators=(",", ":"))


def decode_state(raw: str) -> State:
    out = _dec(json.loads(raw))
    if not isinstance(out, dict):
        raise ValueError("kernel state must be an object")
    return out


def anchor_keys(ts_ms: NDArray[np.int64], asset_class: str) -> NDArray[np.int64]:
    """Session date as days since the epoch.

    Equities and ETFs use the New York date (so post-market bars stay with their
    session and a DST change cannot move a bar); crypto uses the UTC date.
    """
    local = _local_ms(ts_ms, asset_class)
    result: NDArray[np.int64] = local.astype("datetime64[D]").astype(np.int64)
    return result


def slot_keys(ts_ms: NDArray[np.int64], asset_class: str) -> NDArray[np.int64]:
    """Minute of the local day, 0..1439: New York time for equities and ETFs (so 09:30 is
    slot 570 in summer and winter alike), UTC for crypto."""
    local = _local_ms(ts_ms, asset_class)
    day = local.astype("datetime64[D]").astype("datetime64[ms]")
    result: NDArray[np.int64] = ((local - day) // np.timedelta64(60_000, "ms")).astype(np.int64)
    return result


def _local_ms(ts_ms: NDArray[np.int64], asset_class: str) -> NDArray[np.datetime64]:
    """Epoch milliseconds shifted to wall-clock time in the asset class's exchange zone."""
    if asset_class not in ("equity", "etf", "crypto"):
        raise ValueError(f"unknown asset class '{asset_class}'")
    ms = np.asarray(ts_ms, dtype=np.int64)
    if asset_class in ("equity", "etf"):
        # UTC offsets only change on whole hours, so resolve one offset per distinct hour.
        hours = ms // _HOUR_MS
        uniq, inverse = np.unique(hours, return_inverse=True)
        ny = ZoneInfo(_NY)
        offs = np.array(
            [
                datetime.fromtimestamp(int(h) * 3600, tz=UTC).astimezone(ny).utcoffset()
                for h in uniq
            ],
            dtype="timedelta64[s]",
        ).astype("timedelta64[ms]")
        local = ms.astype("datetime64[ms]") + offs[inverse.reshape(-1)]
    else:
        local = ms.astype("datetime64[ms]")
    shifted: NDArray[np.datetime64] = local
    return shifted
