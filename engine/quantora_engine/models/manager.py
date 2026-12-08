"""When a model is loaded, run, and unloaded. One residency lease per worker."""

from __future__ import annotations

import asyncio
import contextlib
import json
import os
import secrets
import shutil
import time
import uuid
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal, cast

import numpy as np
from quantora_protocol.arrays import write_array
from quantora_protocol.messages import (
    Batch,
    Cancel,
    Cancelled,
    Done,
    ErrorMsg,
    ForecastCmd,
    ForecastParams,
    Init,
    Unload,
)

from quantora_engine.hardware.footprint import phys_footprint
from quantora_engine.models.catalog import ModelSpec, get_spec
from quantora_engine.models.contract import (
    CAVEAT_AGREEMENT,
    CAVEAT_PATHS,
    CAVEAT_QUANTILES,
    QUANTILE_SAMPLES_NOTE,
    ForecastEvidence,
    ForecastRequest,
    check_request_limits,
    context_hash,
    count_output_problems,
    resolve_quantile_levels,
)
from quantora_engine.models.errors import ModelError
from quantora_engine.models.inputs import ModelInput, build_model_input
from quantora_engine.models.install import INSTALL_TASK, matching, weight_path
from quantora_engine.models.registry import missing_parts, require_environment, worker_command
from quantora_engine.models.sink import ForecastSink, MemorySink
from quantora_engine.models.sizing import (
    BATCH_DEADLINE_S,
    CANCEL_GRACE_S,
    HANDSHAKE_TIMEOUT_S,
    UNLOAD_GRACE_S,
    residency_mb,
)
from quantora_engine.models.task import FORECAST_ESTIMATE
from quantora_engine.models.worker import WorkerFailure, WorkerProcess, load_worker_array
from quantora_engine.resources.manager import HALVED_NOTE, Lease, ResourceEstimate
from quantora_engine.resources.pressure import PressureState

if TYPE_CHECKING:
    from quantora_engine.context import EngineContext

_RETRYABLE = {"mps_unsupported_op", "mps_oom"}
SAMPLE_REDUCED_NOTE = "sample batches reduced under memory pressure"
_CANCEL_NOTE = "The model was stopped to cancel. The next run reloads it."
_NOT_READY = "The model did not become ready in time."
_STOPPED = "The model stopped answering."
_CANCELLED = "The forecast was cancelled."
_UNLOADED = "The forecast was stopped because the model was unloaded."
_FOOTPRINT_POLL_S = 0.25


def _megabytes(nbytes: int) -> int:
    return max(0, round(nbytes / (1024 * 1024)))


def batch_size(profile: Any, lease: Any, requested: int) -> int:
    """Sample rows for one batch, following the lease the way a scan follows batch_rows."""
    rows = int(lease.batch_rows)
    width = int(profile.batch_rows)
    return max(1, requested * rows // max(1, width))


def settle_pressure_note(task: Any, *, reduced: bool) -> None:
    """Drop the generic halved note unless a batch really ran smaller, then say so."""
    task.drop_note(HALVED_NOTE)
    if reduced:
        task.note(SAMPLE_REDUCED_NOTE)


def sweep_run_dirs(root: Path) -> None:
    """Remove forecast directories left under tmp/models. The worker home stays."""
    if not root.is_dir():
        return
    for child in root.iterdir():
        if child.name == "home" or not child.is_dir():
            continue
        shutil.rmtree(child, ignore_errors=True)


def prepare_input(request: ForecastRequest, values: np.ndarray) -> ModelInput:
    """Build the arrays the worker sees from the arrays the caller supplied."""
    rows = int(values.shape[0])
    ts = np.arange(rows, dtype=np.int64)
    flags = np.zeros(rows, dtype=np.uint8)
    as_of = int(ts[-1]) if rows else 0
    if request.as_of is not None:
        as_of = int(request.as_of)
    future = np.arange(1, request.horizon + 1, dtype=np.int64) + as_of
    built = build_model_input(
        ts,
        values,
        flags,
        as_of=as_of,
        context_bars=request.context_bars,
        future_ts=future,
        volume_mode=request.volume,
    )
    return replace(built, volume_scope=_scope(request.source), source=request.source or "")


def _write_run(run_dir: Path, built: ModelInput) -> dict[str, str]:
    run_dir.mkdir(parents=True, exist_ok=True)
    os.chmod(run_dir, 0o700)
    write_array(run_dir / "context.arrow", np.ascontiguousarray(built.ohlcv, dtype=np.float64))
    write_array(
        run_dir / "timestamps.arrow", np.ascontiguousarray(built.ts_context, dtype=np.int64)
    )
    write_array(run_dir / "future.arrow", np.ascontiguousarray(built.ts_future, dtype=np.int64))
    files = {
        "context": "context.arrow",
        "timestamps": "timestamps.arrow",
        "future": "future.arrow",
    }
    if built.turnover is not None:
        write_array(
            run_dir / "turnover.arrow", np.ascontiguousarray(built.turnover, dtype=np.float64)
        )
        files["turnover"] = "turnover.arrow"
    return files


def _stack(run_dir: Path, batches: list[Batch], expected: int) -> np.ndarray:
    ordered = sorted(batches, key=lambda item: (item.first_sample, item.index))
    if not ordered:
        loaded = np.zeros((0, 1, 1), dtype=np.float64)
    else:
        loaded = np.concatenate([load_worker_array(run_dir, item.file) for item in ordered], axis=0)
    if int(loaded.shape[0]) != expected:
        raise ModelError(
            "models.bad_output",
            f"The model returned {int(loaded.shape[0])} rows instead of {expected}.",
            "The run was discarded.",
            status=422,
        )
    return loaded


def _without_volume(spec: ModelSpec, request: ForecastRequest) -> ForecastRequest:
    if spec.uses_volume or request.volume == "omit":
        return request
    return request.model_copy(update={"volume": "omit"})


def _drop_volume(spec: ModelSpec, built: ModelInput) -> ModelInput:
    """A close-only model never receives a volume column or a turnover series."""
    if spec.uses_volume:
        return built
    width = int(built.ohlcv.shape[1]) if built.ohlcv.ndim == 2 else 0
    if not built.volume_used and width < 5 and built.turnover is None:
        return built
    values = built.ohlcv[:, :4] if width >= 5 else built.ohlcv
    return replace(
        built,
        ohlcv=np.ascontiguousarray(values, dtype=np.float64),
        volume_used=False,
        turnover=None,
        turnover_kind="none",
        volume_reason="This model reads the close only, so volume was left out.",
        context_hash=context_hash(values),
    )


def _scope(source: str | None) -> Literal["single_venue", "consolidated", "unknown"]:
    if source == "binance":
        return "single_venue"
    if source == "alpaca":
        return "consolidated"
    return "unknown"


def _as_scope(value: str) -> Literal["single_venue", "consolidated", "unknown"]:
    if value in {"single_venue", "consolidated", "unknown"}:
        return cast(Literal["single_venue", "consolidated", "unknown"], value)
    return "unknown"


class _CpuRetry(Exception):
    def __init__(self, samples: int, code: str) -> None:
        super().__init__(code)
        self.samples = samples
        self.code = code


@dataclass
class _Slot:
    state: str = "not_installed"
    worker: WorkerProcess | None = None
    lease_cm: Any = None
    backend: str | None = None
    backend_requested: str = "cpu"
    error: dict[str, str | None] | None = None
    fallback: dict[str, str | int] | None = None
    weights_dir: Path | None = None
    pending_runs: int = 0
    last_used: float = 0.0
    idle_handle: asyncio.TimerHandle | None = None
    idle_at: int | None = None
    cancel_event: asyncio.Event | None = None
    abandoned: bool = False
    versions: dict[str, str] = field(default_factory=dict)
    device: str = ""
    load_ms: int | None = None


@dataclass
class ForecastResult:
    run_id: str
    requested_id: str
    used_id: str
    evidence: ForecastEvidence
    values: np.ndarray
    notes: list[str] = field(default_factory=list)
    timings: dict[str, Any] = field(default_factory=dict)
    peak_footprint_mb: int | None = None
    channels: list[str] = field(default_factory=list)
    ts_future: np.ndarray | None = None
    request: dict[str, Any] = field(default_factory=dict)
    distribution: str = "sample_paths"
    resources: dict[str, Any] = field(default_factory=dict)
    revision: str | None = None
    weights_sha256: str | None = None
    code_commit: str | None = None
    model_name: str = ""
    backend_requested: str = "auto"
    backend_used: str = "cpu"
    evaluation_id: str | None = None
    origin_index: int | None = None


class ModelManager:
    def __init__(self, ectx: EngineContext) -> None:
        self._ectx = ectx
        self._slots: dict[str, _Slot] = {}
        self._queued: list[str] = []
        self._cpu_sticky: set[str] = set()
        self._inputs: dict[str, tuple[np.ndarray, list[str]]] = {}
        self._lane = asyncio.Lock()
        self._pumping = False
        self.sink: ForecastSink = MemorySink()
        self.cancel_grace = CANCEL_GRACE_S
        self.handshake_timeout = HANDSHAKE_TIMEOUT_S
        self.unload_grace = UNLOAD_GRACE_S
        self.batch_deadline = BATCH_DEADLINE_S

    def stash(self, key: str, values: np.ndarray, channels: list[str]) -> None:
        self._inputs[key] = (values, list(channels))

    def pop_input(self, key: str) -> tuple[np.ndarray, list[str]]:
        try:
            return self._inputs.pop(key)
        except KeyError as exc:
            raise ModelError(
                "models.load_failed",
                "This forecast does not continue after it stops.",
                "Run the request again.",
                status=409,
            ) from exc

    def status(self, model_id: str) -> dict[str, object]:
        spec = get_spec(model_id)
        slot = self._slots.get(model_id)
        missing = missing_parts(self._ectx.paths.models, spec)
        installed = "weights" not in missing
        row = self._ectx.app_db.execute(
            "SELECT revision, bytes FROM model_installs WHERE model_id = ?",
            (model_id,),
        )
        stats = self._ectx.app_db.execute(
            "SELECT backend, last_load_ms, last_peak_mb, last_used_at, last_error "
            "FROM model_backend_stats WHERE model_id = ? "
            "ORDER BY COALESCE(last_used_at, 0) DESC",
            (model_id,),
        )
        chosen = None
        if slot is not None and slot.backend is not None:
            chosen = next((item for item in stats if item["backend"] == slot.backend), None)
        if chosen is None and stats:
            chosen = stats[0]
        if slot is None or slot.state == "not_installed":
            state = "installed" if installed else "not_installed"
        else:
            state = slot.state
        error: object = None if slot is None else slot.error
        if error is None and chosen is not None and chosen["last_error"]:
            error = json.loads(str(chosen["last_error"]))
        task_id = None
        for record in self._ectx.queue.active(INSTALL_TASK):
            if record.params.get("model_id") == model_id:
                task_id = record.id
                break
        return {
            "id": spec.id,
            "name": spec.name,
            "family": spec.family,
            "variant": spec.variant,
            "licence": spec.licence,
            "revision": str(row[0]["revision"]) if row else spec.weights[0].revision,
            "state": state,
            "installed": installed,
            "environment_ready": "environment" not in missing,
            "missing": missing,
            "bytes": int(row[0]["bytes"]) if row else 0,
            "outputs": spec.outputs,
            "channels": list(spec.channels),
            "uses_volume": spec.uses_volume,
            "max_context": spec.max_context,
            "max_horizon": spec.max_horizon,
            "backend": None if slot is None else slot.backend,
            "backend_requested": None if slot is None else slot.backend_requested,
            "pending_runs": 0 if slot is None else slot.pending_runs,
            "last_used_at": None if chosen is None else chosen["last_used_at"],
            "last_peak_mb": None if chosen is None else chosen["last_peak_mb"],
            "last_load_ms": None if chosen is None else chosen["last_load_ms"],
            "idle_unload_s": int(self._ectx.rm.profile.model_idle_unload_s),
            "error": error,
            "install_task_id": task_id,
        }

    def pool(self) -> dict[str, object]:
        snap = self._ectx.rm.snapshot()
        resident = sum(1 for slot in self._slots.values() if slot.worker is not None)
        return {
            "slots": snap["model_slots"],
            "resident": resident,
            "used_mb": snap["model_used_mb"],
            "budget_mb": snap["model_budget_mb"],
        }

    def kill_all(self) -> None:
        for slot in self._slots.values():
            if slot.worker is not None:
                slot.worker.kill()

    async def reap_all(self) -> None:
        for slot in self._slots.values():
            self._disarm(slot)
            if slot.worker is not None:
                await slot.worker.reap()
                slot.worker = None
            await self._release(slot)
            if slot.state not in {"not_installed", "failed"}:
                slot.state = "installed"

    def request_cancel(self, model_id: str) -> None:
        slot = self._slots.get(model_id)
        if slot is not None and slot.cancel_event is not None:
            slot.cancel_event.set()

    def worker_pid(self, model_id: str) -> int | None:
        """Pid of the model process, or None when it is not running."""
        slot = self._slots.get(model_id)
        if slot is None or slot.worker is None:
            return None
        return slot.worker.pid

    async def on_profile(self, profile: Any) -> None:
        """Drop idle models that no longer fit, and restart idle timers. Never mid-run."""
        if profile.model_idle_unload_s == 0:
            for model_id in self._idle_ids():
                await self.unload(model_id)
        else:
            while len(self._residents()) > self._slot_cap():
                victim = self._lru_idle()
                if victim is None:
                    break
                await self.unload(victim)
            for model_id in self._idle_ids():
                self._arm(model_id, profile.model_idle_unload_s)
        self._schedule_pump()

    async def on_pressure(self, state: PressureState) -> None:
        """Unload idle models under pressure, and start queued loads once it eases."""
        if state in {PressureState.ELEVATED, PressureState.CRITICAL}:
            for model_id in list(self._idle_ids()):
                await self.unload(model_id)
        if state is not PressureState.CRITICAL:
            self._schedule_pump()

    async def load(self, model_id: str, backend: str = "auto") -> dict[str, object]:
        spec = get_spec(model_id)
        worker_command(spec)
        if not await asyncio.to_thread(self._files_ready, spec):
            raise ModelError(
                "models.not_installed",
                f"{spec.name} is not installed.",
                "Install it from the model list, or place the pinned files and install again.",
                status=409,
            )
        require_environment(spec)
        slot = self._slots.setdefault(model_id, _Slot())
        if slot.state == "failed":
            slot.error = None
            slot.state = "installed"
        if slot.worker is not None and slot.state in {"loading", "ready", "running"}:
            if backend == "cpu" and slot.backend == "mps" and slot.state == "ready":
                await self._spawn(spec, slot, "cpu")
            return self.status(model_id)
        attempt = "cpu" if backend == "cpu" or model_id in self._cpu_sticky else "mps"
        slot.backend_requested = attempt
        if not await self._make_room(spec):
            self._mark(model_id, "queued")
            if model_id not in self._queued:
                self._queued.append(model_id)
            return self.status(model_id)
        await self._start(spec, slot, attempt)
        return self.status(model_id)

    async def unload(self, model_id: str, *, force: bool = False) -> dict[str, object]:
        get_spec(model_id)
        slot = self._slots.get(model_id)
        if slot is None or slot.worker is None:
            if slot is not None and slot.state == "queued":
                self._queued = [item for item in self._queued if item != model_id]
                self._mark(model_id, "installed")
            return self.status(model_id)
        if slot.state == "running" and not force:
            raise ModelError(
                "models.busy",
                "This model is running a forecast.",
                "Wait for it to finish, or unload with force.",
                status=409,
            )
        self._disarm(slot)
        if force:
            slot.abandoned = True
        self._mark(model_id, "unloading")
        if force:
            slot.worker.kill()
        else:
            try:
                await asyncio.wait_for(slot.worker.exchange(Unload()), self.unload_grace)
            except (TimeoutError, WorkerFailure):
                slot.worker.kill()
        await slot.worker.reap()
        slot.worker = None
        await self._release(slot)
        self._mark(model_id, "installed")
        self._schedule_pump()
        return self.status(model_id)

    async def forecast(
        self,
        request: ForecastRequest,
        values: np.ndarray,
        channels: list[str],
        *,
        run_lease: Lease | None = None,
    ) -> ForecastResult:
        spec = get_spec(request.model_id)
        request = _without_volume(spec, request)
        built = await asyncio.to_thread(prepare_input, request, values)
        return await self.forecast_input(request, built, channels, run_lease=run_lease)

    async def forecast_input(
        self,
        request: ForecastRequest,
        built: ModelInput,
        channels: list[str],
        *,
        run_lease: Lease | None = None,
    ) -> ForecastResult:
        spec = get_spec(request.model_id)
        request = _without_volume(spec, request)
        built = _drop_volume(spec, built)
        samples = request.samples or self._ectx.rm.profile.default_samples
        check_request_limits(
            request.context_bars,
            request.horizon,
            samples,
            spec.max_context,
            spec.max_horizon,
            min_context=spec.min_context,
        )
        levels = (
            resolve_quantile_levels(spec.quantile_levels, request.quantiles)
            if spec.outputs == "quantiles"
            else None
        )
        slot = self._slots.setdefault(request.model_id, _Slot())
        if slot.state == "failed" and slot.error is not None:
            raise ModelError(
                str(slot.error["code"]),
                str(slot.error["message"]),
                slot.error["hint"],
                status=409,
            )
        # Count the run before it waits for the lane, so Economy does not unload
        # between two requests that were both already submitted.
        slot.pending_runs += 1
        self._disarm(slot)
        try:
            if run_lease is None:
                async with self._ectx.rm.lease(FORECAST_ESTIMATE) as lease:
                    return await self._forecast(request, built, channels, samples, lease, levels)
            return await self._forecast(request, built, channels, samples, run_lease, levels)
        finally:
            slot.pending_runs = max(0, slot.pending_runs - 1)
            if slot.pending_runs == 0 and slot.state == "ready":
                await self._after_run(request.model_id)

    async def _forecast(
        self,
        request: ForecastRequest,
        built: ModelInput,
        channels: list[str],
        samples: int,
        lease: Lease,
        levels: list[float] | None = None,
    ) -> ForecastResult:
        slot = self._slots.setdefault(request.model_id, _Slot())
        if slot.state == "failed" and slot.error is not None:
            raise ModelError(
                str(slot.error["code"]),
                str(slot.error["message"]),
                slot.error["hint"],
                status=409,
            )
        run_dir = self._ectx.paths.model_tmp / uuid.uuid4().hex
        try:
            async with self._lane:
                if slot.state == "failed" and slot.error is not None:
                    raise ModelError(
                        str(slot.error["code"]),
                        str(slot.error["message"]),
                        slot.error["hint"],
                        status=409,
                    )
                cold = slot.worker is None or (request.backend == "cpu" and slot.backend == "mps")
                if cold:
                    await self.load(request.model_id, request.backend)
                if slot.worker is None or slot.weights_dir is None:
                    raise ModelError(
                        "models.load_failed",
                        "The model did not become ready.",
                        "Try loading it again.",
                        status=409,
                    )
                files = await asyncio.to_thread(_write_run, run_dir, built)
                self._mark(request.model_id, "running")
                slot.cancel_event = asyncio.Event()
                slot.last_used = time.monotonic()
                try:
                    result = await self._draw(
                        request, slot, samples, channels, lease, built, run_dir, files, cold, levels
                    )
                except WorkerFailure as exc:
                    if slot.abandoned:
                        raise ModelError(
                            "models.cancelled",
                            _UNLOADED,
                            "Load the model again to run.",
                            status=409,
                        ) from exc
                    await self._fail(request.model_id, exc)
                    raise ModelError(
                        exc.code, exc.message, "The run was discarded.", status=409
                    ) from exc
                self._remember(
                    request.model_id,
                    result.evidence.backend_used,
                    ran=True,
                    peak_mb=result.peak_footprint_mb,
                )
                return result
        finally:
            shutil.rmtree(run_dir, ignore_errors=True)
            if slot.state == "running" and not slot.abandoned:
                self._mark(request.model_id, "ready")

    def _later(self, delay: float, callback: Any) -> asyncio.TimerHandle | None:
        return asyncio.get_running_loop().call_later(delay, callback)

    async def _draw(
        self,
        request: ForecastRequest,
        slot: _Slot,
        samples: int,
        channels: list[str],
        lease: Lease,
        built: ModelInput,
        run_dir: Path,
        files: dict[str, str],
        cold: bool,
        levels: list[float] | None = None,
    ) -> ForecastResult:
        assert slot.worker is not None and slot.weights_dir is not None
        peaks: list[int] = []
        stop = asyncio.Event()
        poller = asyncio.create_task(self._sample_footprint(slot, stop, peaks))
        result: ForecastResult | None = None
        try:
            result = await self._draw_forecast(
                request, slot, samples, channels, lease, built, run_dir, files, cold, levels
            )
            return result
        finally:
            stop.set()
            poller.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await poller
            if result is not None and peaks:
                result.peak_footprint_mb = _megabytes(max(peaks))

    async def _draw_forecast(
        self,
        request: ForecastRequest,
        slot: _Slot,
        samples: int,
        channels: list[str],
        lease: Lease,
        built: ModelInput,
        run_dir: Path,
        files: dict[str, str],
        cold: bool,
        levels: list[float] | None = None,
    ) -> ForecastResult:
        assert slot.worker is not None and slot.weights_dir is not None
        spec = get_spec(request.model_id)
        profile = self._ectx.rm.profile
        full = min(int(request.sample_batch or profile.sample_batch), int(profile.sample_batch))
        seed = request.seed if request.seed is not None else secrets.randbits(31)
        run_id = run_dir.name
        retried = False
        batches: list[Batch] = []
        started = time.perf_counter()
        while True:
            sized = batch_size(profile, lease, full)
            await slot.worker.send(
                ForecastCmd(
                    run_id=run_id,
                    out_dir=str(run_dir),
                    files=files,
                    params=ForecastParams(
                        horizon=request.horizon,
                        samples=samples,
                        sample_batch=sized,
                        seed=seed,
                        sampling=request.sampling.model_dump(),
                        channels=channels,
                        quantiles=levels if levels is not None else request.quantiles,
                        tz=built.tz,
                    ),
                )
            )
            batches = []
            try:
                while True:
                    if batches:
                        await self._hold(lease)
                    message = await self._next(slot, run_id)
                    if isinstance(message, Batch) and message.run_id == run_id:
                        batches.append(message)
                        continue
                    if isinstance(message, Done):
                        break
                    if isinstance(message, Cancelled):
                        raise ModelError(
                            "models.cancelled",
                            _CANCELLED,
                            "Run the request again if you still want it.",
                            status=409,
                        )
                    if isinstance(message, ErrorMsg):
                        if (
                            not retried
                            and message.retryable_on_cpu
                            and message.code in _RETRYABLE
                            and slot.backend == "mps"
                        ):
                            raise _CpuRetry(sum(item.count for item in batches), message.code)
                        code = (
                            "models.bad_output"
                            if message.code == "bad_output"
                            else "models.worker_crashed"
                        )
                        raise ModelError(
                            code, message.message, "The run was discarded.", status=422
                        )
                    raise ModelError(
                        "models.worker_protocol",
                        "The model sent a message this run cannot use.",
                        "Run the request again.",
                        status=409,
                    )
            except _CpuRetry as retry:
                retried = True
                self._cpu_sticky.add(spec.id)
                slot.fallback = {
                    "from": "mps",
                    "to": "cpu",
                    "reason_code": retry.code,
                    "after_samples": retry.samples,
                }
                await self._spawn(spec, slot, "cpu")
                assert slot.worker is not None
                continue
            break
        expected = samples if levels is None else len(levels)
        loaded = await asyncio.to_thread(_stack, run_dir, batches, expected)
        invalid, negative = count_output_problems(loaded, channels)
        reduced = sized < full and any(item.count < full for item in batches)
        notes = [note for note in lease.notes if note != HALVED_NOTE]
        if reduced and SAMPLE_REDUCED_NOTE not in notes:
            notes.append(SAMPLE_REDUCED_NOTE)
        source = built.source or request.source or "primary"
        evidence = ForecastEvidence(
            engine_version="0.1.0",
            instrument_id=request.instrument_id,
            timeframe=request.tf,
            source=source,
            adjust=request.adjust,
            sessions=request.sessions,
            volume_scope=_as_scope(built.volume_scope),
            context_bars=int(built.ts_context.shape[0]),
            context_hash=built.context_hash,
            flagged_counts=dict(built.flagged_counts),
            volume_used=built.volume_used,
            volume_reason=built.volume_reason,
            missing_volume_bars=built.missing_volume_bars,
            caveats=(
                [CAVEAT_QUANTILES, QUANTILE_SAMPLES_NOTE, CAVEAT_AGREEMENT]
                if levels is not None
                else [CAVEAT_PATHS, CAVEAT_AGREEMENT]
            ),
            ohlc_invalid_outputs=invalid,
            negative_volume_outputs=negative,
            requested_id=request.model_id,
            used_id=request.model_id,
            backend_used=slot.backend or "cpu",
            seed=seed,
            fallback=slot.fallback,
            tz=built.tz,
            turnover_kind=built.turnover_kind,
            versions=dict(slot.versions),
            device=slot.device,
            sample_batches=[item.count for item in batches],
            first_bar_ts=built.first_ts,
            last_bar_ts=built.last_ts,
            weights_revisions={weight.repo_id: weight.revision for weight in spec.weights},
            code_commit=spec.code_commit,
            quantile_levels=None if levels is None else list(levels),
        )
        timings: dict[str, Any] = {
            "load_ms": None if not cold else slot.load_ms,
            "forecast_ms": (time.perf_counter() - started) * 1000,
            "per_batch_ms": [float(item.ms) for item in batches],
        }
        resolved = request.model_dump()
        resolved["samples"] = samples
        resolved["seed"] = seed
        resolved["source"] = source
        resolved["as_of"] = built.last_ts
        if levels is not None:
            resolved["quantiles"] = list(levels)
            if QUANTILE_SAMPLES_NOTE not in notes:
                notes.append(QUANTILE_SAMPLES_NOTE)
        weight = next((item for item in spec.weights if item.path == "model.safetensors"), None)
        return ForecastResult(
            run_id,
            request.model_id,
            request.model_id,
            evidence,
            loaded,
            notes,
            timings,
            None,
            channels=list(channels),
            ts_future=np.ascontiguousarray(built.ts_future, dtype=np.int64),
            request=resolved,
            distribution=spec.outputs,
            resources={"peak_footprint_mb": None, "notes": list(notes)},
            revision=None if weight is None else weight.revision,
            weights_sha256=None if weight is None else weight.sha256,
            code_commit=spec.code_commit,
            model_name=spec.name,
            backend_requested=request.backend,
            backend_used=slot.backend or "cpu",
        )

    async def _sample_footprint(self, slot: _Slot, stop: asyncio.Event, peaks: list[int]) -> None:
        """Sample the worker's phys_footprint every 250 ms for the life of the run."""
        while not stop.is_set():
            worker = slot.worker
            pid = None if worker is None else worker.pid
            if pid is not None:
                footprint = await asyncio.to_thread(phys_footprint, pid)
                if footprint is not None:
                    peaks.append(footprint)
            try:
                await asyncio.wait_for(stop.wait(), _FOOTPRINT_POLL_S)
            except TimeoutError:
                continue

    async def _hold(self, lease: Lease) -> None:
        if lease.should_yield():
            await lease.wait_resume()

    async def _next(self, slot: _Slot, run_id: str) -> object:
        assert slot.worker is not None and slot.cancel_event is not None
        worker = slot.worker
        read_task = asyncio.create_task(worker.read_message())
        cancel_task = asyncio.create_task(slot.cancel_event.wait())
        try:
            done, _pending = await asyncio.wait(
                {read_task, cancel_task},
                timeout=self.batch_deadline,
                return_when=asyncio.FIRST_COMPLETED,
            )
        except Exception:
            read_task.cancel()
            cancel_task.cancel()
            raise
        if not done:
            read_task.cancel()
            cancel_task.cancel()
            await self._fail(
                _model_id(self._slots, slot),
                WorkerFailure(_STOPPED, code="models.worker_timeout"),
            )
            raise ModelError(
                "models.worker_timeout", _STOPPED, "Run the request again.", status=409
            )
        if read_task in done:
            cancel_task.cancel()
            return read_task.result()
        cancel_task.cancel()
        await worker.send(Cancel(run_id=run_id))
        try:
            return await asyncio.wait_for(read_task, self.cancel_grace)
        except TimeoutError:
            read_task.cancel()
            await self._stopped_to_cancel(slot)
            raise ModelError(
                "models.worker_timeout", _CANCEL_NOTE, "Run the request again.", status=409
            ) from None

    async def _stopped_to_cancel(self, slot: _Slot) -> None:
        model_id = _model_id(self._slots, slot)
        if slot.worker is not None:
            slot.worker.kill()
            await slot.worker.reap()
            slot.worker = None
        await self._release(slot)
        slot.error = {"code": "models.worker_timeout", "message": _CANCEL_NOTE, "hint": None}
        self._mark(model_id, "installed")

    async def _after_run(self, model_id: str) -> None:
        delay = self._ectx.rm.profile.model_idle_unload_s
        slot = self._slots[model_id]
        if slot.pending_runs or slot.state != "ready":
            return
        if delay == 0:
            await self.unload(model_id)
            return
        self._arm(model_id, delay)

    def _arm(self, model_id: str, delay: float) -> None:
        slot = self._slots[model_id]
        self._disarm(slot)
        slot.idle_at = int((time.time() + delay) * 1000)

        def fire(target: str = model_id) -> None:
            asyncio.get_running_loop().create_task(self._idle_unload(target))

        slot.idle_handle = self._later(delay, fire)

    async def _idle_unload(self, model_id: str) -> None:
        slot = self._slots.get(model_id)
        if slot is None or slot.pending_runs or slot.state != "ready":
            return
        await self.unload(model_id)

    def _disarm(self, slot: _Slot) -> None:
        handle = slot.idle_handle
        slot.idle_handle = None
        slot.idle_at = None
        if handle is not None:
            handle.cancel()

    async def _make_room(self, spec: ModelSpec) -> bool:
        while True:
            if self._slot_cap() <= 0:
                return False
            if len(self._residents()) < self._slot_cap():
                return True
            victim = self._lru_idle()
            if victim is None or victim == spec.id:
                return False
            await self.unload(victim)

    def _schedule_pump(self) -> None:
        if self._pumping:
            return
        try:
            asyncio.get_running_loop()
        except RuntimeError:
            return
        self._pumping = True
        asyncio.get_running_loop().create_task(self._pump())

    async def _pump(self) -> None:
        try:
            for model_id in list(self._queued):
                spec = get_spec(model_id)
                slot = self._slots[model_id]
                if not await self._make_room(spec):
                    continue
                self._queued.remove(model_id)
                try:
                    await self._start(spec, slot, slot.backend_requested)
                except WorkerFailure as exc:
                    await self._fail(model_id, exc)
                except ModelError as exc:
                    await self._fail(model_id, WorkerFailure(exc.message, code=exc.code))
        finally:
            self._pumping = False

    async def _start(self, spec: ModelSpec, slot: _Slot, backend: str) -> None:
        try:
            await self._spawn(spec, slot, backend)
        except WorkerFailure as exc:
            if backend == "mps" and exc.code in _RETRYABLE:
                self._cpu_sticky.add(spec.id)
                slot.fallback = {
                    "from": "mps",
                    "to": "cpu",
                    "reason_code": exc.code,
                    "after_samples": 0,
                }
                await self._spawn(spec, slot, "cpu")
                return
            await self._fail(spec.id, exc)
            raise ModelError(
                "models.load_failed", exc.message, "Try loading again.", status=409
            ) from exc

    def _files_ready(self, spec: ModelSpec) -> bool:
        return all(
            matching(weight_path(self._ectx.paths.models, spec, weight), weight)
            for weight in spec.weights
        )

    async def _spawn(self, spec: ModelSpec, slot: _Slot, backend: str) -> None:
        python, args = worker_command(spec)
        if slot.worker is not None:
            slot.worker.kill()
            await slot.worker.reap()
            slot.worker = None
        if not await asyncio.to_thread(self._files_ready, spec):
            raise ModelError(
                "models.not_installed",
                f"{spec.name} is not installed.",
                "Install it from the model list, or place the pinned files and install again.",
                status=409,
            )
        self._touch_verified(spec.id)
        if slot.lease_cm is None:
            estimate = ResourceEstimate(residency_mb(spec.peak_mb), "model", "background")
            entered = self._ectx.rm.lease(estimate)
            try:
                await entered.__aenter__()
            except BaseException:
                raise
            slot.lease_cm = entered
        weights = self._ectx.paths.models / spec.id
        slot.weights_dir = weights
        slot.abandoned = False
        self._mark(spec.id, "loading")
        threads = int(self._ectx.rm.profile.duckdb_threads)
        worker = WorkerProcess(
            python,
            spec.id,
            self._ectx.paths.root,
            threads,
            args=args,
        )
        slot.worker = worker
        chosen = "cpu" if backend == "cpu" else "mps"
        try:
            ready = await worker.handshake(
                Init(
                    protocol=1,
                    model_id=spec.id,
                    backend=chosen,  # type: ignore[arg-type]
                    weights_dir=str(weights),
                    run_root=str(self._ectx.paths.model_tmp),
                    threads=threads,
                    log_level="info",
                ),
                timeout_s=self.handshake_timeout,
            )
        except TimeoutError:
            worker.kill()
            await worker.reap()
            slot.worker = None
            await self._release(slot)
            slot.error = {
                "code": "models.worker_timeout",
                "message": _NOT_READY,
                "hint": "Try loading again.",
            }
            self._mark(spec.id, "failed")
            self._remember(spec.id, chosen, error=slot.error)
            raise ModelError(
                "models.worker_timeout", _NOT_READY, "Try loading again.", status=409
            ) from None
        slot.backend = ready.device if ready.device in {"cpu", "mps"} else ready.backend
        slot.device = ready.device
        slot.versions = {
            "python": ready.versions.python,
            "torch": ready.versions.torch,
            "adapter": ready.versions.adapter,
        }
        slot.load_ms = ready.load_ms
        if ready.fallback is not None:
            slot.fallback = {
                "from": ready.fallback.origin,
                "to": ready.fallback.to,
                "reason_code": ready.fallback.reason_code,
                "after_samples": 0,
            }
            if ready.fallback.to == "cpu":
                self._cpu_sticky.add(spec.id)
        slot.last_used = time.monotonic()
        slot.error = None
        self._remember(
            spec.id,
            slot.backend or chosen,
            load_ms=ready.load_ms,
            peak_mb=max(0, round(ready.footprint_bytes / (1024 * 1024))),
        )
        self._mark(spec.id, "ready")

    async def _fail(self, model_id: str, exc: WorkerFailure) -> None:
        slot = self._slots[model_id]
        if slot.worker is not None:
            slot.worker.kill()
            await slot.worker.reap()
            slot.worker = None
        await self._release(slot)
        slot.error = {"code": exc.code, "message": exc.message, "hint": None}
        self._remember(model_id, slot.backend or "cpu", error=slot.error, ran=True)
        self._mark(model_id, "failed")

    def _touch_verified(self, model_id: str) -> None:
        now = int(time.time() * 1000)
        with self._ectx.app_db.tx() as conn:
            conn.execute(
                "UPDATE model_installs SET verified_at = ? WHERE model_id = ?",
                (now, model_id),
            )

    def _remember(
        self,
        model_id: str,
        backend: str,
        *,
        load_ms: int | None = None,
        peak_mb: int | None = None,
        error: dict[str, str | None] | None = None,
        ran: bool = False,
    ) -> None:
        now = int(time.time() * 1000)
        payload = None if error is None else json.dumps(error)
        with self._ectx.app_db.tx() as conn:
            conn.execute(
                """
                INSERT INTO model_backend_stats (
                    model_id, backend, runs, last_load_ms, last_peak_mb, last_used_at, last_error
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(model_id, backend) DO UPDATE SET
                    runs = model_backend_stats.runs + excluded.runs,
                    last_load_ms = COALESCE(
                        excluded.last_load_ms, model_backend_stats.last_load_ms
                    ),
                    last_peak_mb = COALESCE(
                        excluded.last_peak_mb, model_backend_stats.last_peak_mb
                    ),
                    last_used_at = excluded.last_used_at,
                    last_error = excluded.last_error
                """,
                (model_id, backend, 1 if ran else 0, load_ms, peak_mb, now, payload),
            )

    async def _release(self, slot: _Slot) -> None:
        lease = slot.lease_cm
        slot.lease_cm = None
        if lease is not None:
            await lease.__aexit__(None, None, None)

    def _residents(self) -> list[str]:
        return [
            model_id
            for model_id, slot in self._slots.items()
            if slot.worker is not None and slot.state in {"loading", "ready", "running"}
        ]

    def _idle_ids(self) -> list[str]:
        return [model_id for model_id, slot in self._slots.items() if slot.state == "ready"]

    def _lru_idle(self) -> str | None:
        idle = self._idle_ids()
        if not idle:
            return None
        return min(idle, key=lambda model_id: self._slots[model_id].last_used)

    def _slot_cap(self) -> int:
        if self._ectx.rm.state is PressureState.CRITICAL:
            return 0
        if self._ectx.rm.state is PressureState.ELEVATED:
            return 1
        return self._ectx.rm.profile.model_slots

    def _mark(self, model_id: str, state: str) -> None:
        slot = self._slots[model_id]
        slot.state = state
        spec = get_spec(model_id)
        self._ectx.bus.publish(
            "model.state",
            {
                "id": model_id,
                "state": state,
                "backend": slot.backend,
                "pending_runs": slot.pending_runs,
                "idle_unload_at": slot.idle_at,
                "error": slot.error,
                "revision": spec.weights[0].revision,
            },
        )


def _model_id(slots: dict[str, _Slot], slot: _Slot) -> str:
    return next(key for key, value in slots.items() if value is slot)
