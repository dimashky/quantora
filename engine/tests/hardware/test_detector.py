import os
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from quantora_engine.core.errors import UnsupportedHardware
from quantora_engine.hardware.detector import detect_hardware, require_apple_silicon
from quantora_engine.hardware.footprint import phys_footprint

KEYS = {
    "hw.optional.arm64": "1",
    "hw.memsize": "19327352832",
    "hw.perflevel0.physicalcpu": "6",
    "hw.perflevel1.physicalcpu": "6",
    "machdep.cpu.brand_string": "Apple M3 Pro",
    "kern.osproductversion": "15.1",
}


def _fake(values: dict[str, str]) -> Callable[[str], str]:
    def sysctl(key: str) -> str:
        if key not in values:
            raise KeyError(key)
        return values[key]

    return sysctl


def test_detect_with_fake_sysctl(tmp_path: Path) -> None:
    info = detect_hardware(
        sysctl=_fake(KEYS),
        profiler=lambda: {"SPDisplaysDataType": [{"sppci_cores": "18"}]},
        data_dir=tmp_path,
    )
    assert info.arm64 is True
    assert info.chip == "Apple M3 Pro"
    assert info.memsize_bytes == 19327352832
    assert info.p_cores == 6
    assert info.e_cores == 6
    assert info.gpu_cores == 18
    assert info.macos
    assert info.disk_free_bytes > 0


def test_missing_keys_and_no_profiler(tmp_path: Path) -> None:
    info = detect_hardware(
        sysctl=_fake({"hw.optional.arm64": "1", "hw.memsize": "8589934592"}),
        profiler=None,
        data_dir=tmp_path,
    )
    assert info.e_cores == 0
    assert info.gpu_cores is None


def test_profiler_failure_gives_none(tmp_path: Path) -> None:
    def boom() -> dict[str, Any]:
        raise RuntimeError("no profiler")

    info = detect_hardware(sysctl=_fake(KEYS), profiler=boom, data_dir=tmp_path)
    assert info.gpu_cores is None


def test_intel_refused(tmp_path: Path) -> None:
    info = detect_hardware(
        sysctl=_fake({**KEYS, "hw.optional.arm64": "0"}), profiler=None, data_dir=tmp_path
    )
    with pytest.raises(UnsupportedHardware) as exc:
        require_apple_silicon(info)
    assert exc.value.code == "hardware.unsupported"


def test_phys_footprint_self() -> None:
    value = phys_footprint(os.getpid())
    assert value is not None
    assert 0 < value < 4 * 2**30


def test_phys_footprint_missing_pid() -> None:
    assert phys_footprint(99999999) is None
