"""Phase 3 closing benchmark: a forecast the way the app runs it.

    cd engine && uv run python bench/phase3_workload.py --profile economy \\
        --out bench/results/phase3f/workload_economy.json

Baselines always run, in a temporary data folder, offline. ``--weights`` adds
Chronos-Bolt and Kronos only when the worker environment is already set up and
the pinned files are already in a local Hugging Face cache. It does not
download. ``--ballast-gb 2`` holds 2 GB for the run and labels the result as an
approximated 16 GB measurement on this 18 GB Mac.

``phys_footprint`` of this process is sampled every 250 ms. The run exits
non-zero when a cell that ran is over the profile model budget (peak times
1.25), the status request fails, the forecast does not finish, or a worker pid
is still alive afterwards.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import tempfile
import threading
import time
from pathlib import Path
from typing import Any

import numpy as np
import pyarrow as pa
from fastapi.testclient import TestClient

from quantora_engine.api.app import create_app
from quantora_engine.context import EngineContext
from quantora_engine.core.paths import ENV_VAR, DataPaths
from quantora_engine.core.secrets import SecretStore
from quantora_engine.data.bars import merge_bars
from quantora_engine.data.symbols import SymbolRef
from quantora_engine.hardware.footprint import phys_footprint
from quantora_engine.hardware.probes import read_pressure_level
from quantora_engine.models.catalog import ModelSpec, WeightFile, get_spec
from quantora_engine.models.install import matching, weight_path
from quantora_engine.models.registry import environment_ready, worker_root
from quantora_engine.models.sizing import RESIDENCY_SAFETY
from quantora_engine.resources.profiles import PROFILES

DONE = ("completed", "failed", "cancelled", "interrupted")
TOKEN = "bench-token-0123456789abcdef0123456789abcdef"
PORT = 48126
HOUR_MS = 3_600_000
T0 = 1_700_000_000_000
SAMPLE_S = 0.25
WEIGHT_MODELS = ("chronos-bolt-small", "kronos-base")
KNOWN_HUB = Path("/tmp/quantora-phase3a-kronos-R7t7/hf/hub")


def within_model_budget(peak_bytes: int, budget_mb: int) -> bool:
    """True when peak times the residency factor still fits the model budget."""
    return peak_bytes * RESIDENCY_SAFETY <= budget_mb * 1024 * 1024


class Sampler(threading.Thread):
    """Peak phys_footprint of this process, overall and since the last phase."""

    def __init__(self) -> None:
        super().__init__(daemon=True)
        self._stop_event = threading.Event()
        self._lock = threading.Lock()
        self.peak = 0
        self._phase = 0

    def run(self) -> None:
        while not self._stop_event.wait(SAMPLE_S):
            self.sample()

    def sample(self) -> None:
        footprint = phys_footprint(os.getpid()) or 0
        with self._lock:
            self.peak = max(self.peak, footprint)
            self._phase = max(self._phase, footprint)

    def phase_peak(self) -> int:
        self.sample()
        with self._lock:
            peak, self._phase = self._phase, 0
        return peak

    def finish(self) -> None:
        self._stop_event.set()
        self.join(timeout=1)
        self.sample()


def _git(*args: str) -> str:
    out = subprocess.run(
        ["git", *args],
        capture_output=True,
        text=True,
        cwd=Path(__file__).resolve().parents[2],
        check=False,
    )
    return out.stdout.strip()


def _hubs() -> list[Path]:
    found: list[Path] = []
    raw = os.environ.get("QUANTORA_HF_CACHE")
    if raw:
        found.append(Path(raw).expanduser())
    found.append(KNOWN_HUB)
    home = os.environ.get("HF_HOME")
    if home:
        found.append(Path(home).expanduser() / "hub")
    found.append(Path.home() / ".cache" / "huggingface" / "hub")
    return found


def _snapshot(weight: WeightFile) -> Path | None:
    folder = f"models--{weight.repo_id.replace('/', '--')}"
    name = weight.path
    for hub in _hubs():
        path = hub / folder / "snapshots" / weight.revision / name
        if path.is_file():
            return path
    return None


def _place(ctx: EngineContext, spec: ModelSpec) -> bool:
    """Link pinned files from a local cache into this run's models folder."""
    staged: list[tuple[WeightFile, Path]] = []
    for weight in spec.weights:
        src = _snapshot(weight)
        if src is None:
            return False
        staged.append((weight, src))
    for weight, src in staged:
        dest = weight_path(ctx.paths.models, spec, weight)
        dest.parent.mkdir(parents=True, exist_ok=True)
        if not dest.exists():
            dest.symlink_to(src.resolve())
        if not matching(dest, weight):
            return False
    return True


def _weights_ready(model_id: str) -> bool:
    spec = get_spec(model_id)
    worker = spec.worker if spec.worker not in {None, "fake"} else model_id
    if not environment_ready(str(worker)):
        return False
    return all(_snapshot(weight) is not None for weight in spec.weights)


def _mps_available() -> bool:
    python = worker_root("kronos") / ".venv" / "bin" / "python"
    if not python.is_file():
        return False
    proc = subprocess.run(
        [str(python), "-c", "import torch; print(int(torch.backends.mps.is_available()))"],
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    return proc.returncode == 0 and proc.stdout.strip() == "1"


def _seed(ctx: EngineContext, n: int) -> int:
    rng = np.random.default_rng(7)
    close = 100.0 * np.exp(np.cumsum(rng.normal(0.0, 0.01, n)))
    open_ = np.concatenate([[100.0], close[:-1]])
    wick = np.abs(rng.normal(0.0, 0.002, n))
    high = np.maximum(open_, close) * (1.0 + wick)
    low = np.minimum(open_, close) * (1.0 - wick)
    volume = rng.uniform(100.0, 1000.0, n)
    ts = [T0 + index * HOUR_MS for index in range(n)]
    instrument_id = ctx.instruments.add(
        SymbolRef(
            provider="binance",
            provider_symbol="BENCH",
            symbol="BENCH",
            asset_class="crypto",
            tz="UTC",
        )
    ).id
    merge_bars(
        ctx.market_db,
        instrument_id,
        "1h",
        "binance",
        pa.table(
            {
                "ts": pa.array(ts, pa.int64()).cast(pa.timestamp("ms", tz="UTC")),
                "open": open_,
                "high": high,
                "low": low,
                "close": close,
                "volume": volume,
                "session": ["na"] * n,
            }
        ),
    )
    ctx.coverage.upsert_from_bars(
        instrument_id, "1h", "binance", volume_scope="single_venue", turnover_kind="none"
    )
    return instrument_id


def _pids(ctx: EngineContext) -> list[int]:
    found: list[int] = []
    for model_id in WEIGHT_MODELS:
        pid = ctx.models.worker_pid(model_id)
        if pid:
            found.append(pid)
    return found


def _settle_pids(ctx: EngineContext, timeout_s: float = 5.0) -> list[int]:
    deadline = time.monotonic() + timeout_s
    pids = _pids(ctx)
    while pids and time.monotonic() < deadline:
        time.sleep(0.05)
        pids = _pids(ctx)
    return pids


def _skipped(
    model_id: str, backend: str, context: int, horizon: int, samples: int
) -> dict[str, Any]:
    return {
        "model_id": model_id,
        "backend": backend,
        "context": context,
        "horizon": horizon,
        "samples": samples,
        "wall_s": 0.0,
        "peak_footprint_bytes": 0,
        "status_latency_s": 0.0,
        "worker_pids_after": [],
        "within_budget": True,
        "status": "skipped_no_weights",
        "task_state": None,
    }


def _run_cell(
    ctx: EngineContext,
    client: TestClient,
    auth: dict[str, str],
    sampler: Sampler,
    *,
    instrument_id: int,
    model_id: str,
    backend: str,
    context: int,
    horizon: int,
    samples: int,
    budget_mb: int,
) -> dict[str, Any]:
    if len(_pids(ctx)) > 1:
        settled = _pids(ctx)
        return {
            "model_id": model_id,
            "backend": backend,
            "context": context,
            "horizon": horizon,
            "samples": samples,
            "wall_s": 0.0,
            "peak_footprint_bytes": sampler.phase_peak(),
            "status_latency_s": 0.0,
            "worker_pids_after": settled,
            "within_budget": False,
            "status": "ran",
            "task_state": "failed",
        }
    sampler.phase_peak()
    body = {
        "model_id": model_id,
        "instrument_id": instrument_id,
        "tf": "1h",
        "source": "binance",
        "context_bars": context,
        "horizon": horizon,
        "samples": samples,
        "backend": backend,
        "sessions": "all",
        "adjust": "raw",
    }
    started = time.monotonic()
    posted = client.post("/forecasts", json=body, headers=auth)
    status_started = time.monotonic()
    status = client.get("/system/status", headers=auth)
    status_s = round(time.monotonic() - status_started, 4)
    task_state = "failed"
    used = backend
    worker_peak = 0
    if posted.status_code == 202:
        task_id = str(posted.json()["task_id"])
        task: dict[str, Any] = {"state": "queued"}
        deadline = time.monotonic() + 600
        while task["state"] not in DONE and time.monotonic() < deadline:
            for pid in _pids(ctx):
                worker_peak = max(worker_peak, phys_footprint(pid) or 0)
            time.sleep(0.05)
            got = client.get(f"/tasks/{task_id}", headers=auth)
            task = got.json() if got.status_code == 200 else {"state": "failed"}
        task_state = str(task.get("state"))
        if task_state == "completed":
            run_id = task.get("result", {}).get("run_id")
            if run_id:
                detail = client.get(f"/forecasts/{run_id}", headers=auth)
                if detail.status_code == 200:
                    used = str(detail.json()["evidence"].get("backend_used", backend))
    wall_s = round(time.monotonic() - started, 4)
    pids = _settle_pids(ctx)
    engine_peak = sampler.phase_peak()
    # The worker is another process. The model budget applies to that footprint.
    peak = max(engine_peak, worker_peak)
    return {
        "model_id": model_id,
        "backend": used,
        "context": context,
        "horizon": horizon,
        "samples": samples,
        "wall_s": wall_s,
        "peak_footprint_bytes": peak,
        "engine_peak_footprint_bytes": engine_peak,
        "worker_peak_footprint_bytes": worker_peak,
        "status_latency_s": status_s,
        "worker_pids_after": pids,
        "within_budget": within_model_budget(peak, budget_mb),
        "status": "ran",
        "task_state": task_state,
        "status_http": status.status_code,
    }


def _cell_ok(cell: dict[str, Any]) -> bool:
    if cell["status"] != "ran":
        return True
    return bool(
        cell["task_state"] == "completed"
        and cell["within_budget"]
        and cell.get("status_http") == 200
        and cell["worker_pids_after"] == []
    )


def run(args: argparse.Namespace) -> dict[str, Any]:
    bars = max(args.bars, 256 if args.weights else args.bars)
    ballast_gb = 0.0
    approximated = False
    ballast_skipped: str | None = None
    stop = threading.Event()
    ballast_thread: threading.Thread | None = None
    if args.ballast_gb:
        if read_pressure_level() >= 4:
            ballast_skipped = "critical pressure"
        else:
            held = threading.Event()
            from ballast import run as hold_ballast

            ballast_thread = threading.Thread(
                target=lambda: hold_ballast(args.ballast_gb, stop=stop, on_hold=held.set),
                daemon=True,
            )
            ballast_thread.start()
            if held.wait(180):
                ballast_gb = float(args.ballast_gb)
                approximated = True
            else:
                stop.set()
                ballast_skipped = "ballast did not hold"
    with tempfile.TemporaryDirectory(prefix="quantora-bench-") as tmp:
        os.environ[ENV_VAR] = tmp
        ctx = EngineContext.create(DataPaths.from_env(), SecretStore())
        sampler = Sampler()
        app = create_app(ctx, TOKEN, lambda: PORT)
        result: dict[str, Any] = {}
        try:
            with TestClient(app, base_url=f"http://127.0.0.1:{PORT}") as client:
                profile = client.portal.call(ctx.apply_profile, args.profile)  # type: ignore[union-attr]
                sampler.start()
                instrument_id = _seed(ctx, bars)
                auth = {"Authorization": f"Bearer {TOKEN}"}
                budget = int(profile.model_budget_mb)
                samples = int(profile.default_samples)
                cells: list[dict[str, Any]] = []
                for model_id in ("baseline:last", "baseline:drift"):
                    cells.append(
                        _run_cell(
                            ctx,
                            client,
                            auth,
                            sampler,
                            instrument_id=instrument_id,
                            model_id=model_id,
                            backend="auto",
                            context=64,
                            horizon=12,
                            samples=samples,
                            budget_mb=budget,
                        )
                    )
                if args.weights:
                    ready = {model_id: _weights_ready(model_id) for model_id in WEIGHT_MODELS}
                    mps = _mps_available() if ready["kronos-base"] else False
                    plan = [
                        ("chronos-bolt-small", "cpu", 256, 12, 1),
                        ("kronos-base", "cpu", 256, 12, 1),
                    ]
                    if mps:
                        plan.append(("kronos-base", "auto", 256, 12, 1))
                    for model_id, backend, context, horizon, count in plan:
                        if not ready[model_id]:
                            cells.append(_skipped(model_id, backend, context, horizon, count))
                            continue
                        if not _place(ctx, get_spec(model_id)):
                            cells.append(_skipped(model_id, backend, context, horizon, count))
                            continue
                        cells.append(
                            _run_cell(
                                ctx,
                                client,
                                auth,
                                sampler,
                                instrument_id=instrument_id,
                                model_id=model_id,
                                backend=backend,
                                context=context,
                                horizon=horizon,
                                samples=count,
                                budget_mb=budget,
                            )
                        )
                sampler.finish()
                result = {
                    "ok": all(_cell_ok(cell) for cell in cells),
                    "machine": {
                        "memory_bytes": ctx.hardware.memsize_bytes,
                        "git_commit": _git("rev-parse", "HEAD"),
                        "git_dirty": bool(_git("status", "--porcelain")),
                    },
                    "profile": profile.name,
                    "model_budget_mb": budget,
                    "ballast_gb": ballast_gb,
                    "approximated_16gb": approximated,
                    "ballast_skipped": ballast_skipped,
                    "bars": bars,
                    "cells": cells,
                }
        finally:
            ctx.close()
    if ballast_thread is not None:
        stop.set()
        ballast_thread.join(timeout=5)
    return result


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0] if __doc__ else None)
    parser.add_argument("--profile", choices=sorted(PROFILES), default="economy")
    parser.add_argument("--bars", type=int, default=80)
    parser.add_argument("--weights", action="store_true")
    parser.add_argument("--ballast-gb", type=float, default=0.0)
    parser.add_argument("--out", type=Path, default=None)
    args = parser.parse_args()
    result = run(args)
    text = json.dumps(result, indent=2) + "\n"
    if args.out is not None:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(text)
    print(text, end="")
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
