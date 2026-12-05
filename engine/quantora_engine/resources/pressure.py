"""PressureMachine: turns monitor samples into NORMAL / ELEVATED / CRITICAL.

Pure: no I/O and no clock. Time comes only from `MetricsSample.t`. macOS sits at
pressure level 2 on a healthy 16 GB machine, so the triggers are based on rates.
"""

from collections import deque
from dataclasses import dataclass
from enum import Enum

from quantora_engine.hardware.monitor import MetricsSample

_MB = 2**20

# Thresholds (design section 3). Recalibrated in M7.
WINDOW_S = 60.0
ELEVATED_SWAP_DELTA = 256 * _MB
ELEVATED_COMPRESSED_DELTA = 512 * _MB
ELEVATED_PAGEOUT_RATE = 500.0
ELEVATED_SAMPLES = 3
CRITICAL_LEVEL = 4
CRITICAL_LEVEL_SAMPLES = 2
CRITICAL_SWAP_DELTA = 1024 * _MB
CRITICAL_PAGEOUT_RATE = 2000.0
CRITICAL_PAGEOUT_SAMPLES = 5
EXIT_CALM_SAMPLES = 8


class PressureState(Enum):
    NORMAL = "normal"
    ELEVATED = "elevated"
    CRITICAL = "critical"


@dataclass(frozen=True)
class PressureSignals:
    swap_delta_60s: int
    compressed_delta_60s: int
    pageout_rate: float
    level: int


class PressureMachine:
    def __init__(self) -> None:
        self._state = PressureState.NORMAL
        self._window: deque[MetricsSample] = deque()
        self._prev: MetricsSample | None = None
        self._signals = PressureSignals(0, 0, 0.0, 0)
        self._hot = 0
        self._crit_level = 0
        self._crit_pageouts = 0
        self._calm = 0

    @property
    def state(self) -> PressureState:
        return self._state

    @property
    def signals(self) -> PressureSignals:
        return self._signals

    def update(self, s: MetricsSample) -> PressureState:
        window = self._window
        window.append(s)
        while window[0].t < s.t - WINDOW_S:
            window.popleft()
        oldest = window[0]
        swap_delta = s.swap_used - oldest.swap_used
        comp_delta = s.compressed_bytes - oldest.compressed_bytes

        rate = 0.0
        if self._prev is not None:
            dt = s.t - self._prev.t
            pages = s.pageouts_total - self._prev.pageouts_total
            if dt > 0 and pages > 0:
                rate = pages / dt
        self._prev = s
        self._signals = PressureSignals(swap_delta, comp_delta, rate, s.level)

        elevated_hot = s.level >= 2 and (
            swap_delta >= ELEVATED_SWAP_DELTA
            or comp_delta >= ELEVATED_COMPRESSED_DELTA
            or rate >= ELEVATED_PAGEOUT_RATE
        )
        critical_level = s.level == CRITICAL_LEVEL
        critical_swap = swap_delta >= CRITICAL_SWAP_DELTA
        critical_pageouts = rate >= CRITICAL_PAGEOUT_RATE

        self._hot = self._hot + 1 if elevated_hot else 0
        self._crit_level = self._crit_level + 1 if critical_level else 0
        self._crit_pageouts = self._crit_pageouts + 1 if critical_pageouts else 0

        critical_now = (
            self._crit_level >= CRITICAL_LEVEL_SAMPLES
            or critical_swap
            or self._crit_pageouts >= CRITICAL_PAGEOUT_SAMPLES
        )
        any_critical = critical_level or critical_swap or critical_pageouts

        if critical_now:
            self._state = PressureState.CRITICAL
            self._calm = 0
        elif self._state is PressureState.CRITICAL:
            self._calm = 0 if any_critical else self._calm + 1
            if self._calm >= EXIT_CALM_SAMPLES:
                self._state = PressureState.ELEVATED if elevated_hot else PressureState.NORMAL
                self._calm = 0
        elif self._state is PressureState.ELEVATED:
            self._calm = 0 if elevated_hot else self._calm + 1
            if self._calm >= EXIT_CALM_SAMPLES:
                self._state = PressureState.NORMAL
                self._calm = 0
        elif self._hot >= ELEVATED_SAMPLES:
            self._state = PressureState.ELEVATED
            self._calm = 0
        return self._state
