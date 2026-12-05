import asyncio
import json
from collections.abc import AsyncIterator, Iterator
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from quantora_engine.api.events import EventBus
from quantora_engine.core.errors import EngineError, NotFound, ProviderError
from quantora_engine.resources.manager import ResourceEstimate, ResourceManager
from quantora_engine.resources.pressure import PressureState
from quantora_engine.resources.profiles import PROFILES
from quantora_engine.store.sqlite import DEFAULT_MIGRATIONS, AppDB
from quantora_engine.tasks.model import TaskInterrupted, TaskRecord, TaskState
from quantora_engine.tasks.queue import TASK_RETENTION_DAYS, TaskContext, TaskQueue

EST = ResourceEstimate(100, "io", "background")
PAGES = list(range(1, 11))


class Pages:
    """Dummy handler: 10 pages with a checkpoint after each. Can hold before a checkpoint."""

    def __init__(self, total: int = 10) -> None:
        self.total = total
        self.ran: list[int] = []
        self.hold_at: int | None = None
        self.reached = asyncio.Event()
        self.go = asyncio.Event()

    async def __call__(self, ctx: TaskContext, params: dict[str, Any]) -> None:
        start = (params.get("_checkpoint") or {}).get("page", 0)
        for page in range(start + 1, self.total + 1):
            self.ran.append(page)
            ctx.progress(page / self.total, f"page {page}")
            if page == self.hold_at:
                self.reached.set()
                await self.go.wait()
            await ctx.checkpoint({"page": page})


@dataclass
class Env:
    db: AppDB
    rm: ResourceManager
    bus: EventBus
    queue: TaskQueue
    pages: Pages


@pytest.fixture
def db(tmp_path: Path) -> Iterator[AppDB]:
    d = AppDB.open(tmp_path / "app.sqlite", DEFAULT_MIGRATIONS)
    yield d
    d.close()


@pytest.fixture
async def env(db: AppDB) -> AsyncIterator[Env]:
    rm = ResourceManager(PROFILES["economy"])
    bus = EventBus()
    pages = Pages()
    queue = TaskQueue(db, rm, bus, {"pages": pages})
    yield Env(db, rm, bus, queue, pages)
    await queue.shutdown(timeout_s=1)
    bus.close()


async def wait_state(queue: TaskQueue, task_id: str, state: TaskState) -> TaskRecord:
    async with asyncio.timeout(3):
        while (rec := queue.get(task_id)).state is not state:
            await asyncio.sleep(0.005)
    return rec


async def settle() -> None:
    for _ in range(10):
        await asyncio.sleep(0)


def row(db: AppDB, task_id: str) -> dict[str, Any]:
    return dict(db.execute("SELECT * FROM tasks WHERE id = ?", (task_id,))[0])


async def test_completes(env: Env) -> None:
    tid = env.queue.submit("pages", {"symbol": "AAPL"}, "background", EST)
    rec = await wait_state(env.queue, tid, TaskState.COMPLETED)
    assert rec.progress == 1.0
    assert rec.params == {"symbol": "AAPL"}
    assert rec.finished_at is not None and rec.started_at is not None
    assert env.pages.ran == PAGES
    assert env.rm.snapshot()["used_mb"] == 0
    stored = row(env.db, tid)
    assert stored["state"] == "completed"
    assert json.loads(stored["checkpoint"]) == {"page": 10}
    assert json.loads(stored["estimate"]) == {
        "memory_mb": 100,
        "kind": "io",
        "priority": "background",
    }


async def test_pause_releases_lease_then_resume_completes(env: Env) -> None:
    env.pages.hold_at = 3
    tid = env.queue.submit("pages", {}, "background", EST)
    await env.pages.reached.wait()
    assert env.rm.snapshot()["used_mb"] == 100
    env.queue.pause(tid)
    env.pages.go.set()
    await wait_state(env.queue, tid, TaskState.PAUSED)
    assert env.rm.snapshot()["used_mb"] == 0
    await settle()
    assert env.pages.ran == [1, 2, 3]
    env.queue.resume(tid)
    await wait_state(env.queue, tid, TaskState.COMPLETED)
    assert env.pages.ran == PAGES  # every page exactly once


async def test_cancel(env: Env) -> None:
    env.pages.hold_at = 3
    tid = env.queue.submit("pages", {}, "background", EST)
    await env.pages.reached.wait()
    env.queue.cancel(tid)
    env.pages.go.set()
    rec = await wait_state(env.queue, tid, TaskState.CANCELLED)
    assert env.pages.ran == [1, 2, 3]  # stopped within one page
    assert rec.finished_at is not None
    assert row(env.db, tid)["state"] == "cancelled"


def _insert(db: AppDB, tid: str, state: str, checkpoint: dict[str, Any] | None) -> None:
    db.execute(
        "INSERT INTO tasks (id, type, params, state, priority, progress, notes, checkpoint, "
        "created_at, estimate) VALUES (?, 'pages', '{}', ?, 'background', 0.5, '[]', ?, ?, ?)",
        (
            tid,
            state,
            None if checkpoint is None else json.dumps(checkpoint),
            "2026-12-01T10:00:00+00:00",
            json.dumps({"memory_mb": 100, "kind": "io", "priority": "background"}),
        ),
    )


async def test_recover_marks_interrupted(env: Env) -> None:
    _insert(env.db, "t-running", "running", {"page": 5})
    _insert(env.db, "t-waiting", "waiting_resources", None)
    _insert(env.db, "t-done", "completed", {"page": 10})
    env.queue.recover()
    assert env.queue.get("t-running").state is TaskState.INTERRUPTED
    assert env.queue.get("t-waiting").state is TaskState.INTERRUPTED
    assert env.queue.get("t-done").state is TaskState.COMPLETED

    rec = env.queue.resume("t-running")
    assert rec.params == {}  # "_checkpoint" stays internal
    await wait_state(env.queue, "t-running", TaskState.COMPLETED)
    assert env.pages.ran == [6, 7, 8, 9, 10]


async def test_failure_records_error(env: Env) -> None:
    async def boom(ctx: TaskContext, params: dict[str, Any]) -> None:
        raise ProviderError("provider.unreachable", "Alpaca could not be reached.")

    env.queue.register("boom", boom)
    tid = env.queue.submit("boom", {}, "background", EST)
    rec = await wait_state(env.queue, tid, TaskState.FAILED)
    assert rec.error is not None and rec.error.code == "provider.unreachable"
    assert json.loads(row(env.db, tid)["error"])["code"] == "provider.unreachable"


async def test_unexpected_exception_gives_generic_error(env: Env) -> None:
    async def boom(ctx: TaskContext, params: dict[str, Any]) -> None:
        raise ZeroDivisionError("secret detail")

    env.queue.register("boom", boom)
    tid = env.queue.submit("boom", {}, "background", EST)
    rec = await wait_state(env.queue, tid, TaskState.FAILED)
    assert rec.error is not None
    assert rec.error.model_dump() == {
        "code": "tasks.failed",
        "message": "The task stopped because of an unexpected error.",
        "hint": "See the engine log for details.",
    }


async def test_unknown_type_and_id(env: Env) -> None:
    with pytest.raises(EngineError) as ei:
        env.queue.submit("nope", {}, "background", EST)
    assert ei.value.code == "tasks.unknown_type" and ei.value.status == 400
    with pytest.raises(NotFound):
        env.queue.pause("missing")


async def test_cancel_while_waiting_for_lease(env: Env) -> None:
    env.pages.hold_at = 1
    first = env.queue.submit("pages", {}, "background", EST)
    await env.pages.reached.wait()

    other_ran = False

    async def other(ctx: TaskContext, params: dict[str, Any]) -> None:
        nonlocal other_ran
        other_ran = True

    env.queue.register("other", other)
    second = env.queue.submit("other", {}, "background", EST)  # economy: 1 background slot
    await wait_state(env.queue, second, TaskState.WAITING_RESOURCES)
    assert env.rm.snapshot()["waiting"] == 1

    rec = env.queue.cancel(second)
    assert rec.state is TaskState.CANCELLED  # immediately
    await settle()
    assert env.rm.snapshot()["waiting"] == 0

    env.pages.go.set()
    await wait_state(env.queue, first, TaskState.COMPLETED)
    assert not other_ran
    assert env.queue.get(second).state is TaskState.CANCELLED


async def test_pause_while_queued(env: Env) -> None:
    tid = env.queue.submit("pages", {}, "background", EST)
    rec = env.queue.pause(tid)
    assert rec.state is TaskState.PAUSED
    await settle()
    assert env.queue.get(tid).state is TaskState.PAUSED
    assert env.rm.snapshot()["used_mb"] == 0
    assert env.pages.ran == []

    assert env.queue.resume(tid).state is TaskState.QUEUED  # never started: re-queued
    await wait_state(env.queue, tid, TaskState.COMPLETED)
    assert env.pages.ran == PAGES


async def test_invalid_transitions(env: Env) -> None:
    tid = env.queue.submit("pages", {}, "background", EST)
    await wait_state(env.queue, tid, TaskState.COMPLETED)
    for action in (env.queue.pause, env.queue.resume, env.queue.cancel):
        with pytest.raises(EngineError) as ei:
            action(tid)
        assert ei.value.code == "tasks.invalid_state" and ei.value.status == 409


async def test_critical_pressure_holds_and_discloses(env: Env) -> None:
    env.pages.hold_at = 3
    tid = env.queue.submit("pages", {}, "background", EST)
    await env.pages.reached.wait()
    env.rm.on_pressure(PressureState.CRITICAL)
    env.pages.go.set()
    await wait_state(env.queue, tid, TaskState.WAITING_RESOURCES)
    assert env.rm.snapshot()["used_mb"] == 100  # held, not released
    env.rm.on_pressure(PressureState.NORMAL)
    await wait_state(env.queue, tid, TaskState.COMPLETED)
    assert env.pages.ran == PAGES
    notes = json.loads(row(env.db, tid)["notes"])
    assert "held for 1s due to memory pressure" in notes
    assert "batches halved due to memory pressure" in notes
    assert len(notes) == len(set(notes))


async def test_pause_during_pressure_hold_discloses_hold(env: Env) -> None:
    env.pages.hold_at = 3
    tid = env.queue.submit("pages", {}, "background", EST)
    await env.pages.reached.wait()
    env.rm.on_pressure(PressureState.CRITICAL)
    env.pages.go.set()
    await wait_state(env.queue, tid, TaskState.WAITING_RESOURCES)
    env.queue.pause(tid)
    await wait_state(env.queue, tid, TaskState.PAUSED)
    assert env.rm.snapshot()["used_mb"] == 0
    notes = json.loads(row(env.db, tid)["notes"])
    assert "held for 1s due to memory pressure" in notes
    env.rm.on_pressure(PressureState.NORMAL)
    env.queue.resume(tid)
    await wait_state(env.queue, tid, TaskState.COMPLETED)
    assert env.pages.ran == PAGES


async def test_cancel_interrupted_task(env: Env) -> None:
    _insert(env.db, "t-old", "running", {"page": 5})
    env.queue.recover()
    rec = env.queue.cancel("t-old")
    assert rec.state is TaskState.CANCELLED
    assert rec.finished_at is not None
    stored = row(env.db, "t-old")
    assert stored["state"] == "cancelled" and stored["finished_at"] is not None
    assert env.pages.ran == []


async def test_shutdown_marks_running_interrupted(env: Env) -> None:
    env.pages.hold_at = 3  # never released: the handler ignores the cancel token
    tid = env.queue.submit("pages", {}, "background", EST)
    await env.pages.reached.wait()
    await env.queue.shutdown(timeout_s=0.05, grace_s=0.5)
    rec = env.queue.get(tid)
    assert rec.state is TaskState.INTERRUPTED
    assert rec.finished_at is None
    assert env.rm.snapshot()["used_mb"] == 0
    with pytest.raises(EngineError):
        env.queue.submit("pages", {}, "background", EST)


async def test_shutdown_calls_on_cancel_only_for_tasks_that_did_not_stop(env: Env) -> None:
    calls: list[int] = []
    await env.queue.shutdown(timeout_s=0.05, on_cancel=lambda: calls.append(1))
    assert calls == []  # nothing was running

    env2 = TaskQueue(env.db, env.rm, env.bus, {"pages": env.pages})
    env.pages.hold_at = 3  # holds, ignoring the cancel token
    tid = env2.submit("pages", {}, "background", EST)
    await env.pages.reached.wait()
    await env2.shutdown(timeout_s=0.05, grace_s=0.5, on_cancel=lambda: calls.append(2))
    assert calls == [2]  # before the cancel, so blocking work can be interrupted
    assert env2.get(tid).state is TaskState.INTERRUPTED


async def test_shutdown_at_checkpoint_keeps_checkpoint(env: Env) -> None:
    env.pages.hold_at = 3
    tid = env.queue.submit("pages", {}, "background", EST)
    await env.pages.reached.wait()
    stopping = asyncio.create_task(env.queue.shutdown(timeout_s=2))
    await settle()
    env.pages.go.set()  # reaches its checkpoint and stops there
    await stopping
    assert env.queue.get(tid).state is TaskState.INTERRUPTED
    assert json.loads(row(env.db, tid)["checkpoint"]) == {"page": 3}
    assert env.pages.ran == [1, 2, 3]


async def test_signal_shutdown_stops_tasks_at_their_next_checkpoint(env: Env) -> None:
    env.pages.hold_at = 3
    tid = env.queue.submit("pages", {}, "background", EST)
    await env.pages.reached.wait()
    env.queue.signal_shutdown()  # sync; called as soon as shutdown is requested
    with pytest.raises(EngineError):
        env.queue.submit("pages", {}, "background", EST)
    env.pages.go.set()
    await wait_state(env.queue, tid, TaskState.INTERRUPTED)
    assert env.pages.ran == [1, 2, 3]
    assert env.rm.snapshot()["used_mb"] == 0


async def test_progress_is_throttled(env: Env) -> None:
    published: list[tuple[str, dict[str, Any]]] = []
    original = env.bus.publish

    def spy(type_: str, data: dict[str, Any]) -> None:
        published.append((type_, data))
        original(type_, data)

    env.bus.publish = spy  # type: ignore[method-assign]

    async def chatty(ctx: TaskContext, params: dict[str, Any]) -> None:
        for i in range(200):
            ctx.progress(i / 400, f"row {i}")
        await ctx.checkpoint({"i": 200})

    env.queue.register("chatty", chatty)
    tid = env.queue.submit("chatty", {}, "background", EST)
    await wait_state(env.queue, tid, TaskState.COMPLETED)
    progress = [d for t, d in published if t == "task.progress"]
    assert 1 <= len(progress) <= 3
    assert progress[-1] == {"id": tid, "progress": 1.0, "message": "row 199"}


async def test_handler_interrupts_then_resumes_from_checkpoint(env: Env) -> None:
    seen: list[dict[str, Any] | None] = []

    async def flaky(ctx: TaskContext, params: dict[str, Any]) -> None:
        seen.append(params.get("_checkpoint"))
        await ctx.checkpoint({"page": 1})
        if len(seen) == 1:
            raise TaskInterrupted("Stopped: the connection dropped.")

    env.queue.register("flaky", flaky)
    tid = env.queue.submit("flaky", {}, "background", EST)
    rec = await wait_state(env.queue, tid, TaskState.INTERRUPTED)
    assert rec.notes == ["Stopped: the connection dropped."]
    assert rec.error is None and rec.finished_at is None
    assert env.rm.snapshot()["used_mb"] == 0
    env.queue.resume(tid)
    await wait_state(env.queue, tid, TaskState.COMPLETED)
    assert seen == [None, {"page": 1}]


async def test_prune_keeps_active_and_recent(env: Env) -> None:
    def put(tid: str, state: str, created: datetime) -> None:
        _insert(env.db, tid, state, None)
        env.db.execute(
            "UPDATE tasks SET created_at = ?, finished_at = ? WHERE id = ?",
            (created.isoformat(), created.isoformat(), tid),
        )

    now = datetime.now(UTC)
    put("old-completed", "completed", now - timedelta(days=31))
    put("old-failed", "failed", now - timedelta(days=45))
    put("old-cancelled", "cancelled", now - timedelta(days=40))
    put("recent-completed", "completed", now - timedelta(days=1))
    put("old-interrupted", "interrupted", now - timedelta(days=60))
    assert env.queue.prune_finished(TASK_RETENTION_DAYS) == 3
    left = {r["id"] for r in env.db.execute("SELECT id FROM tasks")}
    assert left == {"recent-completed", "old-interrupted"}
