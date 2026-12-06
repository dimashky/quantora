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
    assert result["cache_thrash"] is False
    assert result["ok"] is True
    assert result["indicators"] == analysis_compute.HEAVIEST_8
    assert result["outputs"] == sum(len(REGISTRY[i].outputs) for i in analysis_compute.HEAVIEST_8)
    assert result["within_budget"] is True
    assert result["cache_within_cap"] is True
    assert result["cold"]["stale_chunks_after"] == 0
    assert result["warm"]["stale_chunks"] == 0  # nothing to compute the second time
    assert 1 <= result["append"]["stale_chunks"] <= 2  # 100 new bars touch the last chunk(s)
    assert result["append"]["stale_chunks_after"] == 0
    assert result["cache_bytes"] > 0
    assert "peak_footprint_mb" in result


def test_bench_all_mode_runs_every_indicator_on_20k_bars(tmp_path: Path) -> None:
    out = tmp_path / "all.json"
    proc = subprocess.run(
        [
            sys.executable,
            str(Path(analysis_compute.__file__)),
            "--profile", "economy", "--bars", "20000", "--tf", "1m", "--indicators", "all",
            "--out", str(out),
        ],
        capture_output=True,
        text=True,
        timeout=300,
        check=False,
    )  # fmt: skip
    assert proc.returncode == 0, proc.stdout + proc.stderr
    result = json.loads(out.read_text())
    assert set(result["indicators"]) == set(REGISTRY) and len(result["indicators"]) == 25
    assert result["outputs"] == sum(len(d.outputs) for d in REGISTRY.values())
    assert result["ok"] is True and result["cold"]["stale_chunks_after"] == 0


def test_bench_indicator_selection() -> None:
    groups = analysis_compute._groups("all")
    assert {i for g in groups for i in g} == set(REGISTRY) and all(len(g) <= 8 for g in groups)
    assert analysis_compute._groups(None) == [analysis_compute.HEAVIEST_8]
    assert len(analysis_compute.HEAVIEST_8) == 8
