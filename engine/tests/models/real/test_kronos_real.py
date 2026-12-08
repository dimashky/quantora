"""Real Kronos worker: forecasts, cancel, fallback, memory, and the network guard.

Every test is marked `model`. A missing weight cache or worker environment skips.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import os
import socket
import time
from collections.abc import Callable
from pathlib import Path

import numpy as np
import pytest
from quantora_protocol.arrays import write_array
from quantora_protocol.messages import (
    Batch,
    Bye,
    Cancel,
    Cancelled,
    Done,
    ErrorMsg,
    ForecastCmd,
    ForecastParams,
    Init,
    Ready,
    Unload,
)

from quantora_engine.context import EngineContext
from quantora_engine.hardware.footprint import phys_footprint
from quantora_engine.models.catalog import CATALOG
from quantora_engine.models.contract import ForecastRequest
from quantora_engine.models.errors import ModelError
from quantora_engine.models.inputs import load_context
from quantora_engine.models.manager import ForecastResult
from quantora_engine.models.registry import worker_command, worker_root
from quantora_engine.models.sizing import CANCEL_GRACE_S
from quantora_engine.models.worker import WorkerProcess

pytestmark = pytest.mark.model

_CHANNELS = list(CATALOG["kronos-base"].channels)
_PROTOCOL = (Init, ForecastCmd, Cancel, Unload, Ready, Batch, Done, Cancelled, ErrorMsg, Bye)
_MIB = 1024 * 1024
_RESULTS = Path(__file__).resolve().parents[3] / "bench" / "results" / "phase3b" / "mps_vs_cpu.json"
_WRAPPER = Path(__file__).with_name("force_mps_fail_worker.py")


def _request(instrument_id: int, **overrides: object) -> ForecastRequest:
    data: dict[str, object] = {
        "model_id": "kronos-base",
        "instrument_id": instrument_id,
        "tf": "1h",
        "source": "binance",
        "context_bars": 128,
        "horizon": 4,
        "samples": 3,
        "sample_batch": 1,
        "seed": 7,
        "backend": "cpu",
        "adjust": "raw",
        "sessions": "all",
    }
    data.update(overrides)
    return ForecastRequest(**data)  # type: ignore[arg-type]


async def _run(ctx: EngineContext, request: ForecastRequest) -> ForecastResult:
    spec = CATALOG["kronos-base"]
    built = await asyncio.to_thread(load_context, ctx, request, spec)
    return await ctx.models.forecast_input(request, built, list(spec.channels))


def _alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


async def _until(predicate: Callable[[], bool], timeout: float = 90) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return
        await asyncio.sleep(0.02)
    raise AssertionError("timed out")


def _finite(values: np.ndarray, shape: tuple[int, ...]) -> None:
    assert values.shape == shape
    assert bool(np.isfinite(values).all())


async def test_round_trip_cpu(kronos_ctx: tuple[EngineContext, int]) -> None:
    ctx, instrument_id = kronos_ctx
    status = await ctx.models.load("kronos-base", "cpu")
    assert status["state"] == "ready"
    assert status["backend"] == "cpu"
    result = await _run(ctx, _request(instrument_id))
    _finite(result.values, (3, 4, 6))
    assert result.evidence.kind == "model_forecast"
    assert result.evidence.versions["torch"]
    assert result.evidence.versions["adapter"]
    assert result.evidence.volume_used is True
    assert result.evidence.tz == "UTC"
    assert result.evidence.calibrated is False
    unloaded = await ctx.models.unload("kronos-base")
    assert unloaded["state"] == "installed"
    assert ctx.rm.snapshot()["model_used_mb"] == 0


async def test_cpu_reproducible_with_seed(kronos_ctx: tuple[EngineContext, int]) -> None:
    ctx, instrument_id = kronos_ctx
    await ctx.models.load("kronos-base", "cpu")
    first = await _run(ctx, _request(instrument_id, seed=7))
    first_pid = ctx.models.worker_pid("kronos-base")
    await ctx.models.unload("kronos-base")
    await ctx.models.load("kronos-base", "cpu")
    second_pid = ctx.models.worker_pid("kronos-base")
    second = await _run(ctx, _request(instrument_id, seed=7))
    assert first_pid is not None and second_pid is not None
    assert first_pid != second_pid
    assert np.array_equal(first.values, second.values)
    assert first.evidence.context_hash == second.evidence.context_hash
    assert first.evidence.seed == 7 and second.evidence.seed == 7
    loose_a = await _run(ctx, _request(instrument_id, seed=None))
    loose_b = await _run(ctx, _request(instrument_id, seed=None))
    assert loose_a.evidence.seed is not None
    assert loose_b.evidence.seed is not None
    assert loose_a.evidence.seed != loose_b.evidence.seed
    assert not np.array_equal(loose_a.values, loose_b.values)


async def test_mps_and_cpu_differ_but_both_finite(
    kronos_ctx: tuple[EngineContext, int],
) -> None:
    ctx, instrument_id = kronos_ctx
    loaded = await ctx.models.load("kronos-base", "auto")
    if loaded["backend"] == "cpu":
        pytest.skip("worker backend auto came back cpu")
    request = _request(instrument_id, backend="auto", seed=7)
    on_auto = await _run(ctx, request)
    on_cpu = await _run(ctx, _request(instrument_id, backend="cpu", seed=7))
    _finite(on_auto.values, (3, 4, 6))
    _finite(on_cpu.values, (3, 4, 6))
    if os.environ.get("QUANTORA_RECORD_RESULTS") == "1":
        diff = float(np.max(np.abs(on_auto.values - on_cpu.values)))
        _RESULTS.parent.mkdir(parents=True, exist_ok=True)
        _RESULTS.write_text(
            json.dumps(
                {
                    "max_abs_diff": diff,
                    "shape": [3, 4, 6],
                    "auto_backend": loaded["backend"],
                    "finite": True,
                },
                indent=2,
            )
            + "\n",
            encoding="utf-8",
        )


async def test_forced_mps_failure_falls_back(
    kronos_ctx: tuple[EngineContext, int], monkeypatch: pytest.MonkeyPatch
) -> None:
    ctx, instrument_id = kronos_ctx
    python = worker_root("kronos") / ".venv" / "bin" / "python"

    def command(_spec: object) -> tuple[Path, list[str]]:
        return python, [str(_WRAPPER)]

    monkeypatch.setattr("quantora_engine.models.registry.worker_command", command)
    monkeypatch.setattr("quantora_engine.models.manager.worker_command", command)
    result = await _run(ctx, _request(instrument_id, backend="auto", seed=7))
    _finite(result.values, (3, 4, 6))
    assert result.evidence.backend_used == "cpu"
    assert result.evidence.fallback == {
        "from": "mps",
        "to": "cpu",
        "reason_code": "mps_unsupported_op",
        "after_samples": 0,
    }
    await ctx.models.unload("kronos-base")
    again = await ctx.models.load("kronos-base", "auto")
    assert again["backend"] == "cpu"


async def test_cancel_at_a_batch_boundary(kronos_ctx: tuple[EngineContext, int]) -> None:
    ctx, instrument_id = kronos_ctx
    # One in-flight horizon-120 batch has to finish after Cancel and leave the
    # worker idle. The wait is the shipped CANCEL_GRACE_S, so widening or
    # shrinking the grace this path uses fails the test.
    assert ctx.models.cancel_grace == CANCEL_GRACE_S
    seen: list[Batch] = []
    original = WorkerProcess.read_message

    async def read_message(self: WorkerProcess) -> object:
        message = await original(self)
        if isinstance(message, Batch):
            seen.append(message)
        return message

    WorkerProcess.read_message = read_message  # type: ignore[method-assign]
    at_request: list[int] = []

    async def watch() -> None:
        while not seen:
            await asyncio.sleep(0.01)
        at_request.append(len(seen))
        ctx.models.request_cancel("kronos-base")

    request = _request(instrument_id, horizon=120, samples=6, sample_batch=1, backend="auto")
    run = asyncio.create_task(_run(ctx, request))
    watcher = asyncio.create_task(watch())
    try:
        with pytest.raises(ModelError) as caught:
            await asyncio.wait_for(run, 180)
        await asyncio.wait_for(watcher, 5)
    finally:
        WorkerProcess.read_message = original  # type: ignore[method-assign]
        for task in (run, watcher):
            if not task.done():
                task.cancel()
        for task in (run, watcher):
            with contextlib.suppress(asyncio.CancelledError, ModelError, TimeoutError):
                await task
    assert caught.value.code == "models.cancelled", caught.value.code
    assert at_request
    assert len(seen) <= at_request[0] + 1
    assert ctx.models.status("kronos-base")["state"] == "ready"
    pid = ctx.models.worker_pid("kronos-base")
    assert pid is not None and _alive(pid)
    follow = await _run(ctx, _request(instrument_id, seed=7, backend="auto"))
    assert ctx.models.worker_pid("kronos-base") == pid
    _finite(follow.values, (3, 4, 6))


async def test_memory_returns_after_unload(kronos_ctx: tuple[EngineContext, int]) -> None:
    ctx, instrument_id = kronos_ctx
    before = phys_footprint(os.getpid())
    assert before is not None
    await ctx.models.load("kronos-base", "cpu")
    pid = ctx.models.worker_pid("kronos-base")
    assert pid is not None
    await _run(ctx, _request(instrument_id))
    await ctx.models.unload("kronos-base")
    deadline = time.monotonic() + 2
    while time.monotonic() < deadline and _alive(pid):
        await asyncio.sleep(0.02)
    assert not _alive(pid)
    assert phys_footprint(pid) is None
    after = phys_footprint(os.getpid())
    assert after is not None
    assert after - before <= 100 * _MIB


def _guard(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Fail this process on a non-loopback connect. Loopback and Unix sockets stay open."""
    attempts: list[str] = []
    original_connect = socket.socket.connect
    original_create = socket.create_connection

    def host_of(address: object) -> str | None:
        if isinstance(address, (str, bytes)):
            return None
        if isinstance(address, tuple) and address:
            host = address[0]
            return host.decode() if isinstance(host, bytes) else str(host)
        return ""

    def connect(self: socket.socket, address: object) -> None:
        host = host_of(address)
        if host not in {None, "127.0.0.1", "::1"}:
            attempts.append(host or "")
            raise AssertionError(f"non-loopback connect to {host}")
        original_connect(self, address)  # type: ignore[arg-type]

    def create_connection(address: object, *args: object, **kwargs: object) -> socket.socket:
        host = host_of(address)
        if host not in {None, "127.0.0.1", "::1"}:
            attempts.append(host or "")
            raise AssertionError(f"non-loopback connect to {host}")
        return original_create(address, *args, **kwargs)  # type: ignore[arg-type, no-any-return]

    monkeypatch.setattr(socket.socket, "connect", connect)
    monkeypatch.setattr(socket, "create_connection", create_connection)
    return attempts


def _arrow_run(run_dir: Path, *, rows: int, horizon: int) -> dict[str, str]:
    run_dir.mkdir(parents=True, mode=0o700, exist_ok=True)
    rng = np.random.default_rng(7)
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
    context = np.column_stack([open_, high, low, close, volume])
    t0 = (1_700_000_000_000 // 3_600_000) * 3_600_000
    timestamps = t0 + np.arange(rows, dtype=np.int64) * 3_600_000
    future = timestamps[-1] + np.arange(1, horizon + 1, dtype=np.int64) * 3_600_000
    write_array(run_dir / "context.arrow", np.ascontiguousarray(context, dtype=np.float64))
    write_array(run_dir / "timestamps.arrow", timestamps)
    write_array(run_dir / "future.arrow", future)
    return {
        "context": "context.arrow",
        "timestamps": "timestamps.arrow",
        "future": "future.arrow",
    }


def _forecast_cmd(
    run_dir: Path, files: dict[str, str], *, horizon: int, samples: int
) -> ForecastCmd:
    return ForecastCmd(
        run_id=run_dir.name,
        out_dir=str(run_dir),
        files=files,
        params=ForecastParams(
            horizon=horizon,
            samples=samples,
            sample_batch=1,
            seed=7,
            sampling={"temperature": 1.0, "top_k": 0, "top_p": 0.9},
            channels=_CHANNELS,
            tz="UTC",
        ),
    )


async def _direct_worker(
    ctx: EngineContext, args: list[str], *, horizon: int, samples: int, rows: int
) -> tuple[Ready, list[object], WorkerProcess]:
    python, _default = worker_command(CATALOG["kronos-base"])
    worker = WorkerProcess(python, "kronos-base", ctx.paths.root, 2, args=args)
    run_dir = ctx.paths.model_tmp / f"direct-{horizon}-{samples}"
    files = _arrow_run(run_dir, rows=rows, horizon=horizon)
    try:
        ready = await worker.handshake(
            Init(
                protocol=1,
                model_id="kronos-base",
                backend="cpu",
                weights_dir=str(ctx.paths.models / "kronos-base"),
                run_root=str(ctx.paths.model_tmp),
                threads=2,
                log_level="info",
            )
        )
        messages = await worker.exchange(
            _forecast_cmd(run_dir, files, horizon=horizon, samples=samples)
        )
        return ready, messages, worker
    except BaseException:
        worker.kill()
        await worker.reap()
        raise


async def test_no_network_during_inference(
    kronos_ctx: tuple[EngineContext, int], monkeypatch: pytest.MonkeyPatch
) -> None:
    ctx, instrument_id = kronos_ctx
    attempts = _guard(monkeypatch)
    result = await _run(ctx, _request(instrument_id))
    _finite(result.values, (3, 4, 6))
    assert attempts == []
    await ctx.models.unload("kronos-base")
    _ready, messages, worker = await _direct_worker(
        ctx,
        [str(_WRAPPER), "--force-network"],
        horizon=1,
        samples=1,
        rows=8,
    )
    try:
        assert messages
        last = messages[-1]
        assert isinstance(last, ErrorMsg)
        assert last.code == "network_attempt"
    finally:
        worker.kill()
        await worker.reap()


async def test_real_adapter_messages_validate(kronos_ctx: tuple[EngineContext, int]) -> None:
    ctx, _instrument_id = kronos_ctx
    _python, args = worker_command(CATALOG["kronos-base"])
    ready, messages, worker = await _direct_worker(ctx, args, horizon=4, samples=3, rows=128)
    try:
        assert ready.footprint_bytes > 0
        assert isinstance(ready, Ready)
        assert messages
        assert all(isinstance(item, _PROTOCOL) for item in messages)
        assert isinstance(messages[-1], Done)
        assert any(isinstance(item, Batch) for item in messages)
    finally:
        worker.kill()
        await worker.reap()


async def test_shutdown_while_a_real_run_is_active(
    kronos_ctx: tuple[EngineContext, int],
) -> None:
    ctx, instrument_id = kronos_ctx
    request = _request(instrument_id, horizon=120, samples=20, backend="cpu", seed=1)
    run = asyncio.create_task(_run(ctx, request))
    try:
        await _until(lambda: ctx.models.status("kronos-base")["state"] == "running")
        pid = ctx.models.worker_pid("kronos-base")
        assert pid is not None and _alive(pid)
        started = time.perf_counter()
        ctx.request_stop()
        await ctx.stop()
        elapsed = time.perf_counter() - started
        assert elapsed < 4
        deadline = time.monotonic() + 2
        while time.monotonic() < deadline and _alive(pid):
            await asyncio.sleep(0.02)
        assert not _alive(pid)
        with pytest.raises(ModelError):
            await run
    finally:
        if not run.done():
            run.cancel()
            with contextlib.suppress(asyncio.CancelledError, ModelError):
                await run
