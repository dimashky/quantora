"""When a model is loaded, run, and unloaded. One residency lease per worker."""

from __future__ import annotations

import asyncio
import math
import sys
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any

import numpy as np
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

from quantora_engine.models.catalog import ModelSpec, get_spec
from quantora_engine.models.contract import (
    CAVEAT_AGREEMENT,
    CAVEAT_PATHS,
    ForecastEvidence,
    ForecastRequest,
    check_request_limits,
    count_output_problems,
)
from quantora_engine.models.errors import ModelError
from quantora_engine.models.install import matching, weight_path
from quantora_engine.models.registry import environment_ready
from quantora_engine.models.sizing import CANCEL_GRACE_S, RESIDENCY_SAFETY
from quantora_engine.models.worker import WorkerFailure, WorkerProcess, load_worker_array
from quantora_engine.resources.manager import HALVED_NOTE, ResourceEstimate
from quantora_engine.resources.pressure import PressureState

if TYPE_CHECKING:
    from quantora_engine.context import EngineContext

_RETRYABLE = {"mps_unsupported_op", "mps_oom"}
SAMPLE_REDUCED_NOTE = "sample batches reduced under memory pressure"
_CANCEL_NOTE = "The model was stopped to cancel. The next run reloads it."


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


@dataclass
class ForecastResult:
    run_id: str
    requested_id: str
    used_id: str
    evidence: ForecastEvidence
    values: np.ndarray
    notes: list[str] = field(default_factory=list)


class ModelManager:
    def __init__(self, ectx: EngineContext) -> None:
        self._ectx = ectx
        self._slots: dict[str, _Slot] = {}
        self._queued: list[str] = []
        self._cpu_sticky: set[str] = set()
        self._lane = asyncio.Lock()
        self._pumping = False
        self.cancel_grace = CANCEL_GRACE_S

    def status(self, model_id: str) -> dict[str, object]:
        slot = self._slots.get(model_id)
        spec = get_spec(model_id)
        return {
            "id": spec.id,
            "name": spec.name,
            "state": slot.state if slot else "not_installed",
            "backend": None if slot is None else slot.backend,
            "error": None if slot is None else slot.error,
            "worker": spec.worker,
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

    async def load(self, model_id: str, backend: str = "auto") -> dict[str, object]:
        spec = get_spec(model_id)
        if spec.worker is None:
            raise ModelError(
                "models.no_worker",
                f"{spec.name} has no runner yet.",
                "The weights can be installed. Running this model comes in a later version.",
                status=409,
            )
        if not self._files_ready(spec):
            raise ModelError(
                "models.not_installed",
                f"{spec.name} is not installed.",
                "Install it from the model list, or place the pinned files and install again.",
                status=409,
            )
        if spec.worker != "fake" and not environment_ready(spec.id):
            raise ModelError(
                "models.env_missing",
                f"The {spec.name} environment is not ready.",
                "Run make setup-models in a terminal, then load again.",
                status=409,
            )
        slot = self._slots.setdefault(model_id, _Slot())
        if slot.state == "failed":
            slot.error = None
            slot.state = "installed"
        if slot.worker is not None and slot.state in {"loading", "ready", "running"}:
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
        self._mark(model_id, "unloading")
        if force:
            slot.worker.kill()
        else:
            try:
                await slot.worker.exchange(Unload())
            except WorkerFailure:
                slot.worker.kill()
        await slot.worker.reap()
        slot.worker = None
        await self._release(slot)
        self._mark(model_id, "installed")
        self._schedule_pump()
        return self.status(model_id)

    async def forecast(
        self, request: ForecastRequest, values: np.ndarray, channels: list[str]
    ) -> ForecastResult:
        spec = get_spec(request.model_id)
        samples = request.samples or self._ectx.rm.profile.default_samples
        check_request_limits(
            request.context_bars, request.horizon, samples, spec.max_context, spec.max_horizon
        )
        slot = self._slots.setdefault(request.model_id, _Slot())
        if slot.state == "failed" and slot.error is not None:
            raise ModelError(
                str(slot.error["code"]),
                str(slot.error["message"]),
                slot.error["hint"],
                status=409,
            )
        slot.pending_runs += 1
        self._disarm(slot)
        try:
            async with self._lane:
                if slot.state == "failed" and slot.error is not None:
                    raise ModelError(
                        str(slot.error["code"]),
                        str(slot.error["message"]),
                        slot.error["hint"],
                        status=409,
                    )
                if slot.worker is None:
                    await self.load(request.model_id, request.backend)
                if slot.worker is None or slot.weights_dir is None:
                    raise ModelError(
                        "models.load_failed",
                        "The model did not become ready.",
                        "Try loading it again.",
                        status=409,
                    )
                self._mark(request.model_id, "running")
                slot.cancel_event = asyncio.Event()
                slot.last_used = time.monotonic()
                try:
                    return await self._draw(request, slot, samples, channels)
                except WorkerFailure as exc:
                    await self._fail(request.model_id, exc)
                    raise ModelError(
                        exc.code, exc.message, "The run was discarded.", status=409
                    ) from exc
        finally:
            slot.pending_runs = max(0, slot.pending_runs - 1)
            if slot.state == "running":
                self._mark(request.model_id, "ready")
            if slot.pending_runs == 0 and slot.state == "ready":
                await self._after_run(request.model_id)

    def _later(self, delay: float, callback: Any) -> asyncio.TimerHandle | None:
        return asyncio.get_running_loop().call_later(delay, callback)

    async def _draw(
        self, request: ForecastRequest, slot: _Slot, samples: int, channels: list[str]
    ) -> ForecastResult:
        assert slot.worker is not None and slot.weights_dir is not None
        run_id = uuid.uuid4().hex
        out = slot.weights_dir / "out"
        out.mkdir(parents=True, exist_ok=True)
        await slot.worker.send(
            ForecastCmd(
                run_id=run_id,
                out_dir=str(out),
                files={"context": "context.arrow"},
                params=ForecastParams(
                    horizon=request.horizon,
                    samples=samples,
                    sample_batch=request.sample_batch or self._ectx.rm.profile.sample_batch,
                    seed=1 if request.seed is None else request.seed,
                    sampling=request.sampling.model_dump(),
                    channels=channels,
                    quantiles=request.quantiles,
                ),
            )
        )
        reduced = False
        requested = request.sample_batch or self._ectx.rm.profile.sample_batch
        messages: list[object] = []
        while True:
            message = await self._next(slot, run_id)
            messages.append(message)
            if isinstance(message, Batch):
                size = batch_size(self._ectx.rm.profile, _LeaseView(requested), requested)
                reduced = reduced or size < requested
            if isinstance(message, (Done, Cancelled, ErrorMsg)):
                break
        last = messages[-1]
        if isinstance(last, ErrorMsg):
            raise ModelError(
                "models.bad_output", last.message, "The run was discarded.", status=422
            )
        notes: list[str] = []
        if reduced:
            notes.append(SAMPLE_REDUCED_NOTE)
        if isinstance(last, Cancelled):
            loaded = np.zeros((0, 1, 1), dtype=np.float64)
            invalid = negative = 0
        else:
            batch = next(item for item in messages if isinstance(item, Batch))
            loaded = load_worker_array(out, batch.file)
            invalid, negative = count_output_problems(loaded, channels)
        evidence = ForecastEvidence(
            engine_version="0.1.0",
            instrument_id=request.instrument_id,
            timeframe=request.tf,
            source=request.source or "primary",
            adjust=request.adjust,
            sessions=request.sessions,
            volume_scope="unknown",
            context_bars=request.context_bars,
            context_hash="pending",
            volume_used=False,
            volume_reason="Volume handling is recorded by the input builder.",
            missing_volume_bars=0,
            caveats=[CAVEAT_PATHS, CAVEAT_AGREEMENT],
            ohlc_invalid_outputs=invalid,
            negative_volume_outputs=negative,
            requested_id=request.model_id,
            used_id=request.model_id,
            backend_used=slot.backend or "cpu",
            fallback=slot.fallback,
        )
        return ForecastResult(run_id, request.model_id, request.model_id, evidence, loaded, notes)

    async def _next(self, slot: _Slot, run_id: str) -> object:
        assert slot.worker is not None and slot.cancel_event is not None
        worker = slot.worker
        read_task = asyncio.create_task(worker.read_message())
        cancel_task = asyncio.create_task(slot.cancel_event.wait())
        try:
            done, _pending = await asyncio.wait(
                {read_task, cancel_task}, return_when=asyncio.FIRST_COMPLETED
            )
        except Exception:
            read_task.cancel()
            cancel_task.cancel()
            raise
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
        model_id = next(key for key, value in self._slots.items() if value is slot)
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
        if slot.worker is not None:
            slot.worker.kill()
            await slot.worker.reap()
            slot.worker = None
        if slot.lease_cm is None:
            estimate = ResourceEstimate(
                max(1, math.ceil(spec.peak_mb * RESIDENCY_SAFETY)), "model", "background"
            )
            slot.lease_cm = self._ectx.rm.lease(estimate)
            await slot.lease_cm.__aenter__()
        weights = self._ectx.paths.models / spec.id
        slot.weights_dir = weights
        self._mark(spec.id, "loading")
        worker = WorkerProcess(Path(sys.executable), spec.id, self._ectx.paths.root, 2)
        slot.worker = worker
        await worker.handshake(
            Init(
                protocol=1,
                model_id=spec.id,
                backend="cpu" if backend == "cpu" else "mps",
                weights_dir=str(weights),
                run_root=str(self._ectx.paths.model_tmp),
                threads=2,
                log_level="info",
            )
        )
        slot.backend = "cpu" if backend == "cpu" else "mps"
        slot.last_used = time.monotonic()
        slot.error = None
        self._mark(spec.id, "ready")

    async def _fail(self, model_id: str, exc: WorkerFailure) -> None:
        slot = self._slots[model_id]
        if slot.worker is not None:
            slot.worker.kill()
            await slot.worker.reap()
            slot.worker = None
        await self._release(slot)
        slot.error = {"code": exc.code, "message": exc.message, "hint": None}
        self._mark(model_id, "failed")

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


class _LeaseView:
    """A stand-in so a direct forecast can size one batch without a task lease."""

    def __init__(self, rows: int) -> None:
        self.batch_rows = rows
