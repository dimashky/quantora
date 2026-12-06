"""The resource policy for analysis work and the `compute_analysis` background task.

Small uncached work runs inline under an interactive lease, bounded by
`interactive_ceiling_rows`; larger work is a `compute_analysis` task. The task plans once,
then computes the stale chunks in batches of `lease.batch_rows // CHUNK_BARS` chunks (halved
under memory pressure), with a checkpoint after every batch, where pause, cancel, shutdown
and pressure holds take effect (the holds are recorded in the task notes). The cancel token
is also polled before every chunk, so a stop never waits for a whole batch.

Completed chunks are their own checkpoint: a resumed or interrupted task plans again and
finds them valid, so nothing is computed twice. When the bars change while it runs
(`PlanOutdated`), it plans again, at most `MAX_PLAN_ATTEMPTS` times.

Planning and computing run in worker threads, never on the event loop.
"""

import asyncio
import logging
import math
from typing import TYPE_CHECKING, Any

from quantora_engine.analysis import chunks
from quantora_engine.analysis.errors import DataChanged
from quantora_engine.analysis.registry import REGISTRY, Spec, validate_specs
from quantora_engine.analysis.service import CacheEvicted, PlanOutdated, SeriesRequest
from quantora_engine.resources.manager import Priority, ResourceEstimate
from quantora_engine.resources.profiles import Profile
from quantora_engine.tasks.model import TaskState
from quantora_engine.tasks.queue import CHECKPOINT_PARAM, TaskContext, TaskHandler

if TYPE_CHECKING:
    from quantora_engine.context import EngineContext

log = logging.getLogger(__name__)

COMPUTE_TASK = "compute_analysis"
MAX_PLAN_ATTEMPTS = 3
_BYTES_PER_VALUE = 8  # float64
_SAFETY = 4
_FLOOR_MB = 32
_INPUT_COLUMNS = 6  # ts, high, low, close, volume, flags


def interactive_ceiling_rows(profile: Profile) -> int:
    """The most uncached bar rows a request may compute inline (interactive leases never
    shrink or hold under pressure, so this bounds their memory). The value was
    confirmed by the Economy bench (ruling R4)."""
    return profile.batch_rows


def _n_outputs(req: SeriesRequest) -> int:
    return sum(len(REGISTRY[rs.id].outputs) for rs in req.specs)


def estimate(req: SeriesRequest, batch_rows: int, priority: Priority) -> ResourceEstimate:
    """The lease for computing `req` in batches of `batch_rows` rows: every input and output
    column as float64, times a safety factor, never under 32 MB."""
    columns = _INPUT_COLUMNS + _n_outputs(req)
    mb = math.ceil(batch_rows * columns * _BYTES_PER_VALUE * _SAFETY / 1e6)
    return ResourceEstimate(max(_FLOOR_MB, mb), "io", priority)


def request_params(req: SeriesRequest) -> dict[str, Any]:
    """`req` as JSON-able task params (they are stored in SQLite and survive a restart)."""
    return {
        "instrument_id": req.instrument_id,
        "tf": req.tf,
        "source": req.source,
        "adjust": req.adjust,
        "sessions": req.sessions,
        "start": req.start,
        "end": req.end,
        "specs": [{"id": rs.id, "params": dict(rs.params)} for rs in req.specs],
    }


def request_from_params(params: dict[str, Any]) -> SeriesRequest:
    """The request stored by `request_params`; the specs are validated again."""
    tf = str(params["tf"])
    specs = validate_specs([Spec.model_validate(s) for s in params["specs"]], tf=tf)
    return SeriesRequest(
        instrument_id=int(params["instrument_id"]),
        tf=tf,
        source=str(params["source"]),
        adjust=str(params["adjust"]),
        sessions=str(params["sessions"]),
        start=int(params["start"]),
        end=int(params["end"]),
        specs=tuple(specs),
    )


def plan_exhausted(evicted: bool) -> DataChanged:
    """The error after `MAX_PLAN_ATTEMPTS` plans: the bars kept changing, or (`evicted`) the
    cache kept dropping chunks, which means it is too small for what is being asked."""
    if evicted:
        return DataChanged(
            "The analysis cache is too small for this request, so calculated values kept "
            "being dropped before they could be read. The data did not change.",
            "Show fewer indicators or a shorter timeframe, or try again",
        )
    return DataChanged(
        "The data changed several times while Quantora was calculating the indicators, "
        "so it stopped.",
        "The data changed while calculating; try again",
    )


def _flush_touches(ectx: "EngineContext") -> None:
    """Save the cache recency read so far. Best effort: it only steers eviction."""
    try:
        ectx.analysis_cache.flush_touches()
    except Exception:
        log.debug("Saving analysis cache recency failed.", exc_info=True)


async def _compute(ectx: "EngineContext", tc: TaskContext, req: SeriesRequest, done: int) -> int:
    """Plan and compute every stale chunk; returns the chunks computed so far (`done` from
    earlier runs included)."""
    svc = ectx.analysis
    evicted = False
    for _attempt in range(MAX_PLAN_ATTEMPTS):
        plan = await asyncio.to_thread(svc.plan, req)
        total = done + plan.stale_chunks
        try:
            while plan.stale_chunks:
                per_call = max(1, tc.lease.batch_rows // chunks.CHUNK_BARS)
                n = await asyncio.to_thread(
                    svc.execute,
                    plan,
                    max_chunks=per_call,
                    should_stop=lambda: tc.token.cancelled,
                )
                done += n
                await tc.checkpoint({"chunks_done": done})  # stops here when cancelled
                tc.progress(min(1.0, done / max(1, total)), f"{done:,} chunks calculated")
                if n == 0:
                    break  # nothing left that needed computing
        except PlanOutdated as exc:
            evicted = isinstance(exc, CacheEvicted)
            log.info("The bars or the cache changed while calculating; planning again.")
            continue
        return done
    raise plan_exhausted(evicted)


async def run_compute(ectx: "EngineContext", tc: TaskContext, params: dict[str, Any]) -> None:
    """The `compute_analysis` task. params: see `request_params`; _checkpoint?"""
    req = request_from_params(params)
    checkpoint = params.get(CHECKPOINT_PARAM) or {}
    done = await _compute(ectx, tc, req, int(checkpoint.get("chunks_done", 0)))
    await asyncio.to_thread(_flush_touches, ectx)
    if done:
        ectx.bus.publish(
            "analysis.updated",
            {
                "instrument_id": req.instrument_id,
                "tf": req.tf,
                "source": req.source,
                "start_ts": req.start,
                "end_ts": req.end,
            },
        )
    tc.set_result({"chunks": done})


def compute_handler(ectx: "EngineContext") -> TaskHandler:
    async def run(tc: TaskContext, params: dict[str, Any]) -> None:
        await run_compute(ectx, tc, params)

    return run


def active_compute(ectx: "EngineContext", req: SeriesRequest) -> str | None:
    """The id of the active `compute_analysis` task with exactly this request, resumed when
    paused (a new request means the result is wanted); None when there is none. Call on the
    event loop thread."""
    params = request_params(req)
    for rec in ectx.queue.active(COMPUTE_TASK):
        if rec.params == params:
            if rec.state is TaskState.PAUSED:
                ectx.queue.resume(rec.id)
            return rec.id
    return None


def submit_compute(ectx: "EngineContext", req: SeriesRequest) -> str:
    """Compute `req` in the background; an active task with the same request is reused (a
    paused one is resumed). Returns the task id. Call on the event loop thread."""
    found = active_compute(ectx, req)
    if found is not None:
        return found
    est = estimate(req, ectx.rm.profile.batch_rows, "background")
    return ectx.queue.submit(COMPUTE_TASK, request_params(req), "background", est)
