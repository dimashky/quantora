from typing import Annotated

from fastapi import APIRouter, Query

from quantora_engine.analysis.scan_task import check_resumable
from quantora_engine.api.deps import Ctx
from quantora_engine.tasks.model import TaskPage, TaskRecord

router = APIRouter(tags=["tasks"])

# Async routes: the queue lives on the event loop and must be called from its thread.


@router.get("/tasks")
async def list_tasks(
    ctx: Ctx,
    state: Annotated[list[str] | None, Query()] = None,
    type: str | None = None,
    limit: int = 100,
    offset: int = 0,
) -> TaskPage:
    """Newest first. `state` may repeat; `limit` is clamped to 1-500."""
    items, total = ctx.queue.page(
        state or (), type, limit=max(1, min(limit, 500)), offset=max(0, offset)
    )
    return TaskPage(items=items, total=total)


@router.get("/tasks/{task_id}")
async def get_task(task_id: str, ctx: Ctx) -> TaskRecord:
    return ctx.queue.get(task_id)


@router.post("/tasks/{task_id}/pause")
async def pause_task(task_id: str, ctx: Ctx) -> TaskRecord:
    return ctx.queue.pause(task_id)


@router.post("/tasks/{task_id}/resume")
async def resume_task(task_id: str, ctx: Ctx) -> TaskRecord:
    check_resumable(ctx, task_id)  # one scan at a time
    return ctx.queue.resume(task_id)


@router.post("/tasks/{task_id}/cancel")
async def cancel_task(task_id: str, ctx: Ctx) -> TaskRecord:
    return ctx.queue.cancel(task_id)


@router.post("/tasks/{task_id}/commit")
async def commit_task(task_id: str, ctx: Ctx) -> TaskRecord:
    """Confirm a task that is awaiting confirmation (e.g. an import's validation report)."""
    return ctx.queue.confirm(task_id)
