"""One model, one process, one JSON report. Run with a throwaway interpreter, not the engine."""

from __future__ import annotations

import argparse
import hashlib
import importlib.metadata as metadata
import json
import os
import time
import traceback
from pathlib import Path
from typing import Any


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _excerpt(path: Path, limit: int = 500) -> str:
    text = path.read_text(encoding="utf-8", errors="replace")
    return " ".join(text.split())[:limit]


def _licence_files(dist_name: str) -> list[dict[str, str]]:
    found: list[dict[str, str]] = []
    try:
        dist = metadata.distribution(dist_name)
    except metadata.PackageNotFoundError:
        return found
    for name in (
        "LICENSE",
        "LICENSE.txt",
        "LICENSE.md",
        "COPYING",
        "licenses/LICENSE",
        "licenses/LICENSE.txt",
        "licenses/LICENSE.md",
    ):
        try:
            text = dist.read_text(name)
        except (FileNotFoundError, OSError):
            text = None
        if text:
            found.append({"path": f"{dist_name}:{name}", "excerpt": " ".join(text.split())[:500]})
    meta = dist.read_text("METADATA") or ""
    for line in meta.splitlines():
        if line.lower().startswith("license:"):
            found.append({"path": f"{dist_name}:METADATA", "excerpt": line.strip()[:500]})
            break
    return found


def _snapshot(repo_id: str) -> Path | None:
    raw = os.environ.get("HF_HUB_CACHE") or os.environ.get("HUGGINGFACE_HUB_CACHE")
    if raw:
        hub = Path(raw)
    else:
        home = os.environ.get("HF_HOME")
        hub = Path(home) / "hub" if home else Path.home() / ".cache" / "huggingface" / "hub"
    folder = "models--" + repo_id.replace("/", "--")
    snapshots = hub / folder / "snapshots"
    if not snapshots.is_dir():
        return None
    dirs = [item for item in snapshots.iterdir() if item.is_dir()]
    return dirs[0] if dirs else None


_WEIGHT_SUFFIXES = {".safetensors", ".json", ".bin", ".pth", ".pt", ".ckpt", ".onnx", ".msgpack"}


def _weight_suffixes(rows: list[dict[str, Any]]) -> list[str]:
    return sorted({row["suffix"] for row in rows if row["suffix"] in _WEIGHT_SUFFIXES})


def _files(root: Path | None) -> list[dict[str, Any]]:
    if root is None:
        return []
    rows = []
    for path in sorted(item for item in root.rglob("*") if item.is_file()):
        rows.append(
            {
                "path": str(path.relative_to(root)),
                "suffix": path.suffix.lower(),
                "bytes": path.stat().st_size,
                "sha256": _sha256(path),
            }
        )
    return rows


def _write(path: Path, body: dict[str, Any]) -> None:
    path.write_text(json.dumps(body, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def measure_chronos(device: str) -> dict[str, Any]:
    import torch
    from chronos import ChronosBoltPipeline

    repo = "amazon/chronos-bolt-small"
    started = time.perf_counter()
    pipe = ChronosBoltPipeline.from_pretrained(repo, torch_dtype=torch.float32)
    model = pipe.model
    if device == "mps" and torch.backends.mps.is_available():
        model.to("mps")
        used = "mps"
    else:
        model.to("cpu")
        used = "cpu"
    load_s = time.perf_counter() - started
    context_length = int(pipe.model_context_length)
    prediction_length = int(pipe.model_prediction_length)
    levels = [float(level) for level in pipe.quantiles]
    params = int(sum(item.numel() for item in model.parameters()))

    def predict(count: int, horizon: int) -> tuple[float, list[int]]:
        series = torch.arange(count, dtype=torch.float32).unsqueeze(0)
        if used == "mps":
            series = series.to("mps")
        tick = time.perf_counter()
        out = pipe.predict(series, prediction_length=horizon, limit_prediction_length=False)
        if used == "mps":
            torch.mps.synchronize()
        return time.perf_counter() - tick, [int(dim) for dim in out.shape]

    latencies: dict[str, float] = {}
    shape: list[int] = []
    if used == "cpu":
        for horizon in (12, 48, 120):
            predict(512, horizon)
            elapsed, shape = predict(512, horizon)
            latencies[str(horizon)] = elapsed
        long = torch.randn(1, context_length + 32)
        tail = long[:, -context_length:]
        step = min(8, prediction_length)
        long_out = pipe.predict(long, prediction_length=step, limit_prediction_length=True)
        tail_out = pipe.predict(tail, prediction_length=step, limit_prediction_length=True)
        truncates = bool(torch.allclose(long_out.cpu(), tail_out.cpu(), rtol=1e-4, atol=1e-4))
        try:
            pipe.predict(
                torch.randn(1, 64),
                prediction_length=prediction_length + 1,
                limit_prediction_length=False,
            )
            recurses = True
        except Exception:
            recurses = False
    else:
        elapsed, shape = predict(512, 12)
        latencies["12"] = elapsed
        truncates = None
        recurses = None
    snap = _snapshot(repo)
    weight_rows = _files(snap)
    readme = ""
    if snap is not None and (snap / "README.md").is_file():
        readme = _excerpt(snap / "README.md")
    return {
        "family": "chronos-bolt-small",
        "repo_id": repo,
        "device": used,
        "cpu_ok": used == "cpu" and "48" in latencies,
        "works": True,
        "load_s": load_s,
        "latency_s": latencies,
        "latency_h48_s": latencies.get("48"),
        "output_shape": shape,
        "context_length": context_length,
        "prediction_length": prediction_length,
        "quantiles": levels,
        "parameter_count": params,
        "truncates_context": truncates,
        "longer_horizon_runs": recurses,
        "volume_support": "none",
        "revision": None if snap is None else snap.name,
        "files": weight_rows,
        "suffixes": _weight_suffixes(weight_rows),
        "licence_files": _licence_files("chronos-forecasting"),
        "weights_readme_excerpt": readme,
        "package": metadata.version("chronos-forecasting"),
        "torch": metadata.version("torch"),
    }


def measure_timesfm(device: str) -> dict[str, Any]:
    import numpy as np
    import torch
    from timesfm3 import TimesFM3Forecaster

    repo = "google/timesfm-3.0-pytorch"
    used = "mps" if device == "mps" and torch.backends.mps.is_available() else "cpu"
    started = time.perf_counter()
    forecaster = TimesFM3Forecaster.from_pretrained(repo, device=used)
    load_s = time.perf_counter() - started
    series = np.arange(512, dtype=np.float32)
    context_length = int(getattr(forecaster, "global_context", 512))
    levels = [float(level) for level in getattr(forecaster.model, "quantiles", [])]

    def once(horizon: int) -> float:
        tick = time.perf_counter()
        forecaster.predict(series, horizon=horizon, return_quantiles=True)
        if used == "mps":
            torch.mps.synchronize()
        return time.perf_counter() - tick

    latencies: dict[str, float] = {}
    if used == "cpu":
        for horizon in (12, 48, 120):
            once(horizon)
            latencies[str(horizon)] = once(horizon)
        long = np.random.default_rng(5).normal(size=context_length + 32).astype(np.float32)
        step = 8
        long_out = forecaster.predict(long, horizon=step)
        tail_out = forecaster.predict(long[-context_length:], horizon=step)
        truncates = bool(np.allclose(_point(long_out), _point(tail_out), rtol=1e-4, atol=1e-4))
    else:
        latencies["12"] = once(12)
        truncates = None
    snap = _snapshot(repo)
    weight_rows = _files(snap)
    readme = ""
    if snap is not None and (snap / "README.md").is_file():
        readme = _excerpt(snap / "README.md")
    return {
        "family": "timesfm",
        "repo_id": repo,
        "device": used,
        "cpu_ok": used == "cpu" and "48" in latencies,
        "works": True,
        "load_s": load_s,
        "latency_s": latencies,
        "latency_h48_s": latencies.get("48"),
        "context_length": context_length,
        "quantiles": levels,
        "truncates_context": truncates,
        "volume_support": "none",
        "revision": None if snap is None else snap.name,
        "files": weight_rows,
        "suffixes": _weight_suffixes(weight_rows),
        "licence_files": _licence_files("timesfm"),
        "weights_readme_excerpt": readme,
        "package": metadata.version("timesfm"),
        "torch": metadata.version("torch"),
        "parameter_count": int(sum(item.numel() for item in forecaster.model.parameters())),
    }


def _point(result: Any) -> Any:
    import numpy as np

    for name in ("forecast", "point_forecast", "mean"):
        value = getattr(result, name, None)
        if value is not None:
            return np.asarray(value)
    return np.asarray(result)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--family", choices=("chronos", "timesfm"), required=True)
    parser.add_argument("--device", choices=("cpu", "mps"), required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    try:
        if args.family == "chronos":
            body = measure_chronos(args.device)
        else:
            body = measure_timesfm(args.device)
    except Exception as exc:
        body = {
            "family": args.family,
            "device": args.device,
            "cpu_ok": False,
            "works": False,
            "error": f"{type(exc).__name__}: {exc}",
            "trace": traceback.format_exc()[-2000:],
        }
    _write(args.out, body)


if __name__ == "__main__":
    main()
