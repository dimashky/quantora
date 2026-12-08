"""Spike 2: fresh-process memory and timing grid. Runs in the engine venv.

Polls ``phys_footprint`` every 50 ms. A cell still running after 900 s is killed and
recorded as ``timeout``. ``QUANTORA_SPIKE_QUICK=1`` runs one tiny cell into a side file.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any

from common import (
    clean_env,
    machine,
    missing_reason,
    repo_root,
    snapshot_dirs,
    worker_python,
    write_json,
)

from quantora_engine.hardware.footprint import phys_footprint

OWNER = (
    "QUANTORA_DATA_DIR=$(mktemp -d) "
    "QUANTORA_HF_CACHE=/tmp/quantora-phase3a-kronos-R7t7/hf/hub "
    "HF_HUB_OFFLINE=1 "
    "cd engine && uv run --frozen python bench/phase3b/spike2_memory.py"
)
CELL_TIMEOUT_S = 900
POLL_S = 0.05
LIMIT_BYTES = 3072 * 1024 * 1024
SCRIPT = repo_root() / "engine" / "bench" / "phase3b" / "kronos_cell.py"


def quick() -> bool:
    return os.environ.get("QUANTORA_SPIKE_QUICK") == "1"


def result_name() -> str:
    return "spike2_memory_quick" if quick() else "spike2_memory"


def log(message: str) -> None:
    print(f"{time.strftime('%H:%M:%S')} {message}", file=sys.stderr, flush=True)


def grid() -> list[tuple[str, int, int, int]]:
    if quick():
        return [("cpu", 32, 1, 1)]
    cells: list[tuple[str, int, int, int]] = []
    for backend in ("cpu", "mps"):
        for context in (128, 512):
            for horizon in (1, 48, 120):
                for batch in (1, 5, 10):
                    cells.append((backend, context, horizon, batch))
        cells.append((backend, 512, 120, 25))
    return cells


def cell_key(backend: str, context: int, horizon: int, batch: int) -> str:
    return f"{backend}-c{context}-h{horizon}-b{batch}"


def mps_available() -> tuple[bool, str]:
    probe = subprocess.run(
        [str(worker_python()), "-c", "import torch; print(int(torch.backends.mps.is_available()))"],
        env=clean_env(),
        capture_output=True,
        text=True,
        timeout=180,
        check=False,
    )
    text = (probe.stdout or "") + (probe.stderr or "")
    return probe.stdout.strip() == "1", text[-400:]


def sha256_file(path: Path) -> dict[str, Any]:
    digest = hashlib.sha256()
    started = time.perf_counter()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(8 * 1024 * 1024), b""):
            digest.update(chunk)
    return {
        "path": str(path),
        "bytes": path.stat().st_size,
        "sha256": digest.hexdigest(),
        "seconds": time.perf_counter() - started,
    }


def host_reclaimable() -> dict[str, int]:
    text = subprocess.check_output(["vm_stat"], text=True)
    match = re.search(r"page size of (\d+) bytes", text)
    page = int(match.group(1)) if match else 4096
    pages: dict[str, int] = {}
    for line in text.splitlines():
        if ":" not in line:
            continue
        key, raw = line.split(":", 1)
        number = raw.strip().rstrip(".")
        if number.isdigit():
            pages[key.strip()] = int(number)
    free = pages.get("Pages free", 0)
    inactive = pages.get("Pages inactive", 0)
    return {
        "page_size": page,
        "pages_free": free,
        "pages_inactive": inactive,
        "reclaimable_bytes": (free + inactive) * page,
    }


def alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def run_cell(
    backend: str,
    context: int,
    horizon: int,
    batch: int,
    *,
    mode: str = "batch",
    timeout: float = CELL_TIMEOUT_S,
) -> dict[str, Any]:
    cmd = [
        str(worker_python()),
        str(SCRIPT),
        "--backend",
        backend,
        "--context",
        str(context),
        "--horizon",
        str(horizon),
        "--batch",
        str(batch),
        "--seed",
        "7",
        "--mode",
        mode,
        "--seed-how",
        "manual",
    ]
    proc = subprocess.Popen(
        cmd,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        env=clean_env(),
        text=True,
        bufsize=1,
    )
    state: dict[str, Any] = {
        "baseline": None,
        "peak": None,
        "loaded": None,
        "end": None,
        "cell": None,
        "stderr": "",
    }
    lock = threading.Lock()

    def note(fp: int | None) -> None:
        if fp is None:
            return
        with lock:
            if state["baseline"] is None:
                state["baseline"] = fp
            state["peak"] = fp if state["peak"] is None else max(state["peak"], fp)
            state["end"] = fp

    def read_stdout() -> None:
        assert proc.stdout is not None
        for line in proc.stdout:
            text = line.strip()
            if text == "LOADED":
                note(phys_footprint(proc.pid) if proc.pid else None)
                with lock:
                    state["loaded"] = state["end"]
            elif text.startswith("CELL "):
                with lock:
                    state["cell"] = json.loads(text[5:])

    def read_stderr() -> None:
        assert proc.stderr is not None
        chunks: list[str] = []
        for line in proc.stderr:
            chunks.append(line)
            if sum(len(item) for item in chunks) > 16000:
                chunks = chunks[-40:]
        with lock:
            state["stderr"] = "".join(chunks)[-2000:]

    out = threading.Thread(target=read_stdout, daemon=True)
    err = threading.Thread(target=read_stderr, daemon=True)
    out.start()
    err.start()
    started = time.monotonic()
    status = "ok"
    while proc.poll() is None:
        if time.monotonic() - started > timeout:
            status = "timeout"
            proc.kill()
            break
        note(phys_footprint(proc.pid) if proc.pid else None)
        time.sleep(POLL_S)
    try:
        proc.wait(timeout=20)
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.wait(timeout=20)
    out.join(timeout=5)
    err.join(timeout=5)
    elapsed = time.monotonic() - started
    cell = state["cell"] if isinstance(state["cell"], dict) else {}
    if status != "timeout" and proc.returncode not in (0, None):
        status = "error"
    if status != "timeout" and cell.get("error"):
        status = "error"
    pid = proc.pid
    return {
        "status": status,
        "backend": backend,
        "context": context,
        "horizon": horizon,
        "batch": batch,
        "mode": mode,
        "pid": pid,
        "pid_gone": None if pid is None else not alive(pid),
        "returncode": proc.returncode,
        "elapsed_s": elapsed,
        "import_s": cell.get("import_s"),
        "load_s": cell.get("load_s"),
        "first_run_s": cell.get("first_run_s"),
        "steady_run_s": cell.get("steady_run_s"),
        "shape": cell.get("shape"),
        "finite": cell.get("finite"),
        "torch_mps_allocated": cell.get("torch_mps_allocated"),
        "torch_mps_driver": cell.get("torch_mps_driver"),
        "sha256": cell.get("sha256"),
        "peak_footprint_bytes": state["peak"],
        "footprint_after_load_bytes": state["loaded"],
        "baseline_footprint_bytes": state["baseline"],
        "footprint_end_bytes": state["end"],
        "error": cell.get("error"),
        "stderr_tail": state["stderr"] if status != "ok" else "",
    }


def economy(cell: dict[str, Any] | None) -> Any:
    if cell is None or cell.get("status") != "ok":
        return "not_run"
    peak = cell.get("peak_footprint_bytes")
    if not isinstance(peak, int):
        return "not_run"
    scaled = peak * 1.25
    return {
        "pass": bool(scaled <= LIMIT_BYTES),
        "peak_footprint_bytes": peak,
        "scaled_bytes": scaled,
        "limit_bytes": LIMIT_BYTES,
        "limit_mb": 3072,
        "byte_unit": "3072 * 1024 * 1024",
    }


def sigkill_after_load() -> dict[str, Any]:
    cmd = [
        str(worker_python()),
        str(SCRIPT),
        "--backend",
        "cpu",
        "--context",
        "128",
        "--horizon",
        "1",
        "--batch",
        "1",
        "--mode",
        "batch",
        "--seed",
        "7",
    ]
    before = host_reclaimable()
    proc = subprocess.Popen(
        cmd,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        env=clean_env(),
        text=True,
        bufsize=1,
    )
    assert proc.stdout is not None
    loaded = False
    deadline = time.monotonic() + 180
    while time.monotonic() < deadline:
        line = proc.stdout.readline()
        if line == "":
            break
        if line.strip() == "LOADED":
            loaded = True
            break
    pid = proc.pid
    if pid is None:
        return {"status": "error", "reason": "no pid", "before": before}
    os.kill(pid, signal.SIGKILL)
    started = time.monotonic()
    gone = False
    while time.monotonic() - started < 5:
        if not alive(pid):
            gone = True
            break
        time.sleep(0.02)
    gone_s = time.monotonic() - started
    remaining = 5.0 - (time.monotonic() - started)
    if remaining > 0:
        time.sleep(remaining)
    after = host_reclaimable()
    proc.wait(timeout=10)
    return {
        "loaded_before_kill": loaded,
        "pid": pid,
        "pid_gone": gone,
        "pid_gone_s": gone_s,
        "before": before,
        "after_5s": after,
        "reclaimable_delta_bytes": after["reclaimable_bytes"] - before["reclaimable_bytes"],
    }


def mps_ratio(cells: dict[str, dict[str, Any]]) -> dict[str, Any]:
    order = ["mps-c512-h120-b25", "mps-c512-h120-b10", "mps-c512-h120-b5", "mps-c512-h48-b10"]
    chosen = None
    for key in order:
        cell = cells.get(key)
        if cell and cell.get("status") == "ok" and cell.get("torch_mps_driver"):
            chosen = key
            break
    if chosen is None:
        for key, cell in cells.items():
            driver = cell.get("torch_mps_driver")
            if key.startswith("mps-") and cell.get("status") == "ok" and driver:
                chosen = key
                break
    if chosen is None:
        return {"status": "not_run"}
    cell = cells[chosen]
    end = cell.get("footprint_end_bytes")
    driver = cell.get("torch_mps_driver")
    allocated = cell.get("torch_mps_allocated")
    return {
        "cell": chosen,
        "torch_mps_allocated": allocated,
        "torch_mps_driver": driver,
        "footprint_end_bytes": end,
        "peak_footprint_bytes": cell.get("peak_footprint_bytes"),
        "driver_over_footprint_end": None if not end else driver / end,
        "allocated_over_footprint_end": None if not end else allocated / end,
        "driver_over_peak": None
        if not cell.get("peak_footprint_bytes")
        else driver / cell["peak_footprint_bytes"],
    }


def not_run(reason: str) -> int:
    write_json(
        result_name(),
        {"spike": "2", "status": "not_run", "reason": reason, "owner_command": OWNER},
    )
    log(f"not_run: {reason}")
    return 0


def main() -> int:
    from common import refuse_real_data_dir

    try:
        refuse_real_data_dir()
    except Exception as exc:
        return not_run(str(exc))
    reason = missing_reason()
    if reason:
        return not_run(reason)
    name = result_name()
    mps, mps_text = mps_available()
    payload: dict[str, Any] = {
        "spike": "2",
        "status": "running",
        "quick": quick(),
        "owner_command": OWNER,
        "machine": machine(),
        "mps_available": mps,
        "mps_probe_tail": mps_text if not mps else "",
        "cell_timeout_s": CELL_TIMEOUT_S,
        "poll_s": POLL_S,
        "cells": {},
    }
    resume = os.environ.get("QUANTORA_SPIKE_RESUME") == "1" and not quick()
    path = repo_root() / "engine" / "bench" / "results" / "phase3b" / f"{name}.json"
    if resume and path.is_file():
        previous = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(previous.get("cells"), dict):
            payload["cells"] = previous["cells"]
            for field in ("weights_sha256", "memory_returned", "mps_footprint_ratio"):
                if field in previous:
                    payload[field] = previous[field]
            log(f"resuming with {len(payload['cells'])} cells")
    if "weights_sha256" not in payload and not quick():
        log("hashing safetensors")
        model, tokenizer = snapshot_dirs()
        payload["weights_sha256"] = [
            sha256_file(model / "model.safetensors"),
            sha256_file(tokenizer / "model.safetensors"),
        ]
        write_json(name, payload)
    clean_key = "cpu-c128-h1-b1"
    for backend, context, horizon, batch in grid():
        key = cell_key(backend, context, horizon, batch)
        existing = payload["cells"].get(key)
        if isinstance(existing, dict) and existing.get("status") in {"ok", "timeout", "not_run"}:
            log(f"skip {key}")
            continue
        if backend == "mps" and not mps:
            payload["cells"][key] = {
                "status": "not_run",
                "backend": backend,
                "context": context,
                "horizon": horizon,
                "batch": batch,
                "mode": "batch",
                "reason": "MPS is not available",
            }
            write_json(name, payload)
            continue
        before = None
        if key == clean_key and "memory_returned" not in payload:
            before = host_reclaimable()
        log(f"cell {key}")
        record = run_cell(backend, context, horizon, batch, mode="batch")
        payload["cells"][key] = record
        if before is not None and record.get("status") == "ok":
            time.sleep(5)
            after = host_reclaimable()
            payload["memory_returned"] = {
                "clean_exit": {
                    "cell": key,
                    "before": before,
                    "after_5s": after,
                    "reclaimable_delta_bytes": after["reclaimable_bytes"]
                    - before["reclaimable_bytes"],
                    "pid": record.get("pid"),
                    "pid_gone": record.get("pid_gone"),
                }
            }
        log(
            f"done {key} status={record['status']} peak={record.get('peak_footprint_bytes')} "
            f"steady={record.get('steady_run_s')}"
        )
        write_json(name, payload)
    if not quick() and "sigkill" not in payload.get("memory_returned", {}):
        log("sigkill after load")
        try:
            killed = sigkill_after_load()
        except Exception as exc:
            killed = {"status": "error", "reason": f"{type(exc).__name__}: {exc}"[:500]}
        payload.setdefault("memory_returned", {})["sigkill"] = killed
        write_json(name, payload)
    cells = payload["cells"]
    if quick():
        payload["economy_gate"] = {"cpu": "not_run", "mps": "not_run"}
        payload["mps_footprint_ratio"] = {"status": "not_run"}
    else:
        payload["economy_gate"] = {
            "cpu": economy(cells.get("cpu-c512-h120-b5")),
            "mps": economy(cells.get("mps-c512-h120-b5")),
            "cell": "context 512, horizon 120, batch 5",
            "rule": "peak_footprint_bytes * 1.25 <= 3072 * 1024 * 1024",
        }
        payload["mps_footprint_ratio"] = mps_ratio(cells)
    payload["status"] = "ok"
    write_json(name, payload)
    log("wrote " + name)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
