"""Detects the Mac Quantora runs on (chip, memory, cores, disk)."""

import json
import platform
import shutil
import subprocess
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from quantora_engine.core.errors import UnsupportedHardware

_TIMEOUT_S = 5.0


@dataclass(frozen=True)
class HardwareInfo:
    arm64: bool
    chip: str
    memsize_bytes: int
    p_cores: int
    e_cores: int
    gpu_cores: int | None
    macos: str
    disk_free_bytes: int


def _sysctl(key: str) -> str:
    out = subprocess.run(
        ["/usr/sbin/sysctl", "-n", key],
        capture_output=True,
        text=True,
        timeout=_TIMEOUT_S,
        check=True,
    )
    return out.stdout.strip()


def _profiler() -> dict[str, Any]:
    out = subprocess.run(
        ["/usr/sbin/system_profiler", "SPDisplaysDataType", "-json"],
        capture_output=True,
        text=True,
        timeout=_TIMEOUT_S,
        check=True,
    )
    data = json.loads(out.stdout)
    return data if isinstance(data, dict) else {}


def _gpu_cores(profiler: Callable[[], dict[str, Any]] | None) -> int | None:
    if profiler is None:
        return None
    try:
        return int(profiler()["SPDisplaysDataType"][0]["sppci_cores"])
    except Exception:
        return None


def _get(sysctl: Callable[[str], str], key: str) -> str | None:
    try:
        return sysctl(key).strip()
    except Exception:
        return None


def _int(sysctl: Callable[[str], str], key: str) -> int:
    try:
        return int(_get(sysctl, key) or 0)
    except ValueError:
        return 0


def detect_hardware(
    sysctl: Callable[[str], str] = _sysctl,
    profiler: Callable[[], dict[str, Any]] | None = _profiler,
    *,
    data_dir: Path | None = None,
) -> HardwareInfo:
    macos = platform.mac_ver()[0] or _get(sysctl, "kern.osproductversion") or ""
    return HardwareInfo(
        arm64=_get(sysctl, "hw.optional.arm64") == "1",
        chip=_get(sysctl, "machdep.cpu.brand_string") or "Unknown",
        memsize_bytes=_int(sysctl, "hw.memsize"),
        p_cores=_int(sysctl, "hw.perflevel0.physicalcpu"),
        e_cores=_int(sysctl, "hw.perflevel1.physicalcpu"),
        gpu_cores=_gpu_cores(profiler),
        macos=macos,
        disk_free_bytes=shutil.disk_usage(data_dir or Path.home()).free,
    )


def require_apple_silicon(info: HardwareInfo) -> None:
    if not info.arm64:
        raise UnsupportedHardware(
            "Quantora needs a Mac with Apple Silicon.",
            hint="Intel Macs are not supported.",
        )
