"""When a model is loaded, run, and unloaded. One residency lease per worker."""

from __future__ import annotations

import math
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any

import numpy as np
from quantora_protocol.messages import (
    Batch,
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
from quantora_engine.models.sizing import RESIDENCY_SAFETY
from quantora_engine.models.worker import WorkerFailure, WorkerProcess, load_worker_array
from quantora_engine.resources.manager import ResourceEstimate

if TYPE_CHECKING:
    from quantora_engine.context import EngineContext

_RETRYABLE = {"mps_unsupported_op", "mps_oom"}


@dataclass
class _Slot:
    state: str = "not_installed"
    worker: WorkerProcess | None = None
    lease_cm: Any = None
    backend: str | None = None
    error: dict[str, str | None] | None = None
    fallback: dict[str, str | int] | None = None
    weights_dir: Path | None = None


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
        self._cpu_sticky: set[str] = set()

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
            if slot.worker is not None:
                await slot.worker.reap()
                slot.worker = None
            await self._release(slot)
            if slot.state not in {"not_installed", "failed"}:
                slot.state = "installed"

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
        attempt = "cpu" if backend == "cpu" or model_id in self._cpu_sticky else "mps"
        try:
            await self._spawn(spec, slot, attempt)
        except WorkerFailure as exc:
            if attempt == "mps" and exc.code in _RETRYABLE:
                self._cpu_sticky.add(model_id)
                slot.fallback = {
                    "from": "mps",
                    "to": "cpu",
                    "reason_code": exc.code,
                    "after_samples": 0,
                }
                await self._spawn(spec, slot, "cpu")
            else:
                await self._fail(slot, exc)
                raise ModelError(
                    "models.load_failed", exc.message, "Try loading again.", status=409
                ) from exc
        return self.status(model_id)

    async def unload(self, model_id: str, *, force: bool = False) -> dict[str, object]:
        slot = self._slots.get(model_id)
        if slot is None or slot.worker is None:
            return self.status(model_id)
        if slot.state == "running" and not force:
            raise ModelError(
                "models.busy",
                "This model is running a forecast.",
                "Wait for it to finish, or unload with force.",
                status=409,
            )
        slot.state = "unloading"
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
        slot.state = "installed"
        return self.status(model_id)

    async def forecast(
        self, request: ForecastRequest, values: np.ndarray, channels: list[str]
    ) -> ForecastResult:
        spec = get_spec(request.model_id)
        samples = request.samples or self._ectx.rm.profile.default_samples
        check_request_limits(
            request.context_bars, request.horizon, samples, spec.max_context, spec.max_horizon
        )
        slot = self._slots.get(request.model_id)
        if slot is None or slot.worker is None or slot.weights_dir is None:
            await self.load(request.model_id, request.backend)
            slot = self._slots[request.model_id]
        assert slot.worker is not None and slot.weights_dir is not None
        seed = 1 if request.seed is None else request.seed
        out = slot.weights_dir / "out"
        out.mkdir(parents=True, exist_ok=True)
        slot.state = "running"
        try:
            messages = await slot.worker.exchange(
                ForecastCmd(
                    run_id="run",
                    out_dir=str(out),
                    files={"context": "context.arrow"},
                    params=ForecastParams(
                        horizon=request.horizon,
                        samples=samples,
                        sample_batch=request.sample_batch or self._ectx.rm.profile.sample_batch,
                        seed=seed,
                        sampling=request.sampling.model_dump(),
                        channels=channels,
                        quantiles=request.quantiles,
                    ),
                )
            )
        finally:
            if slot.state == "running":
                slot.state = "ready"
        last = messages[-1]
        if isinstance(last, ErrorMsg):
            raise ModelError(
                "models.bad_output", last.message, "The run was discarded.", status=422
            )
        if not isinstance(last, Done):
            raise ModelError(
                "models.worker_protocol",
                "The worker stopped before it finished.",
                None,
                status=409,
            )
        batch = messages[0]
        if not isinstance(batch, Batch):
            raise ModelError(
                "models.worker_protocol", "The worker sent no samples.", None, status=409
            )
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
        profile = self._ectx.rm.profile
        if profile.model_idle_unload_s == 0:
            await self.unload(request.model_id)
        run_id = last.run_id if isinstance(last, Done) else "run"
        return ForecastResult(run_id, request.model_id, request.model_id, evidence, loaded)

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
        slot.state = "loading"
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
        slot.backend = backend
        slot.state = "ready"
        slot.error = None

    async def _fail(self, slot: _Slot, exc: WorkerFailure) -> None:
        if slot.worker is not None:
            slot.worker.kill()
            await slot.worker.reap()
            slot.worker = None
        await self._release(slot)
        slot.state = "failed"
        slot.error = {"code": exc.code, "message": exc.message, "hint": None}

    async def _release(self, slot: _Slot) -> None:
        lease = slot.lease_cm
        slot.lease_cm = None
        if lease is not None:
            await lease.__aexit__(None, None, None)
