"""SystemMonitor: samples machine health every period and fans it out to subscribers."""

import asyncio
import logging
import os
import time
from collections.abc import Callable
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

import psutil

from quantora_engine.hardware.footprint import phys_footprint
from quantora_engine.hardware.probes import (
    parse_vm_stat,
    read_gpu_util,
    read_pressure_level,
    read_swapusage,
    read_vm_stat,
)

log = logging.getLogger(__name__)

_SLOW_REFRESH_S = 60.0
_PROCS_REFRESH_S = 10.0
_TOP_N = 5

__all__ = [
    "MetricsSample",
    "SystemMonitor",
    "default_sample_fn",
    "metrics_payload",
    "parse_vm_stat",
]


@dataclass(frozen=True)
class MetricsSample:
    t: float  # wall-clock epoch seconds
    level: int
    swap_used: int
    compressed_bytes: int
    wired_bytes: int
    pageouts_total: int
    cpu_pct: float
    engine_footprint: int | None
    app_footprint: int | None
    top_processes: list[tuple[str, int]]
    gpu_pct: float | None
    disk_free: int
    data_dir_bytes: int | None


def metrics_payload(sample: MetricsSample) -> dict[str, Any]:
    """A sample as the API shows it: like the dataclass, but `t` in epoch milliseconds."""
    return {**asdict(sample), "t": int(sample.t * 1000)}


class _Cached:
    """Calls `fn` at most once per `ttl` seconds; otherwise returns the last value."""

    def __init__(self, fn: Callable[[], Any], ttl: float, clock: Callable[[], float]) -> None:
        self._fn = fn
        self._ttl = ttl
        self._clock = clock
        self._at: float | None = None
        self._value: Any = None

    def get(self) -> Any:
        now = self._clock()
        if self._at is None or now - self._at >= self._ttl:
            self._value = self._fn()
            self._at = now
        return self._value


def _dir_size(path: Path) -> int | None:
    try:
        total = 0
        for root, _dirs, files in os.walk(path):
            for name in files:
                total += os.lstat(os.path.join(root, name)).st_size
        return total
    except OSError:
        return None


def _disk_free(path: Path) -> int:
    import shutil

    try:
        return shutil.disk_usage(path).free
    except OSError:
        return 0


def _top_processes() -> list[tuple[str, int]]:
    # RSS, not phys_footprint: footprint of other users' processes is not readable.
    found: list[tuple[str, int]] = []
    for proc in psutil.process_iter(["name", "memory_info"]):
        try:
            info = proc.info
            mem = info["memory_info"]
            if mem is None:
                continue
            found.append((info["name"] or "?", int(mem.rss)))
        except (psutil.AccessDenied, psutil.NoSuchProcess, psutil.ZombieProcess):
            continue
    found.sort(key=lambda p: p[1], reverse=True)
    return found[:_TOP_N]


def default_sample_fn(
    app_pid: int | None,
    data_dir: Path,
    *,
    clock: Callable[[], float] = time.monotonic,
    disk_free_fn: Callable[[], int] | None = None,
    dir_size_fn: Callable[[], int | None] | None = None,
    top_processes_fn: Callable[[], list[tuple[str, int]]] | None = None,
) -> Callable[[], MetricsSample]:
    """Build the real sampler. Disk numbers refresh every 60 s, the process list every 10 s."""
    disk = _Cached(disk_free_fn or (lambda: _disk_free(data_dir)), _SLOW_REFRESH_S, clock)
    size = _Cached(dir_size_fn or (lambda: _dir_size(data_dir)), _SLOW_REFRESH_S, clock)
    procs = _Cached(top_processes_fn or _top_processes, _PROCS_REFRESH_S, clock)
    engine_pid = os.getpid()

    def sample() -> MetricsSample:
        vm = read_vm_stat()
        return MetricsSample(
            t=time.time(),
            level=read_pressure_level(),
            swap_used=read_swapusage(),
            compressed_bytes=vm.pages_compressed * vm.page_size,
            wired_bytes=vm.pages_wired * vm.page_size,
            pageouts_total=vm.pageouts,
            cpu_pct=float(psutil.cpu_percent(interval=None)),
            engine_footprint=phys_footprint(engine_pid),
            app_footprint=None if app_pid is None else phys_footprint(app_pid),
            top_processes=list(procs.get()),
            gpu_pct=read_gpu_util(),
            disk_free=int(disk.get()),
            data_dir_bytes=size.get(),
        )

    return sample


class SystemMonitor:
    def __init__(self, sample_fn: Callable[[], MetricsSample], period_s: float = 2.0) -> None:
        self._sample_fn = sample_fn
        self._period_s = period_s
        self._subscribers: list[Callable[[MetricsSample], None]] = []
        self._task: asyncio.Task[None] | None = None
        self.latest: MetricsSample | None = None

    def subscribe(self, cb: Callable[[MetricsSample], None]) -> None:
        self._subscribers.append(cb)

    def start(self, loop: asyncio.AbstractEventLoop) -> None:
        if self._task is not None and not self._task.done():
            return
        self._task = loop.create_task(self._run(loop))

    def stop(self) -> None:
        if self._task is not None:
            self._task.cancel()
            self._task = None

    async def _run(self, loop: asyncio.AbstractEventLoop) -> None:
        next_at = loop.time()
        while True:
            try:
                sample = await asyncio.to_thread(self._sample_fn)
            except asyncio.CancelledError:
                raise
            except Exception:
                log.exception("system sample failed; skipping this tick")
            else:
                self.latest = sample
                for cb in list(self._subscribers):
                    try:
                        cb(sample)
                    except Exception:
                        log.exception("metrics subscriber raised")
            next_at += self._period_s
            now = loop.time()
            if next_at < now:  # fell behind (slow sample): resync rather than burst
                next_at = now
            await asyncio.sleep(next_at - now)
