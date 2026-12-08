"""Spike 5: Chronos-Bolt small against official TimesFM.

Throwaway venvs, outside the repo and the Quantora data folder. The engine does not
import either library. The owner command is:

    QUANTORA_DATA_DIR=$(mktemp -d) cd engine && uv run python bench/phase3d/spike5_alternative.py
"""

from __future__ import annotations

import json
import os
import platform
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

PEAK_LIMIT_BYTES = 1024**3
LATENCY_LIMIT_S = 5.0
WEIGHT_SUFFIXES = {".safetensors", ".json"}
_REAL = Path.home() / "Library" / "Application Support" / "Quantora"
CELL = Path(__file__).resolve().parent / "measure_cell.py"
OUT = (
    Path(__file__).resolve().parents[2]
    / "bench"
    / "results"
    / "phase3d"
    / "spike5_alternative.json"
)
OWNER = (
    "QUANTORA_DATA_DIR=$(mktemp -d) cd engine && uv run python bench/phase3d/spike5_alternative.py"
)


def gate(chronos: dict[str, Any], timesfm: dict[str, Any]) -> str:
    """`pass_chronos`, `timesfm_wins`, or `both_fail`. Thresholds stay the design's."""
    if _timesfm_wins(chronos, timesfm):
        return "timesfm_wins"
    if _chronos_passes(chronos):
        return "pass_chronos"
    return "both_fail"


def _chronos_passes(row: dict[str, Any]) -> bool:
    peak = row.get("peak_bytes")
    latency = row.get("latency_h48_s")
    suffixes = {str(item) for item in row.get("suffixes") or []}
    licence = str(row.get("licence_excerpt") or "").strip()
    return (
        isinstance(peak, int)
        and not isinstance(peak, bool)
        and peak <= PEAK_LIMIT_BYTES
        and isinstance(latency, (int, float))
        and not isinstance(latency, bool)
        and float(latency) <= LATENCY_LIMIT_S
        and bool(suffixes)
        and suffixes <= WEIGHT_SUFFIXES
        and bool(licence)
        and row.get("cpu_ok") is True
    )


def _timesfm_wins(chronos: dict[str, Any], timesfm: dict[str, Any]) -> bool:
    numbers = (
        chronos.get("peak_bytes"),
        timesfm.get("peak_bytes"),
        chronos.get("latency_h48_s"),
        timesfm.get("latency_h48_s"),
    )
    if any(not isinstance(item, (int, float)) or isinstance(item, bool) for item in numbers):
        return False
    c_peak, t_peak, c_latency, t_latency = numbers
    licence = str(timesfm.get("licence_excerpt") or "").strip()
    return (
        int(t_peak) < int(c_peak)
        and float(t_latency) < float(c_latency)
        and bool(licence)
        and timesfm.get("works") is True
    )


def _data_dir() -> Path:
    raw = os.environ.get("QUANTORA_DATA_DIR")
    path = (
        Path(raw).expanduser().resolve() if raw else Path(tempfile.mkdtemp(prefix="quantora-3d-"))
    )
    real = _REAL.resolve()
    if path == real or real in path.parents:
        raise RuntimeError(f"Refusing to use the real data folder: {path}")
    path.mkdir(parents=True, exist_ok=True)
    return path


def _log(message: str) -> None:
    print(f"{time.strftime('%H:%M:%S')} {message}", file=sys.stderr, flush=True)


def _venv(root: Path, package: str) -> Path:
    env_dir = root / package.split("[", 1)[0]
    _log(f"install {package} into {env_dir}")
    subprocess.run(["uv", "venv", "--python", "3.12", str(env_dir)], check=True)
    python = env_dir / "bin" / "python"
    subprocess.run(["uv", "pip", "install", "--python", str(python), package], check=True)
    return python


def _run_cell(python: Path, family: str, device: str, hf: Path, out: Path) -> dict[str, Any]:
    from quantora_engine.hardware.footprint import phys_footprint

    env = os.environ.copy()
    env["HF_HOME"] = str(hf)
    env["HF_HUB_CACHE"] = str(hf / "hub")
    env["HUGGINGFACE_HUB_CACHE"] = str(hf / "hub")
    env["HF_HUB_DISABLE_TELEMETRY"] = "1"
    env["TOKENIZERS_PARALLELISM"] = "false"
    env.pop("HF_HUB_OFFLINE", None)
    _log(f"{family} {device}")
    proc = subprocess.Popen(
        [str(python), str(CELL), "--family", family, "--device", device, "--out", str(out)],
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    peak = 0
    while proc.poll() is None:
        footprint = phys_footprint(proc.pid)
        if footprint:
            peak = max(peak, footprint)
        time.sleep(0.05)
    stderr = proc.stderr.read().decode("utf-8", errors="replace") if proc.stderr else ""
    if proc.stdout:
        proc.stdout.read()
    if out.is_file():
        body = json.loads(out.read_text(encoding="utf-8"))
    else:
        body = {"cpu_ok": False, "works": False, "error": "the cell wrote no report"}
    if not isinstance(body, dict):
        body = {"cpu_ok": False, "works": False, "error": "the cell report was not an object"}
    body["peak_bytes"] = peak
    body["exit_code"] = proc.returncode
    body["stderr_tail"] = stderr[-1500:]
    return body


def _licence_excerpt(row: dict[str, Any]) -> str:
    parts: list[str] = []
    for item in row.get("licence_files") or []:
        if isinstance(item, dict) and item.get("excerpt"):
            parts.append(f"{item.get('path')}: {item.get('excerpt')}")
    readme = str(row.get("weights_readme_excerpt") or "").strip()
    if readme:
        parts.append(f"weights README: {readme}")
    return " | ".join(parts)[:1500]


def _summary(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "peak_bytes": row.get("peak_bytes"),
        "latency_h48_s": row.get("latency_h48_s"),
        "suffixes": row.get("suffixes") or [],
        "licence_excerpt": _licence_excerpt(row),
        "cpu_ok": row.get("cpu_ok") is True,
        "works": row.get("works") is True,
        "context_length": row.get("context_length"),
        "prediction_length": row.get("prediction_length"),
        "quantiles": row.get("quantiles"),
        "revision": row.get("revision"),
        "parameter_count": row.get("parameter_count"),
        "truncates_context": row.get("truncates_context"),
        "longer_horizon_runs": row.get("longer_horizon_runs"),
        "volume_support": row.get("volume_support"),
        "repo_id": row.get("repo_id"),
        "package": row.get("package"),
        "torch": row.get("torch"),
        "load_s": row.get("load_s"),
        "latency_s": row.get("latency_s"),
        "output_shape": row.get("output_shape"),
        "files": row.get("files"),
        "error": row.get("error"),
        "mps_peak_bytes": row.get("mps_peak_bytes"),
    }


def _write(body: dict[str, Any]) -> None:
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(body, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    for line in body.get("rulings") or []:
        print(line)


def main() -> int:
    data = _data_dir()
    root = Path(tempfile.mkdtemp(prefix="quantora-phase3d-", dir="/tmp"))
    hf = root / "hf"
    hf.mkdir()
    _log(f"throwaway {root} data {data}")
    try:
        chronos_python = _venv(root, "chronos-forecasting")
        times_python = _venv(root, "timesfm")
    except (subprocess.CalledProcessError, FileNotFoundError) as exc:
        _write(
            {
                "status": "not_run",
                "reason": f"{type(exc).__name__}: {exc}",
                "machine": platform.platform(),
                "owner_command": OWNER,
                "rulings": [
                    "Ruling: spike 5 did not install, so Chronos-Bolt is not added.",
                ],
            }
        )
        return 2
    reports = root / "reports"
    reports.mkdir()
    chronos = _run_cell(chronos_python, "chronos", "cpu", hf, reports / "chronos-cpu.json")
    times = _run_cell(times_python, "timesfm", "cpu", hf, reports / "timesfm-cpu.json")
    chronos_mps = _run_cell(chronos_python, "chronos", "mps", hf, reports / "chronos-mps.json")
    times_mps = _run_cell(times_python, "timesfm", "mps", hf, reports / "timesfm-mps.json")
    chronos["mps_peak_bytes"] = chronos_mps.get("peak_bytes")
    times["mps_peak_bytes"] = times_mps.get("peak_bytes")
    chronos_row = _summary(chronos)
    times_row = _summary(times)
    status = gate(chronos_row, times_row)
    _write(
        {
            "status": status,
            "machine": platform.platform(),
            "peak_limit_bytes": PEAK_LIMIT_BYTES,
            "latency_limit_s": LATENCY_LIMIT_S,
            "owner_command": OWNER,
            "chronos": chronos_row,
            "timesfm": times_row,
            "chronos_mps": _summary(chronos_mps),
            "timesfm_mps": _summary(times_mps),
            "rulings": _rulings(status, chronos_row, times_row),
        }
    )
    return 0 if status == "pass_chronos" else 2


def _rulings(status: str, chronos: dict[str, Any], timesfm: dict[str, Any]) -> list[str]:
    if status == "pass_chronos":
        return [
            "Ruling: Chronos-Bolt small passes spike 5, so it is the alternative model.",
            "Ruling: TimesFM does not replace it.",
            (
                "Ruling: context_length "
                f"{chronos.get('context_length')}, prediction_length "
                f"{chronos.get('prediction_length')}, quantiles {chronos.get('quantiles')}, "
                f"revision {chronos.get('revision')}."
            ),
        ]
    if status == "timesfm_wins":
        return [
            "Ruling: TimesFM beats Chronos-Bolt on memory and latency with a licence excerpt.",
            "Ruling: this plan stops. TimesFM is not implemented here.",
        ]
    return [
        "Ruling: spike 5 did not pass Chronos-Bolt and TimesFM did not win.",
        "Ruling: the Chronos adapter is not added.",
        f"Ruling: chronos error {chronos.get('error')}; timesfm error {timesfm.get('error')}.",
    ]


if __name__ == "__main__":
    sys.exit(main())
