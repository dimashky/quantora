"""ResourceManager: memory-budgeted, pressure-aware leases for heavy jobs.

Every heavy job runs inside `async with rm.lease(est) as lease:`. Jobs check
`lease.should_yield()` at page boundaries, then `await lease.wait_resume()`, and
use `lease.batch_rows` as their page size.

The manager lives on a single event loop. Waiters are plain futures resolved by a
synchronous `_dispatch()`, so `on_pressure` and `set_profile` (sync methods) wake
them directly and no helper tasks exist that could leak.
"""

import asyncio
import logging
import time
import uuid
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from typing import Any, Literal

from quantora_engine.core.errors import OverBudget
from quantora_engine.resources.pressure import PressureState
from quantora_engine.resources.profiles import Profile

log = logging.getLogger(__name__)

Kind = Literal["io", "cpu", "model"]
Priority = Literal["interactive", "background", "maintenance"]

_RANK: dict[str, int] = {"interactive": 0, "background": 1, "maintenance": 2}
_HINT = "Choose a shorter date range or switch to a larger profile."
HALVED_NOTE = "batches halved due to memory pressure"


@dataclass(frozen=True)
class ResourceEstimate:
    memory_mb: int
    kind: Kind
    priority: Priority


class Lease:
    def __init__(self, manager: "ResourceManager", estimate: ResourceEstimate, base_rows: int):
        self.id = uuid.uuid4().hex
        self.estimate = estimate
        self.notes: list[str] = []
        self._manager = manager
        self._base_rows = base_rows
        self._halved_noted = False
        self._held = False

    @property
    def _interactive(self) -> bool:
        return self.estimate.priority == "interactive"

    @property
    def batch_rows(self) -> int:
        # A model residency lease is not a run. Pressure shrinks the run's own io lease.
        if (
            self._interactive
            or self.estimate.kind == "model"
            or self._manager.state is PressureState.NORMAL
        ):
            return self._base_rows
        return self._base_rows // 2

    def should_yield(self) -> bool:
        return (
            not self._interactive
            and self.estimate.kind != "model"
            and self._manager.state is PressureState.CRITICAL
        )

    async def wait_resume(self) -> None:
        if self._interactive or self._manager.state is not PressureState.CRITICAL:
            return
        started = time.monotonic()
        self._held = True
        try:
            while self._manager.state is PressureState.CRITICAL:
                await self._manager._wait_not_critical()
        finally:
            # Disclosed however the hold ends: pressure eased, or the wait was cancelled.
            self._held = False
            held_s = max(1, int(time.monotonic() - started))
            self.notes.append(f"held for {held_s}s due to memory pressure")

    def _note_halved(self) -> None:
        if not self._halved_noted:
            self._halved_noted = True
            self.notes.append(HALVED_NOTE)


@dataclass
class _Waiter:
    estimate: ResourceEstimate
    future: "asyncio.Future[Lease]"
    seq: int
    rank: int = field(init=False)

    def __post_init__(self) -> None:
        self.rank = _RANK[self.estimate.priority]


class ResourceManager:
    def __init__(self, profile: Profile, on_change: Callable[[], None] | None = None) -> None:
        self._profile = profile
        self._on_change = on_change
        self._state = PressureState.NORMAL
        self._used_mb = 0
        self._model_used_mb = 0
        self._active: dict[str, Lease] = {}
        self._waiters: list[_Waiter] = []
        self._resume_futures: list[asyncio.Future[None]] = []
        self._seq = 0

    @property
    def state(self) -> PressureState:
        return self._state

    @property
    def profile(self) -> Profile:
        return self._profile

    @property
    def used_mb(self) -> int:
        return self._used_mb

    @asynccontextmanager
    async def lease(self, est: ResourceEstimate) -> AsyncIterator[Lease]:
        self._check_budget(est)
        loop = asyncio.get_running_loop()
        waiter = _Waiter(est, loop.create_future(), self._seq)
        self._seq += 1
        self._waiters.append(waiter)
        self._dispatch()
        try:
            lease = await waiter.future
        except asyncio.CancelledError:
            fut = waiter.future
            if fut.done() and not fut.cancelled() and fut.exception() is None:
                self._release(fut.result())  # granted just before the cancel landed
            else:
                self._drop_waiter(waiter)
            raise
        try:
            yield lease
        finally:
            self._release(lease)

    def set_profile(self, p: Profile) -> None:
        self._profile = p
        self._changed()
        self._dispatch()

    def on_pressure(self, state: PressureState) -> None:
        self._state = state
        if state is not PressureState.NORMAL:
            for lease in self._active.values():
                if not lease._interactive and lease.estimate.kind != "model":
                    lease._note_halved()
        if state is not PressureState.CRITICAL:
            resume, self._resume_futures = self._resume_futures, []
            for fut in resume:
                if not fut.done():
                    fut.set_result(None)
        self._changed()
        self._dispatch()

    def snapshot(self) -> dict[str, Any]:
        return {
            "used_mb": self._used_mb,
            "budget_mb": self._profile.engine_budget_mb,
            "model_used_mb": self._model_used_mb,
            "model_budget_mb": self._profile.model_budget_mb,
            "model_slots": self._profile.model_slots,
            "profile": self._profile.name,
            "state": self._state.value,
            "active": [
                {
                    "id": lease.id,
                    "memory_mb": lease.estimate.memory_mb,
                    "kind": lease.estimate.kind,
                    "priority": lease.estimate.priority,
                    "held": lease._held,
                }
                for lease in self._active.values()
            ],
            "waiting": len(self._waiters),
        }

    # -- internals ---------------------------------------------------------

    def check_budget(self, est: ResourceEstimate) -> None:
        """Raise `OverBudget` (plain-language message) when `est` can never fit this profile."""
        self._check_budget(est)

    def _check_budget(self, est: ResourceEstimate) -> None:
        if est.kind == "model":
            if est.priority == "interactive":
                raise OverBudget(
                    "A model cannot run as interactive work.",
                    "Model work always yields under memory pressure.",
                )
            budget = self._profile.model_budget_mb
            if est.memory_mb > budget:
                raise OverBudget(
                    f"This model needs about {est.memory_mb / 1024:.1f} GB; "
                    f"{self._profile.name.capitalize()} allows {budget / 1024:.1f} GB for models.",
                    _HINT,
                )
            return
        budget = self._profile.engine_budget_mb
        if est.memory_mb > budget:
            raise OverBudget(
                f"This job needs about {est.memory_mb / 1024:.1f} GB; "
                f"{self._profile.name.capitalize()} allows {budget / 1024:.1f} GB.",
                _HINT,
            )

    async def _wait_not_critical(self) -> None:
        fut: asyncio.Future[None] = asyncio.get_running_loop().create_future()
        self._resume_futures.append(fut)
        try:
            await fut
        finally:
            if fut in self._resume_futures:
                self._resume_futures.remove(fut)

    def _bg_cap(self) -> int:
        if self._state is PressureState.CRITICAL:
            return 0
        if self._state is PressureState.ELEVATED:
            return 1
        return self._profile.bg_concurrency

    def _model_slot_cap(self) -> int:
        """Resident model workers allowed right now. Critical admits none."""
        if self._state is PressureState.CRITICAL:
            return 0
        if self._state is PressureState.ELEVATED:
            return 1
        return self._profile.model_slots

    def _dispatch(self) -> None:
        """Grant or reject waiters in (priority, FIFO) order. Synchronous.

        Head-of-line blocking is per pool: a model waiter stuck on the model budget
        does not hold up an engine-pool waiter, and the reverse.
        """
        blocked_rank: dict[str, int | None] = {"engine": None, "model": None}
        for w in sorted(self._waiters, key=lambda x: (x.rank, x.seq)):
            pool = "model" if w.estimate.kind == "model" else "engine"
            held = blocked_rank[pool]
            if held is not None and w.rank >= held:
                continue
            if w not in self._waiters:  # removed by a nested dispatch (on_change re-entry)
                continue
            if w.future.done():  # cancelled while queued; its task has not run cleanup yet
                self._waiters.remove(w)
                continue
            try:
                self._check_budget(w.estimate)
            except OverBudget as exc:
                self._waiters.remove(w)
                w.future.set_exception(exc)
                continue
            if pool == "model":
                if self._model_used_mb + w.estimate.memory_mb > self._profile.model_budget_mb:
                    blocked_rank[pool] = w.rank
                    continue
                active_models = sum(
                    1 for lease in self._active.values() if lease.estimate.kind == "model"
                )
                if active_models >= self._model_slot_cap():
                    continue
            else:
                if self._used_mb + w.estimate.memory_mb > self._profile.engine_budget_mb:
                    blocked_rank[pool] = w.rank
                    continue
                if w.rank > 0:
                    active_bg = sum(
                        1
                        for lease in self._active.values()
                        if not lease._interactive and lease.estimate.kind != "model"
                    )
                    if active_bg >= self._bg_cap():
                        continue
            self._waiters.remove(w)
            self._grant(w)

    def _grant(self, w: _Waiter) -> None:
        lease = Lease(self, w.estimate, self._profile.batch_rows)
        if w.estimate.kind == "model":
            self._model_used_mb += w.estimate.memory_mb
        else:
            if w.rank > 0 and self._state is not PressureState.NORMAL:
                lease._note_halved()
            self._used_mb += w.estimate.memory_mb
        self._active[lease.id] = lease
        w.future.set_result(lease)
        self._changed()

    def _drop_waiter(self, w: _Waiter) -> None:
        if w in self._waiters:
            self._waiters.remove(w)
        self._dispatch()

    def _release(self, lease: Lease) -> None:
        if self._active.pop(lease.id, None) is None:
            return
        if lease.estimate.kind == "model":
            self._model_used_mb -= lease.estimate.memory_mb
        else:
            self._used_mb -= lease.estimate.memory_mb
        self._changed()
        self._dispatch()

    def _changed(self) -> None:
        if self._on_change is None:
            return
        try:
            self._on_change()
        except Exception:
            log.exception("resource manager on_change callback failed")
