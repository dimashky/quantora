"""The Phase 4 closing benchmark runs end to end on scripted replies."""

import json
import subprocess
import sys
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[2] / "bench" / "phase4_workload.py"


def test_research_workload_passes_its_gates(tmp_path: Path) -> None:
    out = tmp_path / "r.json"
    proc = subprocess.run(
        [sys.executable, str(SCRIPT), "--profile", "economy", "--bars", "120", "--out", str(out)],
        capture_output=True,
        text=True,
        timeout=180,
        check=False,
        cwd=SCRIPT.parents[1],
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr
    r = json.loads(out.read_text())
    assert r["status"] == "completed" and r["mode"] == "ai"
    assert r["max_resident_models"] <= 1 and r["dangling_citations"] == []
