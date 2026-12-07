"""The Phase 2 workload benchmark runs end to end on a tiny library, offline, in a tmp folder."""

import json
import subprocess
import sys
from pathlib import Path

SCRIPT = Path(__file__).parents[2] / "bench" / "phase2_workload.py"


def test_bench_runs_on_a_tiny_library(tmp_path: Path) -> None:
    out = tmp_path / "result.json"
    proc = subprocess.run(
        [
            sys.executable,
            str(SCRIPT),
            "--profile", "economy", "--instruments", "24", "--daily-years", "1",
            "--hourly-instruments", "4", "--hourly-years", "1", "--chart-bars", "20000",
            "--chart-runs", "1", "--request-runs", "2", "--out", str(out),
        ],
        capture_output=True,
        text=True,
        timeout=300,
        check=False,
    )  # fmt: skip
    assert proc.returncode == 0, proc.stdout + proc.stderr
    r = json.loads(out.read_text())
    assert r["ok"] is True and r["within_budget"] is True
    assert r["library"]["instruments"] == 24 and r["library"]["with_1h"] == 4
    assert r["library"]["without_volume"] == 2
    sc = r["scenarios"]
    assert sc["a_scan_cold"]["scanned"] == 24
    assert sc["a_scan_cold"]["batch_sizes"]["max"] <= 8
    assert sc["a_scan_after_appended_bar"]["scanned"] == 24
    assert sc["b_chart_solo"]["cache"]["within_cap"] is True
    assert set(sc["c_requests_solo"]) >= {"stats", "levels", "patterns", "mtf", "correlation"}
    d = sc["d_combined"]
    assert d["scan"]["scanned"] == 24
    assert d["rounds"] >= 2 and d["requests_by_task_states"]
    assert "peak_footprint_mb" in d
