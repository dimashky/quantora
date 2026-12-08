"""Kronos residency, profile sizing, and pressure behaviour from the M0 spikes."""

import asyncio
import os
import time
from dataclasses import replace
from pathlib import Path

import numpy as np
import pytest

from quantora_engine.context import EngineContext
from quantora_engine.models.catalog import CATALOG
from quantora_engine.models.contract import ForecastRequest
from quantora_engine.models.errors import ModelError
from quantora_engine.models.manager import SAMPLE_REDUCED_NOTE
from quantora_engine.models.sizing import (
    BATCH_DEADLINE_S,
    CANCEL_GRACE_S,
    HANDSHAKE_TIMEOUT_S,
    SAMPLE_BATCH,
    UNLOAD_GRACE_S,
)
from quantora_engine.resources.pressure import PressureState
from quantora_engine.resources.profiles import PROFILES
from tests.models.test_manager import _pin, _scenario, _spec, _until

# engine/bench/results/phase3b/spike2_memory.json cell mps-c512-h120-b1
# peak_footprint_bytes 2172291040 (MPS). The CPU peak at that cell is 663914080.
# Catalog peak_mb is the MPS figure.
MEASURED_PEAK_MB = 2072
_ENGINE = Path(__file__).resolve().parents[2] / "quantora_engine"
_SIZING = _ENGINE / "models" / "sizing.py"


def _residency(peak_mb: int) -> int:
    import quantora_engine.models.sizing as sizing

    fn = getattr(sizing, "residency_mb", None)
    assert callable(fn), "residency_mb is missing from sizing.py"
    return int(fn(peak_mb))


def _request(model_id: str, **overrides: object) -> ForecastRequest:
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


def _values() -> np.ndarray:
    return np.zeros((8, 5))


def test_measured_constants_cite_the_spikes() -> None:
    assert CANCEL_GRACE_S == 25
    assert BATCH_DEADLINE_S == 30
    assert UNLOAD_GRACE_S == 2
    assert HANDSHAKE_TIMEOUT_S == 60
    text = _SIZING.read_text(encoding="utf-8")
    assert text.count("# provisional (R8), not measured in 3B") >= 2
    assert "engine/bench/results/phase3b/spike3_contract.json" in text
    assert "g_cost" in text
    assert "19.694" in text
    assert "engine/bench/results/phase3b/spike4b_cancel.json" in text
    assert "2247" in text
    assert "18.188" in text


def test_residency_factor_is_expressed_only_in_sizing() -> None:
    hits: list[str] = []
    for path in sorted(_ENGINE.rglob("*.py")):
        if path.name == "sizing.py":
            continue
        for lineno, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            code = line.split("#", 1)[0]
            if "RESIDENCY_SAFETY" in code or "1.25" in code:
                hits.append(f"{path.relative_to(_ENGINE)}:{lineno}: {code.strip()}")
    assert hits == []
    text = _SIZING.read_text(encoding="utf-8")
    assert "def residency_mb" in text
    assert "RESIDENCY_SAFETY" in text


def test_profiles_keep_ruled_batches_and_default_samples() -> None:
    assert SAMPLE_BATCH == {"economy": 1, "balanced": 1, "performance": 1}
    assert [PROFILES[name].default_samples for name in ("economy", "balanced", "performance")] == [
        10,
        20,
        50,
    ]
    assert [PROFILES[name].sample_batch for name in ("economy", "balanced", "performance")] == [
        1,
        1,
        1,
    ]
    idle = [PROFILES[name].model_idle_unload_s for name in ("economy", "balanced", "performance")]
    assert idle == [0, 120, 600]
    assert PROFILES["economy"].model_slots == 1
    assert PROFILES["economy"].model_budget_mb == 3072


def test_measured_peak_fits_economy() -> None:
    assert CATALOG["kronos-base"].peak_mb == MEASURED_PEAK_MB
    needed = _residency(MEASURED_PEAK_MB)
    assert needed == 2590
    assert needed <= PROFILES["economy"].model_budget_mb


async def test_residency_lease_matches_the_measured_peak_and_unloads(
    ctx: EngineContext, monkeypatch: pytest.MonkeyPatch
) -> None:
    spec = replace(_spec(b"{}", worker="fake"), peak_mb=MEASURED_PEAK_MB)
    _pin(ctx, spec, b"{}", monkeypatch)
    loaded = await ctx.models.load(spec.id, "cpu")
    assert loaded["state"] == "ready"
    assert ctx.rm.snapshot()["model_used_mb"] == _residency(MEASURED_PEAK_MB)
    await ctx.models.unload(spec.id)
    assert ctx.models.status(spec.id)["state"] == "installed"
    assert ctx.rm.snapshot()["model_used_mb"] == 0


async def test_economy_unloads_when_idle_and_keeps_a_queued_second_run(
    ctx: EngineContext, monkeypatch: pytest.MonkeyPatch
) -> None:
    spec = replace(_spec(b"{}", worker="fake"), peak_mb=MEASURED_PEAK_MB)
    _pin(ctx, spec, b"{}", monkeypatch)
    _scenario(ctx, spec.id, '{"delay_s": 0.4}')
    await ctx.models.load(spec.id, "cpu")
    first = asyncio.create_task(
        ctx.models.forecast(_request(spec.id, samples=2), _values(), ["close"])
    )
    await _until(lambda: ctx.models.status(spec.id)["state"] == "running")
    second = asyncio.create_task(
        ctx.models.forecast(_request(spec.id, samples=2), _values(), ["close"])
    )
    await _until(lambda: ctx.rm.snapshot()["waiting"] >= 1)
    pending_while_both = ctx.models.status(spec.id)["pending_runs"]
    await first
    state_after_first = ctx.models.status(spec.id)["state"]
    pid_after_first = ctx.models.worker_pid(spec.id)
    await second
    spawned = (ctx.paths.models / spec.id / "backends.txt").read_text(encoding="utf-8").split()
    assert pending_while_both >= 2
    assert state_after_first in {"ready", "running"}
    assert pid_after_first is not None
    assert spawned == ["cpu"]
    assert ctx.models.status(spec.id)["state"] == "installed"
    assert ctx.rm.snapshot()["model_used_mb"] == 0


async def test_idle_unload_timers_follow_the_profile(
    ctx: EngineContext, monkeypatch: pytest.MonkeyPatch
) -> None:
    scheduled: list[tuple[float, object]] = []

    def later(delay: float, callback: object) -> None:
        scheduled.append((delay, callback))

    monkeypatch.setattr(ctx.models, "_later", later)
    for name, delay in (("economy", 0), ("balanced", 120), ("performance", 600)):
        spec = _spec(b"{}", worker="fake", model_id=f"idle-{name}")
        _pin(ctx, spec, b"{}", monkeypatch)
        await ctx.apply_profile(name)
        scheduled.clear()
        await ctx.models.load(spec.id, "cpu")
        await ctx.models.forecast(_request(spec.id), _values(), ["close"])
        if delay == 0:
            assert scheduled == []
            assert ctx.models.status(spec.id)["state"] == "installed"
        else:
            assert ctx.models.status(spec.id)["state"] == "ready"
            assert scheduled[-1][0] == delay
            scheduled[-1][1]()  # type: ignore[operator]
            await asyncio.sleep(0.05)
            assert ctx.models.status(spec.id)["state"] == "installed"
        assert ctx.rm.snapshot()["model_used_mb"] == 0


async def test_elevated_does_not_note_an_unreduced_batch(
    ctx: EngineContext, monkeypatch: pytest.MonkeyPatch
) -> None:
    spec = _spec(b"{}", worker="fake")
    _pin(ctx, spec, b"{}", monkeypatch)
    calm = await ctx.models.forecast(_request(spec.id, samples=4), _values(), ["close"])
    assert SAMPLE_REDUCED_NOTE not in calm.notes
    ctx.rm.on_pressure(PressureState.ELEVATED)
    result = await ctx.models.forecast(_request(spec.id, samples=4), _values(), ["close"])
    assert SAMPLE_REDUCED_NOTE not in result.notes
    assert all("held for" not in note for note in result.notes)
    lines = (ctx.paths.models / spec.id / "batches.txt").read_text(encoding="utf-8").split()
    assert lines == ["4,1", "4,1"]


async def test_a_reduced_batch_is_noted(
    ctx: EngineContext, monkeypatch: pytest.MonkeyPatch
) -> None:
    spec = _spec(b"{}", worker="fake")
    _pin(ctx, spec, b"{}", monkeypatch)
    ctx.rm.set_profile(replace(PROFILES["economy"], sample_batch=4))
    ctx.rm.on_pressure(PressureState.ELEVATED)
    result = await ctx.models.forecast(_request(spec.id, samples=4), _values(), ["close"])
    assert result.evidence.sample_batches == [2, 2]
    assert SAMPLE_REDUCED_NOTE in result.notes


async def test_critical_queues_a_load_without_a_process(
    ctx: EngineContext, monkeypatch: pytest.MonkeyPatch
) -> None:
    spec = replace(_spec(b"{}", worker="fake"), peak_mb=MEASURED_PEAK_MB)
    _pin(ctx, spec, b"{}", monkeypatch)
    ctx.rm.on_pressure(PressureState.CRITICAL)
    loaded = await ctx.models.load(spec.id, "cpu")
    assert loaded["state"] == "queued"
    assert ctx.models.worker_pid(spec.id) is None
    assert ctx.rm.snapshot()["model_used_mb"] == 0
    ctx.rm.on_pressure(PressureState.NORMAL)


async def test_critical_holds_a_run_at_the_next_batch_boundary(
    ctx: EngineContext, monkeypatch: pytest.MonkeyPatch
) -> None:
    spec = _spec(b"{}", worker="fake")
    _pin(ctx, spec, b"{}", monkeypatch)
    _scenario(ctx, spec.id, '{"delay_s": 0.25}')
    await ctx.models.load(spec.id, "cpu")
    task = asyncio.create_task(
        ctx.models.forecast(_request(spec.id, samples=2), _values(), ["close"])
    )
    await _until(lambda: ctx.models.status(spec.id)["state"] == "running")
    ctx.rm.on_pressure(PressureState.CRITICAL)
    await asyncio.sleep(1.0)
    assert not task.done()
    assert ctx.rm.snapshot()["model_used_mb"] > 0
    ctx.rm.on_pressure(PressureState.NORMAL)
    result = await asyncio.wait_for(task, 2)
    assert any("held for" in note and "memory pressure" in note for note in result.notes)
    assert ctx.rm.snapshot()["model_used_mb"] == 0


async def test_poller_records_the_run_footprint(
    ctx: EngineContext, monkeypatch: pytest.MonkeyPatch
) -> None:
    spec = replace(_spec(b"{}", worker="fake"), peak_mb=MEASURED_PEAK_MB)
    _pin(ctx, spec, b"{}", monkeypatch)
    _scenario(ctx, spec.id, '{"delay_s": 0.6}')
    result = await ctx.models.forecast(_request(spec.id, samples=2), _values(), ["close"])
    assert result.peak_footprint_mb is not None
    assert result.peak_footprint_mb > 0
    assert ctx.models.status(spec.id)["last_peak_mb"] == result.peak_footprint_mb


async def test_shutdown_reaps_a_running_worker_quickly(
    ctx: EngineContext, monkeypatch: pytest.MonkeyPatch
) -> None:
    spec = _spec(b"{}", worker="fake")
    _pin(ctx, spec, b"{}", monkeypatch)
    _scenario(ctx, spec.id, '{"delay_s": 5}')
    await ctx.models.load(spec.id, "cpu")
    task = asyncio.create_task(ctx.models.forecast(_request(spec.id), _values(), ["close"]))
    await _until(lambda: ctx.models.status(spec.id)["state"] == "running")
    pid = ctx.models.worker_pid(spec.id)
    assert pid is not None
    started = time.monotonic()
    ctx.models.kill_all()
    await ctx.models.reap_all()
    assert time.monotonic() - started < 0.2
    with pytest.raises(ProcessLookupError):
        os.kill(pid, 0)
    with pytest.raises(ModelError):
        await task
    assert ctx.rm.snapshot()["model_used_mb"] == 0
