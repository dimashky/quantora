from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path


def test_openapi_schema_builds_offline(tmp_path: Path) -> None:
    scratch = tmp_path / "scratch"
    scratch.mkdir()
    env = {**os.environ, "TMPDIR": str(scratch)}
    env.pop("QUANTORA_DATA_DIR", None)
    proc = subprocess.run(
        [sys.executable, "-m", "quantora_engine.openapi"],
        capture_output=True,
        text=True,
        env=env,
        timeout=60,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr
    schema = json.loads(proc.stdout)
    for path in (
        "/bars",
        "/providers",
        "/tasks/{task_id}",
        "/analysis/indicators",
        "/analysis/series",
        "/analysis/cache/clear",
    ):
        assert path in schema["paths"]
    assert list(scratch.iterdir()) == []  # the temp data dir was removed
    # deterministic output: a second run is byte-identical
    again = subprocess.run(
        [sys.executable, "-m", "quantora_engine.openapi"],
        capture_output=True,
        text=True,
        env=env,
        timeout=60,
        check=False,
    )
    assert again.stdout == proc.stdout
