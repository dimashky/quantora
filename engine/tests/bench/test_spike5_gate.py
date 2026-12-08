"""The spike 5 gate. Chronos-Bolt passes on its own numbers. TimesFM wins only by beating it."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

BENCH = Path(__file__).resolve().parents[2] / "bench" / "phase3d"


def _load():
    if str(BENCH) not in sys.path:
        sys.path.insert(0, str(BENCH))
    path = BENCH / "spike5_alternative.py"
    spec = importlib.util.spec_from_file_location("phase3d_spike5", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _chronos(**over: object) -> dict[str, object]:
    row: dict[str, object] = {
        "peak_bytes": 800_000_000,
        "latency_h48_s": 2.0,
        "suffixes": [".json", ".safetensors"],
        "licence_excerpt": "Apache License 2.0",
        "cpu_ok": True,
    }
    row.update(over)
    return row


def _timesfm(**over: object) -> dict[str, object]:
    row: dict[str, object] = {
        "peak_bytes": 900_000_000,
        "latency_h48_s": 3.0,
        "licence_excerpt": "Apache License 2.0",
        "works": True,
    }
    row.update(over)
    return row


def test_chronos_passes_when_it_meets_the_gate_and_timesfm_does_not_beat_it() -> None:
    gate = _load().gate
    assert gate(_chronos(), _timesfm()) == "pass_chronos"


def test_timesfm_wins_only_when_it_is_smaller_faster_and_licensed() -> None:
    gate = _load().gate
    assert (
        gate(
            _chronos(),
            _timesfm(peak_bytes=700_000_000, latency_h48_s=1.0),
        )
        == "timesfm_wins"
    )
    assert gate(_chronos(), _timesfm(peak_bytes=700_000_000, latency_h48_s=4.0)) == "pass_chronos"
    assert (
        gate(
            _chronos(),
            _timesfm(peak_bytes=700_000_000, latency_h48_s=1.0, licence_excerpt=""),
        )
        == "pass_chronos"
    )


def test_chronos_fails_closed_on_the_design_limits() -> None:
    gate = _load().gate
    assert gate(_chronos(peak_bytes=1024**3 + 1), _timesfm()) == "both_fail"
    assert gate(_chronos(latency_h48_s=5.1), _timesfm()) == "both_fail"
    assert gate(_chronos(suffixes=[".safetensors", ".bin"]), _timesfm()) == "both_fail"
    assert gate(_chronos(licence_excerpt=""), _timesfm()) == "both_fail"
    assert gate(_chronos(cpu_ok=False), _timesfm()) == "both_fail"
    assert gate(_chronos(suffixes=[]), _timesfm()) == "both_fail"
