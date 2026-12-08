"""The manager loads a fake worker under a model lease and unloads it on Economy."""

import asyncio
import hashlib
import time

import numpy as np
import pytest

from quantora_engine.context import EngineContext
from quantora_engine.models.catalog import CATALOG, ModelSpec, WeightFile
from quantora_engine.models.contract import ForecastRequest
from quantora_engine.models.errors import ModelError
from quantora_engine.models.install import weight_path
from quantora_engine.models.manager import SAMPLE_REDUCED_NOTE, batch_size, settle_pressure_note
from quantora_engine.resources.manager import HALVED_NOTE, ResourceEstimate
from quantora_engine.resources.pressure import PressureState
from quantora_engine.resources.profiles import PROFILES


def _spec(body: bytes, *, worker: str | None, model_id: str = "fake-model") -> ModelSpec:
    return ModelSpec(
        id=model_id,
        name="Fake",
        family="fake",
        variant="base",
        licence="test",
        outputs="sample_paths",
        channels=("close",),
        uses_volume=True,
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
        worker=worker,
        peak_mb=32,
    )


def _pin(ctx: EngineContext, spec: ModelSpec, body: bytes, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(CATALOG, spec.id, spec)
    path = weight_path(ctx.paths.models, spec, spec.weights[0])
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(body)


async def test_kronos_base_load_says_env_missing_without_environment(
    ctx: EngineContext, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("quantora_engine.models.manager.matching", lambda _path, _weight: True)
    monkeypatch.setattr(
        "quantora_engine.models.registry.environment_ready", lambda _model_id: False
    )
    with pytest.raises(ModelError) as caught:
        await ctx.models.load("kronos-base", "cpu")
    assert caught.value.code == "models.env_missing"
    assert caught.value.status == 409


async def test_load_no_worker(ctx: EngineContext, monkeypatch: pytest.MonkeyPatch) -> None:
    spec = _spec(b"{}", worker=None)
    _pin(ctx, spec, b"{}", monkeypatch)
    with pytest.raises(ModelError) as caught:
        await ctx.models.load(spec.id, "cpu")
    assert caught.value.code == "models.no_worker"


async def test_load_forecast_and_economy_unload(
    ctx: EngineContext, monkeypatch: pytest.MonkeyPatch
) -> None:
    spec = _spec(b"{}", worker="fake")
    _pin(ctx, spec, b"{}", monkeypatch)
    loaded = await ctx.models.load(spec.id, "cpu")
    assert loaded["state"] == "ready"
    assert ctx.rm.snapshot()["model_used_mb"] == 40  # ceil(32 * 1.25)
    result = await ctx.models.forecast(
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
    assert result.requested_id == result.used_id == spec.id
    assert result.values[0, 0, 0] == 7
    assert result.evidence.kind == "model_forecast"
    assert ctx.models.status(spec.id)["state"] == "installed"
    assert ctx.rm.snapshot()["model_used_mb"] == 0


async def test_mps_unsupported_restarts_on_cpu(
    ctx: EngineContext, monkeypatch: pytest.MonkeyPatch
) -> None:
    spec = _spec(b"{}", worker="fake")
    _pin(ctx, spec, b"{}", monkeypatch)
    scenario = ctx.paths.models / spec.id / "scenario.json"
    scenario.write_text('{"mps_unsupported": true}')
    loaded = await ctx.models.load(spec.id, "auto")
    assert loaded["state"] == "ready"
    assert loaded["backend"] == "cpu"
    await ctx.models.unload(spec.id)
    assert ctx.rm.snapshot()["model_used_mb"] == 0


def _request(model_id: str) -> ForecastRequest:
    return ForecastRequest(
        model_id=model_id,
        instrument_id=1,
        tf="1m",
        context_bars=8,
        horizon=3,
        samples=2,
        seed=7,
        backend="cpu",
    )


def _scenario(ctx: EngineContext, model_id: str, payload: str) -> None:
    path = ctx.paths.models / model_id / "scenario.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(payload)


async def _until(predicate, timeout: float = 2) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return
        await asyncio.sleep(0.02)
    raise AssertionError("timed out")


async def test_second_model_queues_while_first_runs(
    ctx: EngineContext, monkeypatch: pytest.MonkeyPatch
) -> None:
    first = _spec(b"{}", worker="fake", model_id="model-a")
    second = _spec(b"{}", worker="fake", model_id="model-b")
    _pin(ctx, first, b"{}", monkeypatch)
    _pin(ctx, second, b"{}", monkeypatch)
    _scenario(ctx, first.id, '{"hang": true}')
    await ctx.models.load(first.id, "cpu")
    running = asyncio.create_task(
        ctx.models.forecast(_request(first.id), np.zeros((8, 5)), ["close"])
    )
    await _until(lambda: ctx.models.status(first.id)["state"] == "running")
    queued = await ctx.models.load(second.id, "cpu")
    assert queued["state"] == "queued"
    ctx.models.request_cancel(first.id)
    with pytest.raises(ModelError):
        await running
    await _until(lambda: ctx.models.status(second.id)["state"] == "ready")
    await ctx.models.unload(second.id)
    assert ctx.rm.snapshot()["model_used_mb"] == 0


async def test_a_second_forecast_waits_until_the_first_releases_the_lane(
    ctx: EngineContext, monkeypatch: pytest.MonkeyPatch
) -> None:
    first = _spec(b"{}", worker="fake", model_id="lane-a")
    second = _spec(b"{}", worker="fake", model_id="lane-b")
    _pin(ctx, first, b"{}", monkeypatch)
    _pin(ctx, second, b"{}", monkeypatch)
    _scenario(ctx, first.id, '{"delay_s": 0.4}')
    await ctx.models.load(first.id, "cpu")
    await ctx.models.load(second.id, "cpu")
    running = asyncio.create_task(
        ctx.models.forecast(_request(first.id), np.zeros((8, 5)), ["close"])
    )
    await _until(lambda: ctx.models.status(first.id)["state"] == "running")
    started = time.perf_counter()
    await ctx.models.forecast(_request(second.id), np.zeros((8, 5)), ["close"])
    waited = time.perf_counter() - started
    await running
    assert waited >= 0.2
    await ctx.models.unload(first.id)
    await ctx.models.unload(second.id)


async def test_balanced_idle_timer_keeps_then_unloads(
    ctx: EngineContext, monkeypatch: pytest.MonkeyPatch
) -> None:
    spec = _spec(b"{}", worker="fake")
    _pin(ctx, spec, b"{}", monkeypatch)
    ctx.rm.set_profile(PROFILES["balanced"])
    scheduled: list[tuple[float, object]] = []

    def later(delay: float, callback: object) -> None:
        scheduled.append((delay, callback))

    monkeypatch.setattr(ctx.models, "_later", later)
    await ctx.models.load(spec.id, "cpu")
    await ctx.models.forecast(_request(spec.id), np.zeros((8, 5)), ["close"])
    assert ctx.models.status(spec.id)["state"] == "ready"
    assert scheduled[-1][0] == 120
    scheduled[-1][1]()
    await asyncio.sleep(0.05)
    assert ctx.models.status(spec.id)["state"] == "installed"
    assert ctx.rm.snapshot()["model_used_mb"] == 0


async def test_profile_change_unloads_lru_idle_model(
    ctx: EngineContext, monkeypatch: pytest.MonkeyPatch
) -> None:
    names = ("model-a", "model-b", "model-c")
    specs = [_spec(b"{}", worker="fake", model_id=name) for name in names]
    for spec in specs:
        _pin(ctx, spec, b"{}", monkeypatch)
    await ctx.apply_profile("performance")
    for spec in specs:
        await ctx.models.load(spec.id, "cpu")
    await ctx.apply_profile("balanced")
    assert ctx.models.status("model-a")["state"] == "installed"
    assert ctx.models.status("model-b")["state"] == "ready"
    assert ctx.models.status("model-c")["state"] == "ready"
    await ctx.models.unload("model-b")
    await ctx.models.unload("model-c")
    assert ctx.rm.snapshot()["model_used_mb"] == 0


async def test_crash_fails_the_waiting_run_without_retry(
    ctx: EngineContext, monkeypatch: pytest.MonkeyPatch
) -> None:
    spec = _spec(b"{}", worker="fake")
    _pin(ctx, spec, b"{}", monkeypatch)
    _scenario(ctx, spec.id, '{"crash_at_batch": 0}')
    await ctx.models.load(spec.id, "cpu")
    first = asyncio.create_task(ctx.models.forecast(_request(spec.id), np.zeros((8, 5)), ["close"]))
    second = asyncio.create_task(
        ctx.models.forecast(_request(spec.id), np.zeros((8, 5)), ["close"])
    )
    with pytest.raises(ModelError) as one:
        await first
    with pytest.raises(ModelError) as two:
        await second
    assert one.value.code == two.value.code
    assert ctx.models.status(spec.id)["state"] == "failed"
    assert ctx.rm.snapshot()["model_used_mb"] == 0


async def test_cancel_grace_kills_a_worker_that_ignores_cancel(
    ctx: EngineContext, monkeypatch: pytest.MonkeyPatch
) -> None:
    spec = _spec(b"{}", worker="fake")
    _pin(ctx, spec, b"{}", monkeypatch)
    _scenario(ctx, spec.id, '{"hang": true, "ignore_cancel": true}')
    ctx.models.cancel_grace = 0.2
    await ctx.models.load(spec.id, "cpu")
    task = asyncio.create_task(ctx.models.forecast(_request(spec.id), np.zeros((8, 5)), ["close"]))
    await _until(lambda: ctx.models.status(spec.id)["state"] == "running")
    ctx.models.request_cancel(spec.id)
    with pytest.raises(ModelError):
        await asyncio.wait_for(task, 2)
    assert ctx.models.status(spec.id)["state"] == "installed"
    assert ctx.rm.snapshot()["model_used_mb"] == 0


async def test_stop_kills_a_running_worker_within_budget(
    ctx: EngineContext, monkeypatch: pytest.MonkeyPatch
) -> None:
    spec = _spec(b"{}", worker="fake")
    _pin(ctx, spec, b"{}", monkeypatch)
    _scenario(ctx, spec.id, '{"hang": true}')
    await ctx.models.load(spec.id, "cpu")
    task = asyncio.create_task(ctx.models.forecast(_request(spec.id), np.zeros((8, 5)), ["close"]))
    await _until(lambda: ctx.models.status(spec.id)["state"] == "running")
    started = time.monotonic()
    ctx.models.kill_all()
    await ctx.models.reap_all()
    assert time.monotonic() - started < 4
    assert ctx.rm.snapshot()["model_used_mb"] == 0
    with pytest.raises(ModelError):
        await task


async def test_model_state_event_on_load(
    ctx: EngineContext, monkeypatch: pytest.MonkeyPatch
) -> None:
    spec = _spec(b"{}", worker="fake")
    _pin(ctx, spec, b"{}", monkeypatch)
    queue = ctx.bus.subscribe()
    try:
        await ctx.models.load(spec.id, "cpu")
        states = []
        while not queue.empty():
            event = queue.get_nowait()
            if event and event["type"] == "model.state":
                states.append(event["data"]["state"])
                assert set(event["data"]) >= {
                    "id",
                    "state",
                    "backend",
                    "pending_runs",
                    "idle_unload_at",
                    "error",
                    "revision",
                }
        assert "loading" in states and "ready" in states
    finally:
        ctx.bus.unsubscribe(queue)
        await ctx.models.unload(spec.id)


async def test_pressure_note_only_when_a_batch_was_reduced(ctx: EngineContext) -> None:
    seen: dict[str, object] = {}

    async def handler(task, _params: dict[str, object]) -> None:
        requested = 10
        size = batch_size(ctx.rm.profile, task.lease, requested)
        settle_pressure_note(task, reduced=size < requested)
        seen["size"] = size
        seen["notes"] = list(task._run.notes)

    ctx.queue.register("model_note_probe", handler)
    ctx.rm.on_pressure(PressureState.NORMAL)
    full = ctx.queue.submit(
        "model_note_probe", {}, "background", ResourceEstimate(8, "io", "background")
    )
    await _until(lambda: ctx.queue.get(full).state.value == "completed")
    assert seen["size"] == 10
    assert SAMPLE_REDUCED_NOTE not in seen["notes"]
    assert HALVED_NOTE not in seen["notes"]

    ctx.rm.on_pressure(PressureState.ELEVATED)
    reduced = ctx.queue.submit(
        "model_note_probe", {}, "background", ResourceEstimate(8, "io", "background")
    )
    await _until(lambda: ctx.queue.get(reduced).state.value == "completed")
    assert seen["size"] == 5
    assert seen["notes"] == [SAMPLE_REDUCED_NOTE]
