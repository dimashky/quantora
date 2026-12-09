"""The Phase 3 closing benchmark: the budget gate, and a baseline run in a tmp folder."""

from __future__ import annotations

import importlib.util
import json
import subprocess
import sys
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[2] / "bench" / "phase3_workload.py"
# Economy model budget is 3072 MiB. 692553312 is the recorded CPU peak at
# context 512, horizon 120, batch 5 (spike2_memory.json).
_PASS_PEAK = 692_553_312
_BUDGET_MB = 3072


def _load():
    spec = importlib.util.spec_from_file_location("phase3_workload", SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_within_model_budget() -> None:
    gate = _load().within_model_budget
    assert gate(_PASS_PEAK, _BUDGET_MB) is True
    over = int(_BUDGET_MB * 1024 * 1024 / 1.25) + 1
    assert gate(over, _BUDGET_MB) is False


def test_bench_runs_baselines_only(tmp_path: Path) -> None:
    out = tmp_path / "result.json"
    proc = subprocess.run(
        [sys.executable, str(SCRIPT), "--profile", "economy", "--bars", "80", "--out", str(out)],
        capture_output=True,
        text=True,
        timeout=180,
        check=False,
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr
    result = json.loads(out.read_text())
    assert result["ok"] is True
    assert result["approximated_16gb"] is False
    assert result["profile"] == "economy"
    cells = result["cells"]
    assert [cell["model_id"] for cell in cells] == ["baseline:last", "baseline:drift"]
    for cell in cells:
        assert cell["status"] == "ran"
        assert cell["context"] == 64
        assert cell["horizon"] == 12
        assert cell["within_budget"] is True
        assert cell["worker_pids_after"] == []
        assert cell["status_latency_s"] >= 0
