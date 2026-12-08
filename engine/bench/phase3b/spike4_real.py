"""Spike 4b: real-worker cancel latency, orphan cleanup, and footprint after load.

Runs in the engine venv. Weights come from QUANTORA_HF_CACHE. The worker venv
does the inference. A missing cache, venv, or MPS device writes status not_run.
"""

from __future__ import annotations

import asyncio
import contextlib
import os
import signal
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

import numpy as np
from common import (
    blocked_reason,
    machine,
    refuse_real_data_dir,
    snapshot_dirs,
    worker_python,
    write_json,
)
from quantora_protocol.arrays import write_array
from quantora_protocol.messages import (
    Cancel,
    Cancelled,
    Done,
    ErrorMsg,
    ForecastCmd,
    ForecastParams,
    Init,
)

OWNER = (
    "QUANTORA_DATA_DIR=$(mktemp -d) "
    "QUANTORA_HF_CACHE=/tmp/quantora-phase3a-kronos-R7t7/hf/hub HF_HUB_OFFLINE=1 "
    "cd engine && uv run --frozen python bench/phase3b/spike4_real.py"
)
_LARGER_BATCH = {
    "status": "not_run",
    "reason": (
        "SAMPLE_BATCH is 1 on economy, balanced and performance. "
        "The larger-batch series was not run because the ruled batch is 1."
    ),
}
_CHANNELS = ["open", "high", "low", "close", "volume", "amount"]
_SEED = 7
_TRIALS = 10
_HOUR_MS = 3_600_000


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


def _offline() -> None:
    os.environ["HF_HUB_OFFLINE"] = "1"
    os.environ["TRANSFORMERS_OFFLINE"] = "1"
    os.environ["HF_HUB_DISABLE_TELEMETRY"] = "1"


def link_weights(data: Path) -> Path:
    """Symlink the four pinned files under `<data>/models/kronos-base/<revision>/`."""
    from quantora_engine.core.paths import DataPaths
    from quantora_engine.models.catalog import CATALOG
    from quantora_engine.models.install import weight_path

    model_dir, tokenizer_dir = snapshot_dirs()
    paths = DataPaths.from_root(data)
    paths.ensure()
    spec = CATALOG["kronos-base"]
    roots = {
        "NeoQuasar/Kronos-base": model_dir,
        "NeoQuasar/Kronos-Tokenizer-base": tokenizer_dir,
    }
    for weight in spec.weights:
        dest = weight_path(paths.models, spec, weight)
        dest.parent.mkdir(parents=True, exist_ok=True)
        if dest.is_symlink() or dest.exists():
            dest.unlink()
        dest.symlink_to(roots[weight.repo_id].joinpath(weight.path).resolve())
    return paths.models / spec.id


def _context(rows: int = 128) -> tuple[np.ndarray, np.ndarray]:
    rng = np.random.default_rng(_SEED)
    steps = rng.normal(0.0, 0.01, size=rows)
    close = 100.0 * np.exp(np.cumsum(steps))
    open_ = np.empty(rows, dtype=np.float64)
    open_[0] = 100.0
    if rows > 1:
        open_[1:] = close[:-1]
    wick = np.abs(rng.normal(0.0, 0.002, size=rows))
    high = np.maximum(open_, close) * (1.0 + wick)
    low = np.minimum(open_, close) * (1.0 - wick)
    volume = rng.uniform(100.0, 1000.0, size=rows)
    values = np.column_stack([open_, high, low, close, volume])
    t0 = (1_700_000_000_000 // _HOUR_MS) * _HOUR_MS
    timestamps = t0 + np.arange(rows, dtype=np.int64) * _HOUR_MS
    return np.ascontiguousarray(values, dtype=np.float64), timestamps


def _write_run(run_dir: Path, timestamps: np.ndarray, values: np.ndarray, horizon: int) -> None:
    run_dir.mkdir(parents=True, mode=0o700, exist_ok=True)
    future = timestamps[-1] + np.arange(1, horizon + 1, dtype=np.int64) * _HOUR_MS
    write_array(run_dir / "context.arrow", values)
    write_array(run_dir / "timestamps.arrow", timestamps)
    write_array(run_dir / "future.arrow", future)


def _cmd(run_dir: Path, *, horizon: int, samples: int) -> ForecastCmd:
    return ForecastCmd(
        run_id=run_dir.name,
        out_dir=str(run_dir),
        files={
            "context": "context.arrow",
            "timestamps": "timestamps.arrow",
            "future": "future.arrow",
        },
        params=ForecastParams(
            horizon=horizon,
            samples=samples,
            sample_batch=1,
            seed=_SEED,
            sampling={"temperature": 1.0, "top_k": 0, "top_p": 0.9},
            channels=list(_CHANNELS),
            tz="UTC",
        ),
    )


async def _read_until_terminal(worker: Any) -> list[object]:
    found: list[object] = []
    while True:
        item = await worker.read_message()
        found.append(item)
        if isinstance(item, (Done, Cancelled, ErrorMsg)):
            return found


async def _cancel_once(worker: Any, cmd: ForecastCmd, delay_s: float) -> dict[str, object]:
    await worker.send(cmd)
    read_task = asyncio.create_task(_read_until_terminal(worker))
    try:
        await asyncio.wait({read_task}, timeout=delay_s)
        if read_task.done():
            messages = read_task.result()
            last = messages[-1]
            return {
                "delay_s": delay_s,
                "latency_ms": None,
                "outcome": str(getattr(last, "type", type(last).__name__)),
                "completed_samples": getattr(last, "completed_samples", None),
            }
        started = time.perf_counter()
        await worker.send(Cancel(run_id=cmd.run_id))
        messages = await asyncio.wait_for(read_task, 120)
        last = messages[-1]
        outcome = str(getattr(last, "type", type(last).__name__))
        latency = (time.perf_counter() - started) * 1000
        return {
            "delay_s": delay_s,
            "latency_ms": latency if outcome == "cancelled" else None,
            "outcome": outcome,
            "completed_samples": getattr(last, "completed_samples", None),
        }
    finally:
        if not read_task.done():
            read_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await read_task


def _summary(trials: list[dict[str, object]]) -> dict[str, object]:
    latencies = [
        float(item["latency_ms"]) for item in trials if isinstance(item.get("latency_ms"), float)
    ]
    if not latencies:
        return {"n": 0, "min_ms": None, "median_ms": None, "max_ms": None, "trials": trials}
    values = np.asarray(latencies, dtype=np.float64)
    return {
        "n": int(values.size),
        "min_ms": float(np.min(values)),
        "median_ms": float(np.median(values)),
        "max_ms": float(np.max(values)),
        "trials": trials,
    }


async def _open_worker(data: Path, weights: Path) -> Any:
    from quantora_engine.models.worker import WorkerProcess

    worker = WorkerProcess(worker_python(), "kronos-base", data, 2, args=["-m", "quantora_kronos"])
    ready = await worker.handshake(
        Init(
            protocol=1,
            model_id="kronos-base",
            backend="mps",
            weights_dir=str(weights),
            run_root=str(data / "tmp" / "models"),
            threads=2,
            log_level="info",
        )
    )
    return worker, ready


async def _measure(data: Path) -> dict[str, object]:
    from quantora_engine.hardware.footprint import phys_footprint

    weights = link_weights(data)
    values, timestamps = _context()
    worker, ready = await _open_worker(data, weights)
    try:
        fallback = None
        if ready.fallback is not None:
            fallback = {
                "from": ready.fallback.origin,
                "to": ready.fallback.to,
                "reason_code": ready.fallback.reason_code,
            }
        pid = worker.pid
        footprint = None if pid is None else phys_footprint(pid)
        probed = {
            "backend": ready.backend,
            "device": ready.device,
            "fallback": fallback,
            "ready_footprint_bytes": ready.footprint_bytes,
            "worker_phys_footprint_after_load_bytes": footprint,
            "worker_pid": pid,
        }
        if ready.backend != "mps" or ready.device != "mps":
            return {
                "status": "not_run",
                "reason": "MPS was not available to the worker.",
                "probe": probed,
                "sample_batch": 1,
                "larger_batch_series": _LARGER_BATCH,
            }
        series: list[dict[str, object]] = []
        rng = np.random.default_rng(_SEED)
        for horizon in (1, 48, 120):
            log(f"horizon {horizon}: one sample")
            warm = data / "runs" / f"h{horizon}-warm"
            _write_run(warm, timestamps, values, horizon)
            started = time.perf_counter()
            messages = await worker.exchange(_cmd(warm, horizon=horizon, samples=1))
            batch_s = time.perf_counter() - started
            if not isinstance(messages[-1], Done):
                ended = getattr(messages[-1], "type", type(messages[-1]).__name__)
                series.append(
                    {
                        "horizon": horizon,
                        "sample_batch": 1,
                        "status": "error",
                        "reason": f"warm-up ended with {ended}",
                        "batch_s": batch_s,
                    }
                )
                continue
            low = max(0.01, 0.05 * batch_s)
            high = max(low * 2, 2.0 * batch_s)
            # A later sample can be quicker than the warm one. The run has to
            # still be drawing at `high`, or the cancel lands after Done.
            samples = max(16, int(high / 0.015) + 6)
            delays = [float(item) for item in rng.uniform(low, high, size=_TRIALS)]
            trials: list[dict[str, object]] = []
            for index, delay_s in enumerate(delays):
                log(f"horizon {horizon}: cancel {index + 1}/{_TRIALS} after {delay_s:.3f}s")
                run_dir = data / "runs" / f"h{horizon}-{index}"
                _write_run(run_dir, timestamps, values, horizon)
                try:
                    trials.append(
                        await _cancel_once(
                            worker,
                            _cmd(run_dir, horizon=horizon, samples=samples),
                            delay_s,
                        )
                    )
                except Exception as exc:
                    trials.append(
                        {
                            "delay_s": delay_s,
                            "latency_ms": None,
                            "outcome": "error",
                            "reason": f"{type(exc).__name__}: {exc}"[:300],
                        }
                    )
                    worker.kill()
                    await worker.reap()
                    worker, ready = await _open_worker(data, weights)
            summary = _summary(trials)
            summary.update(
                {
                    "horizon": horizon,
                    "sample_batch": 1,
                    "samples": samples,
                    "batch_s": batch_s,
                    "status": "ok" if summary["n"] == _TRIALS else "partial",
                }
            )
            series.append(summary)
        failed = [item for item in series if item.get("status") != "ok"]
        return {
            "status": "partial" if failed else "ok",
            "probe": probed,
            "worker_phys_footprint_after_load_bytes": footprint,
            "sample_batch": 1,
            "delay_seed": _SEED,
            "cancel_latency": series,
            "larger_batch_series": _LARGER_BATCH,
        }
    finally:
        worker.kill()
        await worker.reap()


def _child_env(data: Path) -> dict[str, str]:
    env = {
        "PATH": os.environ.get("PATH", "/usr/bin:/bin:/usr/sbin:/sbin"),
        "HOME": os.environ.get("HOME", "/tmp"),
        "TMPDIR": os.environ.get("TMPDIR", "/tmp"),
        "LANG": os.environ.get("LANG", "C.UTF-8"),
        "QUANTORA_DATA_DIR": str(data),
        "HF_HUB_OFFLINE": "1",
        "TRANSFORMERS_OFFLINE": "1",
        "HF_HUB_DISABLE_TELEMETRY": "1",
        "PYTHONUNBUFFERED": "1",
        "PYTHONDONTWRITEBYTECODE": "1",
    }
    cache = os.environ.get("QUANTORA_HF_CACHE")
    if cache:
        env["QUANTORA_HF_CACHE"] = cache
    return env


def _orphan(data: Path) -> dict[str, Any]:
    pid_file = data / "orphan-pids.txt"
    proc = subprocess.Popen(
        [sys.executable, str(Path(__file__).resolve()), "--orphan-parent", str(pid_file)],
        env=_child_env(data),
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
        text=True,
    )
    deadline = time.monotonic() + 180
    text = ""
    while time.monotonic() < deadline:
        if pid_file.is_file():
            text = pid_file.read_text(encoding="utf-8").strip()
            if len(text.split()) >= 2:
                break
        if proc.poll() is not None:
            err = proc.stderr.read() if proc.stderr else ""
            return {
                "status": "error",
                "reason": "parent exited before reporting pids",
                "returncode": proc.returncode,
                "stderr_tail": err[-400:],
            }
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
    _offline()
    from quantora_engine.context import EngineContext
    from quantora_engine.core.paths import DataPaths
    from quantora_engine.core.secrets import SecretStore

    data = refuse_real_data_dir()
    link_weights(data)
    paths = DataPaths.from_env()
    paths.ensure()
    ctx = EngineContext.create(paths, SecretStore())
    try:
        await ctx.models.load("kronos-base", "auto")
        pid = ctx.models.worker_pid("kronos-base")
        path = Path(pid_file)
        with path.open("w", encoding="utf-8") as handle:
            handle.write(f"{os.getpid()} {pid}\n")
            handle.flush()
            os.fsync(handle.fileno())
        await asyncio.Event().wait()
    finally:
        ctx.close()


def _base_payload() -> dict[str, object]:
    return {
        "spike": "4b",
        "owner_command": OWNER,
        "machine": machine(),
        "sample_batch": 1,
        "larger_batch_series": _LARGER_BATCH,
    }


def main() -> int:
    if len(sys.argv) >= 3 and sys.argv[1] == "--orphan-parent":
        _offline()
        asyncio.run(_orphan_parent(sys.argv[2]))
        return 0
    _offline()
    try:
        data = refuse_real_data_dir()
    except Exception as exc:
        write_json(
            "spike4b_cancel",
            {
                "spike": "4b",
                "status": "not_run",
                "reason": str(exc),
                "owner_command": OWNER,
                "sample_batch": 1,
                "larger_batch_series": _LARGER_BATCH,
            },
        )
        return 0
    blocked = blocked_reason()
    if blocked is not None:
        payload = _base_payload()
        payload["status"] = "not_run"
        payload["reason"] = blocked["reason"]
        payload["owner_command"] = blocked["owner_command"]
        write_json("spike4b_cancel", payload)
        return 0
    payload = _base_payload()
    try:
        log("cancel latency")
        measured = asyncio.run(_measure(data))
    except Exception as exc:
        payload["status"] = "partial"
        payload["error"] = f"{type(exc).__name__}: {exc}"[:500]
        write_json("spike4b_cancel", payload)
        log(f"partial: {payload['error']}")
        return 0
    payload.update(measured)
    if payload.get("status") == "not_run":
        write_json("spike4b_cancel", payload)
        log("not_run")
        return 0
    try:
        log("orphan")
        payload["orphan"] = _orphan(data)
    except Exception as exc:
        payload["orphan"] = {"status": "error", "reason": f"{type(exc).__name__}: {exc}"[:500]}
        payload["status"] = "partial"
    if isinstance(payload.get("orphan"), dict) and payload["orphan"].get("status") == "error":
        payload["status"] = "partial"
    write_json("spike4b_cancel", payload)
    log(f"wrote spike4b_cancel status={payload['status']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
