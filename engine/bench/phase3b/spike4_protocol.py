"""Spike 4a: fake-worker protocol timings. Runs in the engine venv. No weights."""

from __future__ import annotations

import asyncio
import hashlib
import os
import signal
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

import numpy as np
from common import machine, refuse_real_data_dir, write_json

OWNER = (
    "QUANTORA_DATA_DIR=$(mktemp -d) "
    "cd engine && uv run --frozen python bench/phase3b/spike4_protocol.py"
)


def log(message: str) -> None:
    print(message, file=sys.stderr, flush=True)


def _alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def _child_env(data: Path) -> dict[str, str]:
    env = {
        "PATH": os.environ.get("PATH", "/usr/bin:/bin:/usr/sbin:/sbin"),
        "HOME": os.environ.get("HOME", "/tmp"),
        "TMPDIR": os.environ.get("TMPDIR", "/tmp"),
        "LANG": os.environ.get("LANG", "C.UTF-8"),
        "QUANTORA_DATA_DIR": str(data),
        "PYTHONUNBUFFERED": "1",
        "PYTHONNOUSERSITE": "1",
    }
    return env


async def _handshake_and_trips(data: Path) -> dict[str, Any]:
    from quantora_protocol.messages import Batch, ForecastCmd, ForecastParams, Init

    from quantora_engine.models.worker import WorkerProcess, load_worker_array

    weights = data / "protocol-weights"
    out = data / "protocol-out"
    weights.mkdir(parents=True, exist_ok=True)
    out.mkdir(parents=True, exist_ok=True)
    worker = WorkerProcess(Path(sys.executable), "fake-model", data, 1)
    started = time.perf_counter()
    ready = await worker.handshake(
        Init(
            protocol=1,
            model_id="fake-model",
            backend="cpu",
            weights_dir=str(weights),
            run_root=str(data / "runs"),
            threads=1,
            log_level="info",
        )
    )
    spawn_to_ready_ms = (time.perf_counter() - started) * 1000
    trips: list[float] = []
    for index in range(1000):
        cmd = ForecastCmd(
            run_id=f"trip-{index}",
            out_dir=str(out / f"t{index}"),
            files={
                "context": "context.arrow",
                "timestamps": "timestamps.arrow",
                "future": "future.arrow",
            },
            params=ForecastParams(
                horizon=1,
                samples=1,
                sample_batch=1,
                seed=7,
                sampling={"temperature": 1.0, "top_k": 0, "top_p": 0.9},
                channels=["close"],
            ),
        )
        t0 = time.perf_counter()
        await worker.exchange(cmd)
        trips.append((time.perf_counter() - t0) * 1000)
    array_dir = out / "large"
    array_dir.mkdir(parents=True, exist_ok=True)
    large = ForecastCmd(
        run_id="large",
        out_dir=str(array_dir),
        files={
            "context": "context.arrow",
            "timestamps": "timestamps.arrow",
            "future": "future.arrow",
        },
        params=ForecastParams(
            horizon=120,
            samples=100,
            sample_batch=100,
            seed=7,
            sampling={"temperature": 1.0, "top_k": 0, "top_p": 0.9},
            channels=["open", "high", "low", "close", "volume", "amount"],
        ),
    )
    t0 = time.perf_counter()
    messages = await worker.exchange(large)
    batch = next(item for item in messages if isinstance(item, Batch))
    array = load_worker_array(array_dir, batch.file)
    array_ms = (time.perf_counter() - t0) * 1000
    worker.kill()
    await worker.reap()
    values = np.asarray(trips, dtype=np.float64)
    return {
        "spawn_to_ready_ms": spawn_to_ready_ms,
        "ready_type": ready.type,
        "forecast_round_trips": 1000,
        "round_trip_p50_ms": float(np.percentile(values, 50)),
        "round_trip_p99_ms": float(np.percentile(values, 99)),
        "round_trip_min_ms": float(np.min(values)),
        "round_trip_max_ms": float(np.max(values)),
        "array_round_trip_ms": array_ms,
        "array_shape": list(array.shape),
        "array_dtype": str(array.dtype),
    }


def _orphan(data: Path) -> dict[str, Any]:
    pid_file = data / "orphan-pids.txt"
    proc = subprocess.Popen(
        [sys.executable, str(Path(__file__).resolve()), "--orphan-parent", str(pid_file)],
        env=_child_env(data),
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
        text=True,
    )
    deadline = time.monotonic() + 30
    text = ""
    while time.monotonic() < deadline:
        if pid_file.is_file():
            text = pid_file.read_text(encoding="utf-8").strip()
            if len(text.split()) >= 2:
                break
        time.sleep(0.05)
    if len(text.split()) < 2:
        proc.kill()
        err = proc.stderr.read() if proc.stderr else ""
        return {
            "status": "error",
            "reason": "parent did not report pids",
            "stderr_tail": err[-400:],
        }
    parent_pid, worker_pid = (int(part) for part in text.split()[:2])
    os.kill(parent_pid, signal.SIGKILL)
    proc.wait(timeout=5)
    started = time.monotonic()
    gone = False
    while time.monotonic() - started < 2:
        if not _alive(worker_pid):
            gone = True
            break
        time.sleep(0.02)
    return {
        "parent_pid": parent_pid,
        "worker_pid": worker_pid,
        "worker_gone_within_2s": gone,
        "worker_gone_s": time.monotonic() - started,
    }


async def _orphan_parent(pid_file: str) -> None:
    from quantora_protocol.messages import Init

    from quantora_engine.models.worker import WorkerProcess

    data = refuse_real_data_dir()
    weights = data / "orphan-weights"
    weights.mkdir(parents=True, exist_ok=True)
    worker = WorkerProcess(Path(sys.executable), "fake-model", data, 1)
    await worker.handshake(
        Init(
            protocol=1,
            model_id="fake-model",
            backend="cpu",
            weights_dir=str(weights),
            run_root=str(data / "runs"),
            threads=1,
            log_level="info",
        )
    )
    Path(pid_file).write_text(f"{os.getpid()} {worker.pid}\n", encoding="utf-8")
    await asyncio.Event().wait()


async def _stop_mid_batch(data: Path) -> dict[str, Any]:
    from quantora_engine.context import EngineContext
    from quantora_engine.core.paths import DataPaths
    from quantora_engine.core.secrets import SecretStore
    from quantora_engine.models.catalog import CATALOG, ModelSpec, WeightFile
    from quantora_engine.models.contract import ForecastRequest
    from quantora_engine.models.install import weight_path

    os.environ["QUANTORA_DATA_DIR"] = str(data)
    paths = DataPaths.from_env()
    paths.ensure()
    ctx = EngineContext.create(paths, SecretStore())
    body = b"{}"
    spec = ModelSpec(
        id="phase3b-fake",
        name="Fake",
        family="fake",
        variant="base",
        licence="test",
        outputs="sample_paths",
        channels=("close",),
        uses_volume=False,
        max_context=512,
        min_context=8,
        max_horizon=48,
        weights=(
            WeightFile(
                "org/model",
                "b" * 40,
                "config.json",
                hashlib.sha256(body).hexdigest(),
                len(body),
            ),
        ),
        worker="fake",
        peak_mb=32,
    )
    CATALOG[spec.id] = spec
    try:
        path = weight_path(ctx.paths.models, spec, spec.weights[0])
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(body)
        scenario = ctx.paths.models / spec.id / "scenario.json"
        scenario.write_text('{"delay_s": 30}', encoding="utf-8")
        await ctx.models.load(spec.id, "cpu")
        task = asyncio.create_task(
            ctx.models.forecast(
                ForecastRequest(
                    model_id=spec.id,
                    instrument_id=1,
                    tf="1m",
                    context_bars=8,
                    horizon=3,
                    samples=2,
                    seed=7,
                    backend="cpu",
                ),
                np.zeros((8, 5)),
                ["close"],
            )
        )
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            if ctx.models.status(spec.id)["state"] == "running":
                break
            await asyncio.sleep(0.02)
        else:
            return {"status": "error", "reason": "forecast did not reach running"}
        await asyncio.sleep(0.3)
        slot = ctx.models._slots[spec.id]
        pid = None if slot.worker is None else slot.worker.pid
        started = time.monotonic()
        ctx.request_stop()
        await ctx.stop()
        elapsed = time.monotonic() - started
        try:
            await asyncio.wait_for(task, 2)
            task_error = None
        except Exception as exc:
            task_error = f"{type(exc).__name__}: {exc}"[:200]
        gone = None if pid is None else not _alive(pid)
        return {
            "pid": pid,
            "pid_dead": gone,
            "request_stop_to_stop_s": elapsed,
            "within_4s": elapsed < 4,
            "forecast_error": task_error,
            "model_used_mb": ctx.rm.snapshot()["model_used_mb"],
        }
    finally:
        CATALOG.pop(spec.id, None)
        ctx.close()


def main() -> int:
    if len(sys.argv) >= 3 and sys.argv[1] == "--orphan-parent":
        asyncio.run(_orphan_parent(sys.argv[2]))
        return 0
    try:
        data = refuse_real_data_dir()
    except Exception as exc:
        write_json(
            "spike4a_protocol",
            {
                "spike": "4a",
                "status": "not_run",
                "reason": str(exc),
                "owner_command": OWNER,
            },
        )
        return 0
    payload: dict[str, Any] = {
        "spike": "4a",
        "status": "running",
        "owner_command": OWNER,
        "machine": machine(),
    }
    try:
        log("round trips")
        payload["transport"] = asyncio.run(_handshake_and_trips(data))
    except Exception as exc:
        payload["transport"] = {"status": "error", "reason": f"{type(exc).__name__}: {exc}"[:500]}
    try:
        log("orphan")
        payload["orphan"] = _orphan(data)
    except Exception as exc:
        payload["orphan"] = {"status": "error", "reason": f"{type(exc).__name__}: {exc}"[:500]}
    try:
        log("stop")
        payload["stop"] = asyncio.run(_stop_mid_batch(data))
    except Exception as exc:
        payload["stop"] = {"status": "error", "reason": f"{type(exc).__name__}: {exc}"[:500]}
    payload["status"] = "ok"
    write_json("spike4a_protocol", payload)
    log("wrote spike4a_protocol")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
