"""Real Chronos-Bolt worker. Marked `model`. A missing cache or environment skips."""

from __future__ import annotations

import os
from pathlib import Path

import numpy as np
import pytest
from quantora_chronos.pins import MODEL_REVISION, QUANTILES
from quantora_protocol.arrays import read_array, write_array
from quantora_protocol.messages import (
    Batch,
    Done,
    ErrorMsg,
    ForecastCmd,
    ForecastParams,
    Init,
    Ready,
)

from quantora_engine.models.registry import environment_ready, worker_command
from quantora_engine.models.worker import WorkerProcess

pytestmark = pytest.mark.model

_OWNER = (
    "Place amazon/chronos-bolt-small revision "
    f"{MODEL_REVISION} in a hub cache, then run "
    "QUANTORA_HF_CACHE=<hub> HF_HUB_OFFLINE=1 cd engine && "
    "uv run pytest tests/models/real/test_chronos_worker.py -m model -q. "
    "Run `make setup-models` first when the worker environment is missing."
)


def _hubs() -> list[Path]:
    found: list[Path] = []
    for key in ("QUANTORA_HF_CACHE", "HF_HUB_CACHE", "HUGGINGFACE_HUB_CACHE"):
        raw = os.environ.get(key)
        if raw:
            found.append(Path(raw).expanduser())
    found.append(Path.home() / ".cache" / "huggingface" / "hub")
    return found


def _snapshot() -> Path:
    folder = Path("models--amazon--chronos-bolt-small") / "snapshots" / MODEL_REVISION
    for hub in _hubs():
        candidate = hub / folder
        if (candidate / "model.safetensors").is_file() and (candidate / "config.json").is_file():
            return candidate
    pytest.skip(_OWNER)


def _link(root: Path, snapshot: Path) -> None:
    dest = root / MODEL_REVISION
    dest.mkdir(parents=True)
    for name in ("config.json", "model.safetensors"):
        (dest / name).symlink_to(snapshot / name)


async def _forecast(worker: WorkerProcess, out: Path, series: np.ndarray) -> np.ndarray:
    out.mkdir()
    write_array(out / "context.arrow", series.reshape(-1, 1))
    messages = await worker.exchange(
        ForecastCmd(
            run_id=out.name,
            out_dir=str(out),
            files={"context": "context.arrow"},
            params=ForecastParams(
                horizon=4,
                samples=20,
                sample_batch=1,
                seed=7,
                sampling={"temperature": 1.0, "top_p": 0.9, "top_k": 0},
                channels=["close"],
                quantiles=None,
            ),
        )
    )
    assert not any(isinstance(item, ErrorMsg) for item in messages)
    assert isinstance(messages[-1], Done)
    batches = [item for item in messages if isinstance(item, Batch)]
    assert len(batches) == 1
    return read_array(out / batches[0].file, out)


async def test_cpu_forecast_is_finite_and_repeatable(tmp_path: Path) -> None:
    snapshot = _snapshot()
    if not environment_ready("chronos"):
        pytest.skip(_OWNER)
    weights = tmp_path / "weights"
    _link(weights, snapshot)
    data = tmp_path / "data"
    python, args = worker_command(
        __import__("quantora_engine.models.catalog", fromlist=["CATALOG"]).CATALOG[
            "chronos-bolt-small"
        ]
    )
    worker = WorkerProcess(python, "chronos-bolt-small", data, 2, args=args)
    series = np.linspace(10.0, 12.0, 32, dtype=np.float64)
    try:
        ready = await worker.handshake(
            Init(
                protocol=1,
                model_id="chronos-bolt-small",
                backend="cpu",
                weights_dir=str(weights),
                run_root=str(tmp_path / "runs"),
                threads=2,
                log_level="warning",
            )
        )
        assert isinstance(ready, Ready)
        assert ready.outputs == "quantiles"
        assert ready.backend == "cpu"
        first = await _forecast(worker, tmp_path / "run-a", series)
        second = await _forecast(worker, tmp_path / "run-b", series)
    finally:
        worker.kill()
        await worker.reap()
    assert first.shape == (len(QUANTILES), 4, 1)
    assert bool(np.isfinite(first).all())
    assert np.array_equal(first, second)
