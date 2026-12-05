"""Indicator kernels: pure functions of arrays plus carried state."""

from collections.abc import Callable

import numpy as np
from numpy.typing import NDArray

from quantora_engine.analysis.kernels import rolling
from quantora_engine.analysis.kernels.state import (
    KernelInput,
    State,
    anchor_keys,
    decode_state,
    encode_state,
)
from quantora_engine.analysis.registry import ResolvedSpec

Kernel = Callable[
    [ResolvedSpec, KernelInput, State | None],
    tuple[dict[str, NDArray[np.float64]], State],
]

# Keyed by indicator id; later tasks add the recursive and anchored kernels here.
KERNELS: dict[str, Kernel] = {
    "sma": rolling.sma,
    "bbands": rolling.bbands,
    "relvol": rolling.relvol,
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
]
