"""Worker process: handshake, environment, kill, and the fake model's knobs."""

import asyncio
import json
import logging
import subprocess
import sys
from pathlib import Path

import numpy as np
import pytest
from quantora_protocol.messages import Done, ErrorMsg, ForecastCmd, ForecastParams, Init, Unload

from quantora_engine.core.secrets import SecretStore
from quantora_engine.models.worker import (
    WorkerFailure,
    WorkerProcess,
    build_worker_env,
    load_worker_array,
)


def _init(weights: Path, *, backend: str = "cpu") -> Init:
    return Init(
        protocol=1,
        model_id="fake",
        backend=backend,  # type: ignore[arg-type]
        weights_dir=str(weights),
        run_root=str(weights.parent),
        threads=2,
        log_level="info",
    )


def _forecast(out: Path) -> ForecastCmd:
    out.mkdir(parents=True, exist_ok=True)
    return ForecastCmd(
        run_id="run-1",
        out_dir=str(out),
        files={"context": "context.arrow"},
        params=ForecastParams(
            horizon=3,
            samples=2,
            sample_batch=2,
            seed=7,
            sampling={"temperature": 1.0, "top_p": 0.9, "top_k": 0},
            channels=["close"],
            quantiles=None,
        ),
    )


def _scenario(weights: Path, payload: dict[str, object]) -> None:
    weights.mkdir(parents=True, exist_ok=True)
    (weights / "scenario.json").write_text(json.dumps(payload), encoding="utf-8")


def _worker(tmp_path: Path) -> WorkerProcess:
    return WorkerProcess(Path(sys.executable), "probe", tmp_path, 2)


async def test_handshake_ready(tmp_path: Path) -> None:
    weights = tmp_path / "weights"
    weights.mkdir()
    worker = _worker(tmp_path)
    ready = await worker.handshake(_init(weights))
    assert ready.model_id == "fake"
    assert ready.protocol == 1
    assert ready.outputs == "sample_paths"
    await worker.exchange(Unload())
    await worker.reap()


async def test_env_allowlist_excludes_secret_token_and_proxy(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("ALPACA_SECRET", "secret-alpaca-value")
    monkeypatch.setenv("HF_TOKEN", "hf-token-value")
    monkeypatch.setenv("HTTPS_PROXY", "http://proxy.example")
    store = SecretStore()
    store.set("alpaca.secret_key", "alpaca-store-secret-value")
    env = build_worker_env(tmp_path, 2)
    out = tmp_path / "child.json"
    code = (
        "import json, os, sys\n"
        f"json.dump({{'env': dict(os.environ), 'argv': sys.argv}}, open({str(out)!r}, 'w'))\n"
    )
    proc = subprocess.run(
        [sys.executable, "-c", code],
        env=env,
        check=False,
        capture_output=True,
        text=True,
    )
    assert proc.returncode == 0, proc.stderr
    blob = out.read_text(encoding="utf-8")
    for forbidden in (
        "secret-alpaca-value",
        "hf-token-value",
        "http://proxy.example",
        "alpaca-store-secret-value",
        "ALPACA_SECRET",
        "HF_TOKEN",
        "HTTPS_PROXY",
        store.get("alpaca.secret_key") or "",
    ):
        assert forbidden not in blob
    assert json.loads(blob)["env"]["PATH"] == "/usr/bin:/bin:/usr/sbin:/sbin"
    assert json.loads(blob)["env"]["HF_HUB_OFFLINE"] == "1"


async def test_stderr_is_drained_and_capped(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    weights = tmp_path / "weights"
    _scenario(weights, {"stderr_line": "z" * 5000})
    caplog.set_level(logging.INFO, logger="quantora_engine.models.worker.probe")
    worker = _worker(tmp_path)
    await worker.handshake(_init(weights))
    await asyncio.sleep(0.05)
    logged = [rec.getMessage() for rec in caplog.records]
    assert logged
    assert all(len(line) <= 2048 for line in logged)
    await worker.reap()


async def test_stdout_garbage_kills_worker(tmp_path: Path) -> None:
    weights = tmp_path / "weights"
    _scenario(weights, {"garbage": True})
    worker = _worker(tmp_path)
    with pytest.raises(WorkerFailure) as caught:
        await worker.handshake(_init(weights))
    assert caught.value.code == "models.worker_protocol"
    await worker.reap()


async def test_eof_on_stdin_exits_child(tmp_path: Path) -> None:
    worker = _worker(tmp_path)
    await worker.spawn()
    worker.close_stdin()
    await asyncio.wait_for(worker.reap(timeout=2), 3)
    assert worker._proc is not None
    assert worker._proc.returncode == 0


async def test_kill_and_reap(tmp_path: Path) -> None:
    weights = tmp_path / "weights"
    _scenario(weights, {"hang": True})
    worker = _worker(tmp_path)
    await worker.handshake(_init(weights))
    task = asyncio.create_task(worker.exchange(_forecast(tmp_path / "out")))
    await asyncio.sleep(0.05)
    worker.kill()
    await worker.reap()
    with pytest.raises(WorkerFailure):
        await task
    assert worker._proc is not None
    assert worker._proc.returncode is not None


async def test_socket_guard_refuses_connect(tmp_path: Path) -> None:
    weights = tmp_path / "weights"
    _scenario(weights, {"network_attempt": True})
    worker = _worker(tmp_path)
    with pytest.raises(WorkerFailure) as caught:
        await worker.handshake(_init(weights))
    assert caught.value.code == "network_attempt"
    await worker.reap()


async def test_fake_samples_are_deterministic(tmp_path: Path) -> None:
    weights = tmp_path / "weights"
    weights.mkdir()
    out = tmp_path / "out"
    worker = _worker(tmp_path)
    await worker.handshake(_init(weights))
    first = await worker.exchange(_forecast(out))
    await worker.reap()
    worker2 = _worker(tmp_path)
    await worker2.handshake(_init(weights))
    second = await worker2.exchange(_forecast(out))
    await worker2.reap()
    assert isinstance(first[-1], Done) and isinstance(second[-1], Done)
    values = load_worker_array(out, "batch-0.arrow")
    assert values.shape == (2, 3, 1)
    assert values[0, 0, 0] == 7
    assert values[1, 2, 0] == 7 + 1 + 2
    again = load_worker_array(out, "batch-0.arrow")
    assert np.array_equal(values, again)


async def test_fake_crash_at_batch(tmp_path: Path) -> None:
    weights = tmp_path / "weights"
    _scenario(weights, {"crash_at_batch": 0})
    worker = _worker(tmp_path)
    await worker.handshake(_init(weights))
    with pytest.raises(WorkerFailure):
        await worker.exchange(_forecast(tmp_path / "out"))
    await worker.reap()


async def test_fake_mps_unsupported(tmp_path: Path) -> None:
    weights = tmp_path / "weights"
    _scenario(weights, {"mps_unsupported": True})
    worker = _worker(tmp_path)
    with pytest.raises(WorkerFailure) as caught:
        await worker.handshake(_init(weights, backend="mps"))
    assert caught.value.code == "mps_unsupported_op"
    await worker.reap()


async def test_fake_hang_answers_cancel(tmp_path: Path) -> None:
    from quantora_protocol.messages import Cancel, Cancelled

    weights = tmp_path / "weights"
    _scenario(weights, {"hang": True})
    worker = _worker(tmp_path)
    await worker.handshake(_init(weights))
    task = asyncio.create_task(worker.exchange(_forecast(tmp_path / "out")))
    await asyncio.sleep(0.05)
    await worker.send(Cancel(run_id="run-1"))
    messages = await asyncio.wait_for(task, 2)
    assert isinstance(messages[-1], Cancelled)
    await worker.reap()


async def test_fake_ignore_cancel(tmp_path: Path) -> None:
    from quantora_protocol.messages import Cancel

    weights = tmp_path / "weights"
    _scenario(weights, {"hang": True, "ignore_cancel": True})
    worker = _worker(tmp_path)
    await worker.handshake(_init(weights))
    task = asyncio.create_task(worker.exchange(_forecast(tmp_path / "out")))
    await asyncio.sleep(0.05)
    await worker.send(Cancel(run_id="run-1"))
    await asyncio.sleep(0.1)
    assert not task.done()
    worker.kill()
    await worker.reap()
    with pytest.raises(WorkerFailure):
        await task


async def test_fake_non_finite_output(tmp_path: Path) -> None:
    weights = tmp_path / "weights"
    _scenario(weights, {"non_finite": True})
    out = tmp_path / "out"
    worker = _worker(tmp_path)
    await worker.handshake(_init(weights))
    await worker.exchange(_forecast(out))
    values = load_worker_array(out, "batch-0.arrow")
    assert not np.isfinite(values[0, 0, 0])
    await worker.reap()


async def test_fake_giant_line(tmp_path: Path) -> None:
    weights = tmp_path / "weights"
    _scenario(weights, {"giant_line": True})
    worker = _worker(tmp_path)
    await worker.handshake(_init(weights))
    with pytest.raises(WorkerFailure) as caught:
        await worker.exchange(_forecast(tmp_path / "out"))
    assert caught.value.code == "models.worker_protocol"
    await worker.reap()


async def test_fake_outside_path(tmp_path: Path) -> None:
    weights = tmp_path / "weights"
    _scenario(weights, {"outside_path": True})
    out = tmp_path / "out"
    worker = _worker(tmp_path)
    await worker.handshake(_init(weights))
    messages = await worker.exchange(_forecast(out))
    batch = messages[0]
    assert not isinstance(batch, (Done, ErrorMsg))
    file_name = batch.file
    with pytest.raises(ValueError, match="escapes"):
        load_worker_array(out, file_name)
    await worker.reap()
