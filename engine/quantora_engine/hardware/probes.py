"""Low-level macOS probes. They never raise: failures fall back to a safe value."""

import logging
import re
import subprocess
import time
from collections.abc import Callable
from dataclasses import dataclass

log = logging.getLogger(__name__)

SYSCTL = "/usr/sbin/sysctl"
VM_STAT = "/usr/bin/vm_stat"
IOREG = "/usr/sbin/ioreg"
_TIMEOUT_S = 2.0
_LOG_EVERY_S = 60.0

_last_logged: dict[str, float] = {}
_clock: Callable[[], float] = time.monotonic


def _warn_once_a_minute(probe: str, detail: object) -> None:
    now = _clock()
    last = _last_logged.get(probe)
    if last is not None and now - last < _LOG_EVERY_S:
        return
    _last_logged[probe] = now
    log.warning("probe %s failed: %s", probe, detail)


def _run(probe: str, argv: list[str]) -> str | None:
    try:
        done = subprocess.run(argv, capture_output=True, text=True, timeout=_TIMEOUT_S, check=True)
        return done.stdout
    except Exception as exc:
        _warn_once_a_minute(probe, exc)
        return None


@dataclass(frozen=True)
class VmStat:
    page_size: int
    pages_compressed: int  # "Pages occupied by compressor" (compressor occupancy)
    pages_wired: int  # "Pages wired down"
    pageouts: int
    swapins: int
    swapouts: int


_PAGE_SIZE_RE = re.compile(r"page size of (\d+) bytes")
_ZERO = VmStat(16384, 0, 0, 0, 0, 0)


def _vm_value(text: str, label: str) -> int:
    m = re.search(rf"^{re.escape(label)}:\s+(\d+)\.?\s*$", text, re.MULTILINE)
    return int(m.group(1)) if m else 0


def parse_vm_stat(text: str) -> VmStat:
    m = _PAGE_SIZE_RE.search(text)
    return VmStat(
        page_size=int(m.group(1)) if m else _ZERO.page_size,
        pages_compressed=_vm_value(text, "Pages occupied by compressor"),
        pages_wired=_vm_value(text, "Pages wired down"),
        pageouts=_vm_value(text, "Pageouts"),
        swapins=_vm_value(text, "Swapins"),
        swapouts=_vm_value(text, "Swapouts"),
    )


def read_vm_stat() -> VmStat:
    out = _run("vm_stat", [VM_STAT])
    if out is None:
        return _ZERO
    parsed = parse_vm_stat(out)
    if parsed.page_size == 0:
        _warn_once_a_minute("vm_stat", "unparseable output")
        return _ZERO
    return parsed


def read_pressure_level() -> int:
    """macOS memory-pressure level: 1 normal, 2 warn, 4 critical. 1 on any failure."""
    out = _run("pressure_level", [SYSCTL, "-n", "kern.memorystatus_vm_pressure_level"])
    if out is None:
        return 1
    try:
        return int(out.strip())
    except ValueError:
        _warn_once_a_minute("pressure_level", f"unparseable: {out!r}")
        return 1


_UNITS = {"K": 2**10, "M": 2**20, "G": 2**30, "T": 2**40}
_USED_RE = re.compile(r"used\s*=\s*([\d.]+)\s*([KMGT])", re.IGNORECASE)


def parse_swapusage(text: str) -> int:
    """Used swap in bytes from `vm.swapusage`; 0 when it cannot be parsed."""
    m = _USED_RE.search(text)
    if not m:
        return 0
    return int(float(m.group(1)) * _UNITS[m.group(2).upper()])


def read_swapusage() -> int:
    out = _run("swapusage", [SYSCTL, "-n", "vm.swapusage"])
    if out is None:
        return 0
    used = parse_swapusage(out)
    if used == 0 and "used" not in out:
        _warn_once_a_minute("swapusage", f"unparseable: {out!r}")
    return used


_GPU_RE = re.compile(r'"Device Utilization %"\s*=\s*(\d+)')


def parse_gpu_util(text: str) -> float | None:
    m = _GPU_RE.search(text)
    return float(m.group(1)) if m else None


def read_gpu_util() -> float | None:
    out = _run("gpu_util", [IOREG, "-r", "-d", "1", "-c", "IOAccelerator"])
    if out is None:
        return None
    value = parse_gpu_util(out)
    if value is None:
        _warn_once_a_minute("gpu_util", "no Device Utilization % in ioreg output")
    return value
