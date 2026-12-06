"""The analysis benchmark runs end to end on a small series, offline, in a temporary folder."""

import json
import subprocess
import sys
from pathlib import Path

from bench import analysis_compute
from quantora_engine.analysis.registry import REGISTRY


def test_bench_runs_on_20k_bars(tmp_path: Path) -> None:
    out = tmp_path / "result.json"
    proc = subprocess.run(
        [
            sys.executable,
            str(Path(analysis_compute.__file__)),
            "--profile", "economy", "--bars", "20000", "--tf", "1m", "--out", str(out),
        ],
        capture_output=True,
        text=True,
        timeout=300,
        check=False,
    )  # fmt: skip
    assert proc.returncode == 0, proc.stdout + proc.stderr
    result = json.loads(out.read_text())
    assert result["bars"] == 20_000
    assert result["ok"] is True
    assert set(result["indicators"]) == set(REGISTRY) and len(result["indicators"]) == 22
    assert result["outputs"] == sum(len(d.outputs) for d in REGISTRY.values())
    assert result["within_budget"] is True
    assert result["cache_within_cap"] is True
    assert result["cold"]["stale_chunks_after"] == 0
    assert result["warm"]["stale_chunks"] == 0  # nothing to compute the second time
    requests = len(analysis_compute.GROUPS)  # 100 new bars touch the last chunk(s) of each
    assert requests <= result["append"]["stale_chunks"] <= 2 * requests
    assert result["append"]["stale_chunks_after"] == 0
    assert result["cache_bytes"] > 0
    assert "peak_footprint_mb" in result
