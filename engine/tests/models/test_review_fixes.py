"""Locks for the phase 3A review: batches, leases, runs, pressure, and deadlines."""

import asyncio
import json
import stat
import time
from dataclasses import replace

import numpy as np
import pytest

from quantora_engine.context import EngineContext
from quantora_engine.core.errors import InvalidTaskState, OverBudget
from quantora_engine.hardware.monitor import MetricsSample
from quantora_engine.models.contract import ForecastRequest
from quantora_engine.models.errors import ModelError
from quantora_engine.models.manager import SAMPLE_REDUCED_NOTE
from quantora_engine.resources.manager import HALVED_NOTE
from quantora_engine.resources.pressure import PressureState
from quantora_engine.resources.profiles import PROFILES
from tests.models.test_manager import _pin, _request, _scenario, _spec, _until


def _values(rows: int = 8) -> np.ndarray:
    return np.arange(rows * 5, dtype=np.float64).reshape(rows, 5)


def _forecast(model_id: str, **overrides: object) -> ForecastRequest:
    data: dict[str, object] = {
        "model_id": model_id,
        "instrument_id": 1,
        "tf": "1m",
        "context_bars": 8,
        "horizon": 3,
        "samples": 2,
        "seed": 7,
        "backend": "cpu",
    }
    data.update(overrides)
    return ForecastRequest(**data)  # type: ignore[arg-type]


def _sample(t: float, swap: int) -> MetricsSample:
    return MetricsSample(
        t=t,
        level=1,
        swap_used=swap,
        compressed_bytes=0,
        wired_bytes=0,
        pageouts_total=0,
        cpu_pct=0.0,
        engine_footprint=None,
        app_footprint=None,
        top_processes=[],
        gpu_pct=None,
        disk_free=0,
        data_dir_bytes=None,
    )


async def test_forecast_concatenates_every_batch(
    ctx: EngineContext, monkeypatch: pytest.MonkeyPatch
) -> None:
    spec = _spec(b"{}", worker="fake")
    _pin(ctx, spec, b"{}", monkeypatch)
    await ctx.models.load(spec.id, "cpu")
    result = await ctx.models.forecast(
        _forecast(spec.id, samples=7, sample_batch=3, horizon=2),
        _values(),
        ["close"],
    )
    assert result.values.shape == (7, 2, 1)
    assert result.values[6, 0, 0] == 7 + 6


async def test_short_batch_fails_the_run(
    ctx: EngineContext, monkeypatch: pytest.MonkeyPatch
) -> None:
    spec = _spec(b"{}", worker="fake")
    _pin(ctx, spec, b"{}", monkeypatch)
    _scenario(ctx, spec.id, '{"short_batch": true}')
    await ctx.models.load(spec.id, "cpu")
    with pytest.raises(ModelError) as caught:
        await ctx.models.forecast(
            _forecast(spec.id, samples=4, sample_batch=4), _values(), ["close"]
        )
    assert caught.value.code == "models.bad_output"


async def test_over_budget_then_second_load_still_checks_the_lease(
    ctx: EngineContext, monkeypatch: pytest.MonkeyPatch
) -> None:
    spec = replace(_spec(b"{}", worker="fake"), peak_mb=10_000)
    _pin(ctx, spec, b"{}", monkeypatch)
    with pytest.raises(OverBudget):
        await ctx.models.load(spec.id, "cpu")
    assert ctx.rm.snapshot()["model_used_mb"] == 0
    with pytest.raises(OverBudget):
        await ctx.models.load(spec.id, "cpu")
    assert ctx.rm.snapshot()["model_used_mb"] == 0
    assert ctx.models.status(spec.id)["state"] != "ready"


async def test_forecast_evidence_uses_the_supplied_arrays(
    ctx: EngineContext, monkeypatch: pytest.MonkeyPatch
) -> None:
    spec = _spec(b"{}", worker="fake")
    _pin(ctx, spec, b"{}", monkeypatch)
    await ctx.models.load(spec.id, "cpu")
    result = await ctx.models.forecast(
        _forecast(spec.id, source="binance", seed=None, volume="auto"),
        _values(),
        ["close"],
    )
    assert result.evidence.context_hash != "pending"
    assert len(result.evidence.context_hash) == 64
    assert result.evidence.volume_used is True
    assert result.evidence.volume_scope == "single_venue"
    assert result.evidence.seed is not None
    assert result.values[0, 0, 0] == result.evidence.seed
    omitted = await ctx.models.forecast(
        _forecast(spec.id, source="alpaca", seed=4, volume="omit"),
        _values(),
        ["close"],
    )
    assert omitted.evidence.volume_used is False
    assert omitted.evidence.volume_scope == "consolidated"
    assert omitted.evidence.seed == 4


async def test_run_dir_is_private_and_removed(
    ctx: EngineContext, monkeypatch: pytest.MonkeyPatch
) -> None:
    spec = _spec(b"{}", worker="fake")
    _pin(ctx, spec, b"{}", monkeypatch)
    _scenario(ctx, spec.id, '{"hang": true}')
    await ctx.models.load(spec.id, "cpu")
    task = asyncio.create_task(ctx.models.forecast(_request(spec.id), _values(), ["close"]))
    await _until(lambda: ctx.models.status(spec.id)["state"] == "running")
    runs = [path for path in ctx.paths.model_tmp.iterdir() if path.is_dir() and path.name != "home"]
    assert len(runs) == 1
    assert stat.S_IMODE(runs[0].stat().st_mode) == 0o700
    assert (runs[0] / "context.arrow").is_file()
    ctx.models.request_cancel(spec.id)
    with pytest.raises(ModelError) as caught:
        await task
    assert "cancelled" in caught.value.message.lower()
    assert not runs[0].exists()


async def test_start_sweeps_stale_run_dirs(ctx: EngineContext) -> None:
    stale = ctx.paths.model_tmp / "stale-run"
    stale.mkdir(parents=True)
    (stale / "left.arrow").write_text("x")
    home = ctx.paths.model_tmp / "home"
    home.mkdir(parents=True, exist_ok=True)
    (home / "keep").write_text("y")
    await ctx.start()
    try:
        assert not stale.exists()
        assert (home / "keep").is_file()
    finally:
        ctx.monitor.stop()


async def test_forecast_run_is_stored_and_does_not_resume(
    ctx: EngineContext, monkeypatch: pytest.MonkeyPatch
) -> None:
    from quantora_engine.models.task import submit_forecast

    spec = _spec(b"{}", worker="fake")
    _pin(ctx, spec, b"{}", monkeypatch)
    request = _forecast(spec.id, samples=2, seed=7)
    task_id = submit_forecast(ctx, request, _values(), ["close"])
    await _until(lambda: ctx.queue.get(task_id).state.value == "completed")
    row = ctx.app_db.execute("SELECT estimate FROM tasks WHERE id = ?", (task_id,))[0]
    estimate = json.loads(row["estimate"])
    assert estimate["memory_mb"] == 32
    assert estimate["kind"] == "io"
    run_id = ctx.queue.get(task_id).result["run_id"]
    stored = ctx.forecasts.get(run_id)
    assert stored is not None
    assert stored.n == 2
    ctx.app_db.execute("UPDATE tasks SET state = 'interrupted' WHERE id = ?", (task_id,))
    with pytest.raises(InvalidTaskState):
        ctx.queue.resume(task_id)


async def test_normal_forecast_does_not_note_a_reduced_batch(
    ctx: EngineContext, monkeypatch: pytest.MonkeyPatch
) -> None:
    spec = _spec(b"{}", worker="fake")
    _pin(ctx, spec, b"{}", monkeypatch)
    ctx.rm.on_pressure(PressureState.NORMAL)
    result = await ctx.models.forecast(_forecast(spec.id, samples=6), _values(), ["close"])
    assert SAMPLE_REDUCED_NOTE not in result.notes
    assert HALVED_NOTE not in result.notes
    assert (ctx.paths.models / spec.id / "batches.txt").read_text().strip() == "6,1"


async def test_elevated_does_not_shrink_a_one_row_sample_batch(
    ctx: EngineContext, monkeypatch: pytest.MonkeyPatch
) -> None:
    spec = _spec(b"{}", worker="fake")
    _pin(ctx, spec, b"{}", monkeypatch)
    ctx.rm.on_pressure(PressureState.ELEVATED)
    result = await ctx.models.forecast(_forecast(spec.id, samples=6), _values(), ["close"])
    assert SAMPLE_REDUCED_NOTE not in result.notes
    assert HALVED_NOTE not in result.notes
    assert result.values.shape[0] == 6
    assert (ctx.paths.models / spec.id / "batches.txt").read_text().strip() == "6,1"


async def test_critical_holds_without_dropping_the_model_lease(
    ctx: EngineContext, monkeypatch: pytest.MonkeyPatch
) -> None:
    spec = _spec(b"{}", worker="fake")
    _pin(ctx, spec, b"{}", monkeypatch)
    _scenario(ctx, spec.id, '{"delay_s": 0.2}')
    await ctx.models.load(spec.id, "cpu")
    task = asyncio.create_task(
        ctx.models.forecast(_forecast(spec.id, samples=4, sample_batch=2), _values(), ["close"])
    )
    await _until(lambda: ctx.models.status(spec.id)["state"] == "running")
    ctx.rm.on_pressure(PressureState.CRITICAL)
    await asyncio.sleep(0.7)
    assert not task.done()
    assert ctx.rm.snapshot()["model_used_mb"] > 0
    ctx.rm.on_pressure(PressureState.NORMAL)
    result = await asyncio.wait_for(task, 2)
    assert any("held for" in note and "memory pressure" in note for note in result.notes)
    assert ctx.rm.snapshot()["model_used_mb"] == 0


async def test_elevated_unloads_idle_models_and_easing_pumps_the_queue(
    ctx: EngineContext, monkeypatch: pytest.MonkeyPatch
) -> None:
    first = _spec(b"{}", worker="fake", model_id="idle-a")
    second = _spec(b"{}", worker="fake", model_id="idle-b")
    _pin(ctx, first, b"{}", monkeypatch)
    _pin(ctx, second, b"{}", monkeypatch)
    ctx.rm.set_profile(PROFILES["balanced"])
    await ctx.models.load(first.id, "cpu")
    assert ctx.models.status(first.id)["state"] == "ready"
    ctx.rm.on_pressure(PressureState.CRITICAL)
    await ctx.models.on_pressure(PressureState.CRITICAL)
    assert ctx.models.status(first.id)["state"] == "installed"
    assert ctx.rm.snapshot()["model_used_mb"] == 0
    queued = await ctx.models.load(second.id, "cpu")
    assert queued["state"] == "queued"
    ctx.rm.on_pressure(PressureState.NORMAL)
    await ctx.models.on_pressure(PressureState.NORMAL)
    await _until(lambda: ctx.models.status(second.id)["state"] == "ready")
    await ctx.models.unload(second.id)


async def test_pressure_callback_reaches_the_model_manager(ctx: EngineContext) -> None:
    seen: list[PressureState] = []

    async def spy(state: PressureState) -> None:
        seen.append(state)

    ctx.models.on_pressure = spy  # type: ignore[method-assign]
    ctx._loop = asyncio.get_running_loop()
    ctx._on_sample(_sample(0, 0))
    ctx._on_sample(_sample(1, 1024 * 2**20))
    await asyncio.sleep(0)
    assert seen == [PressureState.CRITICAL]


async def test_mps_error_during_run_restarts_from_sample_zero(
    ctx: EngineContext, monkeypatch: pytest.MonkeyPatch
) -> None:
    spec = _spec(b"{}", worker="fake")
    _pin(ctx, spec, b"{}", monkeypatch)
    _scenario(ctx, spec.id, '{"mps_error_at_batch": 1}')
    await ctx.models.load(spec.id, "auto")
    result = await ctx.models.forecast(
        _forecast(spec.id, samples=6, sample_batch=2, backend="auto", seed=9),
        _values(),
        ["close"],
    )
    assert result.evidence.backend_used == "cpu"
    assert result.evidence.fallback is not None
    assert result.evidence.fallback["after_samples"] == 1
    assert result.evidence.fallback["to"] == "cpu"
    assert result.values.shape[0] == 6
    assert result.values[0, 0, 0] == 9
    await ctx.models.unload(spec.id)
    _scenario(ctx, spec.id, "{}")
    await ctx.models.load(spec.id, "auto")
    backends = (ctx.paths.models / spec.id / "backends.txt").read_text().splitlines()
    assert backends[-1] == "cpu"
    await ctx.models.unload(spec.id)


async def test_cpu_request_does_not_reuse_an_mps_worker(
    ctx: EngineContext, monkeypatch: pytest.MonkeyPatch
) -> None:
    spec = _spec(b"{}", worker="fake")
    _pin(ctx, spec, b"{}", monkeypatch)
    await ctx.models.load(spec.id, "auto")
    assert ctx.models.status(spec.id)["backend"] == "mps"
    loaded = await ctx.models.load(spec.id, "cpu")
    assert loaded["backend"] == "cpu"
    assert (ctx.paths.models / spec.id / "backends.txt").read_text().splitlines()[-1] == "cpu"
    await ctx.models.unload(spec.id)


async def test_ready_device_and_fallback_are_recorded(
    ctx: EngineContext, monkeypatch: pytest.MonkeyPatch
) -> None:
    spec = _spec(b"{}", worker="fake")
    _pin(ctx, spec, b"{}", monkeypatch)
    _scenario(ctx, spec.id, '{"ready_fallback": true}')
    loaded = await ctx.models.load(spec.id, "auto")
    assert loaded["backend"] == "cpu"
    result = await ctx.models.forecast(
        _forecast(spec.id, backend="auto", seed=3), _values(), ["close"]
    )
    assert result.evidence.fallback is not None
    assert result.evidence.fallback["from"] == "mps"
    assert result.evidence.fallback["after_samples"] == 0
    assert result.evidence.backend_used == "cpu"


async def test_handshake_timeout_releases_the_lease(
    ctx: EngineContext, monkeypatch: pytest.MonkeyPatch
) -> None:
    spec = _spec(b"{}", worker="fake")
    _pin(ctx, spec, b"{}", monkeypatch)
    _scenario(ctx, spec.id, '{"hang_ready": true}')
    ctx.models.handshake_timeout = 0.2
    with pytest.raises(ModelError) as caught:
        await asyncio.wait_for(ctx.models.load(spec.id, "cpu"), 2)
    assert caught.value.code == "models.worker_timeout"
    assert ctx.models.status(spec.id)["state"] == "failed"
    assert ctx.rm.snapshot()["model_used_mb"] == 0


async def test_unload_of_a_worker_that_ignores_unload_kills_within_grace(
    ctx: EngineContext, monkeypatch: pytest.MonkeyPatch
) -> None:
    spec = _spec(b"{}", worker="fake")
    _pin(ctx, spec, b"{}", monkeypatch)
    _scenario(ctx, spec.id, '{"ignore_unload": true}')
    await ctx.models.load(spec.id, "cpu")
    ctx.models.unload_grace = 0.3
    started = time.monotonic()
    await asyncio.wait_for(ctx.models.unload(spec.id), 2)
    assert time.monotonic() - started < 1.5
    assert ctx.models.status(spec.id)["state"] == "installed"
    assert ctx.rm.snapshot()["model_used_mb"] == 0


async def test_silent_worker_is_killed_at_the_batch_deadline(
    ctx: EngineContext, monkeypatch: pytest.MonkeyPatch
) -> None:
    spec = _spec(b"{}", worker="fake")
    _pin(ctx, spec, b"{}", monkeypatch)
    _scenario(ctx, spec.id, '{"hang": true}')
    await ctx.models.load(spec.id, "cpu")
    ctx.models.batch_deadline = 0.3
    with pytest.raises(ModelError) as caught:
        await asyncio.wait_for(ctx.models.forecast(_request(spec.id), _values(), ["close"]), 2)
    assert caught.value.code == "models.worker_timeout"
    assert ctx.models.status(spec.id)["state"] == "failed"
    assert ctx.rm.snapshot()["model_used_mb"] == 0


async def test_force_unload_ends_installed_and_cancel_raises(
    ctx: EngineContext, monkeypatch: pytest.MonkeyPatch
) -> None:
    spec = _spec(b"{}", worker="fake")
    _pin(ctx, spec, b"{}", monkeypatch)
    _scenario(ctx, spec.id, '{"hang": true}')
    await ctx.models.load(spec.id, "cpu")
    failed: list[str] = []
    original = ctx.models._fail

    async def spy(model_id: str, exc: object) -> None:
        failed.append(model_id)
        await original(model_id, exc)  # type: ignore[arg-type]

    monkeypatch.setattr(ctx.models, "_fail", spy)
    task = asyncio.create_task(ctx.models.forecast(_request(spec.id), _values(), ["close"]))
    await _until(lambda: ctx.models.status(spec.id)["state"] == "running")
    await ctx.models.unload(spec.id, force=True)
    with pytest.raises(ModelError):
        await task
    assert failed == []
    assert ctx.models.status(spec.id)["state"] == "installed"
    assert ctx.rm.snapshot()["model_used_mb"] == 0


async def test_spawn_uses_profile_threads_and_refuses_other_workers(
    ctx: EngineContext, monkeypatch: pytest.MonkeyPatch
) -> None:
    spec = _spec(b"{}", worker="fake")
    _pin(ctx, spec, b"{}", monkeypatch)
    ctx.rm.set_profile(PROFILES["balanced"])
    await ctx.models.load(spec.id, "cpu")
    init = json.loads((ctx.paths.models / spec.id / "init.json").read_text())
    assert init["threads"] == PROFILES["balanced"].duckdb_threads
    assert init["backend"] == "cpu"
    await ctx.models.unload(spec.id)
    other = replace(spec, id="other-model", worker="other")
    _pin(ctx, other, b"{}", monkeypatch)
    with pytest.raises(ModelError) as caught:
        await ctx.models.load(other.id, "cpu")
    assert caught.value.code == "models.no_worker"
    assert ctx.rm.snapshot()["model_used_mb"] == 0
    assert not (ctx.paths.models / other.id / "init.json").exists()


async def test_load_refreshes_verified_at(
    ctx: EngineContext, monkeypatch: pytest.MonkeyPatch
) -> None:
    from quantora_engine.models.install import submit_model_install

    spec = _spec(b"{}", worker="fake")
    _pin(ctx, spec, b"{}", monkeypatch)
    started = submit_model_install(ctx, spec.id)
    await _until(lambda: ctx.queue.get(started.task_id).state.value == "completed")
    ctx.app_db.execute("UPDATE model_installs SET verified_at = 1 WHERE model_id = ?", (spec.id,))
    await ctx.models.load(spec.id, "cpu")
    row = ctx.app_db.execute(
        "SELECT verified_at FROM model_installs WHERE model_id = ?", (spec.id,)
    )[0]
    assert row["verified_at"] > 1
    stats = ctx.app_db.execute(
        "SELECT backend, last_load_ms FROM model_backend_stats WHERE model_id = ?", (spec.id,)
    )
    assert stats and stats[0]["backend"] == "cpu"
    assert stats[0]["last_load_ms"] is not None
    await ctx.models.unload(spec.id)


async def test_min_context_is_refused_by_forecast(
    ctx: EngineContext, monkeypatch: pytest.MonkeyPatch
) -> None:
    spec = _spec(b"{}", worker="fake")
    _pin(ctx, spec, b"{}", monkeypatch)
    with pytest.raises(ModelError) as caught:
        await ctx.models.forecast(_forecast(spec.id, context_bars=4), _values(4), ["close"])
    assert caught.value.code == "models.not_enough_bars"


def test_wording_scan_covers_forecast_strings() -> None:
    from quantora_engine.models.contract import (
        CAVEAT_AGREEMENT,
        CAVEAT_PATHS,
        forbidden_forecast_words,
    )

    for text in (CAVEAT_PATHS, CAVEAT_AGREEMENT, SAMPLE_REDUCED_NOTE):
        assert forbidden_forecast_words(text) == []
