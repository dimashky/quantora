"""Indicator kernels: pure functions of arrays plus carried state."""

from collections.abc import Callable

import numpy as np
from numpy.typing import NDArray

from quantora_engine.analysis.kernels import recursive, rolling
from quantora_engine.analysis.kernels.state import (
    KernelInput,
    State,
    anchor_keys,
    decode_state,
    encode_state,
    slot_keys,
)
from quantora_engine.analysis.registry import ResolvedSpec

Kernel = Callable[
    [ResolvedSpec, KernelInput, State | None],
    tuple[dict[str, NDArray[np.float64]], State],
]

# Keyed by indicator id.
KERNELS: dict[str, Kernel] = {
    "ema": recursive.ema,
    "rsi": recursive.rsi,
    "macd": recursive.macd,
    "atr": recursive.atr,
    "obv": recursive.obv,
    "adx": recursive.adx,
    "supertrend": recursive.supertrend,
    "keltner": recursive.keltner,
    "ad": recursive.ad,
    "stochrsi": recursive.stochrsi,
    "vwap": recursive.vwap,
    "sma": rolling.sma,
    "bbands": rolling.bbands,
    "relvol": rolling.relvol,
    "relvol_tod": rolling.relvol_tod,
    "pv_flow": rolling.pv_flow,
    "breakout": rolling.breakout,
    "stoch": rolling.stoch,
    "willr": rolling.willr,
    "roc": rolling.roc,
    "cci": rolling.cci,
    "cmf": rolling.cmf,
    "mfi": rolling.mfi,
    "hv": rolling.hv,
    "ichimoku": rolling.ichimoku,
    "swing": rolling.swing,
}


def run_kernel(
    rs: ResolvedSpec, x: KernelInput, state: State | None
) -> tuple[dict[str, NDArray[np.float64]], State]:
    kernel = KERNELS.get(rs.id)
    if kernel is None:
        raise NotImplementedError(f"no kernel for indicator '{rs.id}' yet")
    return kernel(rs, x, state)


__all__ = [
    "KERNELS",
    "KernelInput",
    "State",
    "anchor_keys",
    "decode_state",
    "encode_state",
    "run_kernel",
    "slot_keys",
]
