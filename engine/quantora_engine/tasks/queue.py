"""TaskQueue: persistent background tasks, gated by ResourceManager leases.

Each task runs as its own asyncio task on the engine's event loop; the ResourceManager
decides how many run at once through its leases. Every state change is written to the
`tasks` table and published as `task.state`.

A handler does its work in pages and calls `await ctx.checkpoint(state)` between pages.
The checkpoint is where pause, cancel and memory-pressure holds take effect, so a handler
must be able to continue from the last state it checkpointed.

Waits for a lease, for resume after a pause, or for pressure to ease are *interruptible*:
pause/resume/cancel cut them short by cancelling the task's asyncio task, which the wait
turns back into an ordinary re-check of the cancel token. All methods must be called on
the event loop thread.
"""

import asyncio
import json
import logging
import sqlite3
import time
import uuid
from collections.abc import Awaitable, Callable, Sequence
from contextlib import AbstractAsyncContextManager
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any, TypeVar

from quantora_engine.api.events import EventBus
from quantora_engine.core.errors import (
    EngineError,
    InvalidTaskState,
    NotAwaitingConfirmation,
    NotFound,
    ShuttingDown,
    UnknownTaskType,
)
from quantora_engine.resources.manager import Lease, ResourceEstimate, ResourceManager
from quantora_engine.store.sqlite import AppDB
from quantora_engine.tasks.model import (
    CancelToken,
    TaskCancelled,
    TaskError,
    TaskInterrupted,
    TaskRecord,
    TaskState,
)

log = logging.getLogger(__name__)

T = TypeVar("T")

_FINISHED_STATES = ("completed", "failed", "cancelled")
TASK_RETENTION_DAYS = 30  # finished tasks older than this are pruned at start
PROGRESS_INTERVAL_S = 0.25  # at most 4 progress events per second per task
CHECKPOINT_PARAM = "_checkpoint"
SHUTDOWN_REASON = "The engine is shutting down."
CANCEL_REASON = "Cancelled by the user."
UNEXPECTED_ERROR: dict[str, str | None] = {
    "code": "tasks.failed",
    "message": "The task stopped because of an unexpected error.",
    "hint": "See the engine log for details.",
}

_PAUSABLE = frozenset({TaskState.QUEUED, TaskState.WAITING_RESOURCES, TaskState.RUNNING})
_CANCELLABLE = _PAUSABLE | {TaskState.PAUSED, TaskState.AWAITING_CONFIRMATION}
_RESTARTABLE = frozenset({TaskState.INTERRUPTED, TaskState.PAUSED})
_ACTIVE = (
    TaskState.QUEUED.value,
    TaskState.WAITING_RESOURCES.value,
    TaskState.RUNNING.value,
    TaskState.PAUSED.value,
)
_UNFINISHED = (*_ACTIVE, TaskState.AWAITING_CONFIRMATION.value, TaskState.INTERRUPTED.value)
_ORPHANED = (
    TaskState.QUEUED.value,
    TaskState.WAITING_RESOURCES.value,
    TaskState.RUNNING.value,
    TaskState.AWAITING_CONFIRMATION.value,
)


class _Interrupted(Exception):
    """An interruptible wait was cut short by pause, resume or cancel."""


def _now() -> datetime:
    return datetime.now(UTC)


def _ms(ts: datetime | None) -> int | None:
    return None if ts is None else int(ts.timestamp() * 1000)


def _iso(ts: datetime | None) -> str | None:
    return None if ts is None else ts.isoformat()


def _parse_ts(text: str | None) -> datetime | None:
    return None if text is None else datetime.fromisoformat(text)


def _json(value: Any) -> str | None:
    return None if value is None else json.dumps(value)


def _unjson(text: str | None) -> Any:
    return None if text is None else json.loads(text)


@dataclass(eq=False)
class _Run:
    """One task, as held in memory while this process drives it (or loaded from its row)."""

    id: str
    type: str
    params: dict[str, Any]
    priority: str
    estimate: ResourceEstimate
    created_at: datetime
    state: TaskState = TaskState.QUEUED
    progress: float = 0.0
    message: str = ""
    notes: list[str] = field(default_factory=list)
    error: dict[str, Any] | None = None
    result: dict[str, Any] | None = None
    checkpoint: dict[str, Any] | None = None
    started_at: datetime | None = None
    finished_at: datetime | None = None
    # Live-only fields.
    token: CancelToken = field(default_factory=CancelToken)
    task: "asyncio.Task[None] | None" = None
    lease_cm: AbstractAsyncContextManager[Lease] | None = None
    lease: Lease | None = None
    handler_started: bool = False
    confirmed: bool = False
    waiting: bool = False  # parked in an interruptible wait
    interrupt_pending: bool = False
    stopping_for_shutdown: bool = False
    emitted_at: float = float("-inf")
    emitted: tuple[float, str] | None = None


class TaskContext:
    """What a handler gets: its lease, its cancel token, checkpoints, progress and notes."""

    def __init__(self, queue: "TaskQueue", run: _Run) -> None:
        self._queue = queue
        self._run = run

    @property
    def lease(self) -> Lease:
        if self._run.lease is None:
            raise RuntimeError("The task holds no lease outside its running state.")
        return self._run.lease

    @property
    def task_id(self) -> str:
        return self._run.id

    @property
    def token(self) -> CancelToken:
        return self._run.token

    async def checkpoint(self, state: dict[str, Any], *, save: bool = True) -> None:
        """Save `state`; then stop if cancelled, sit out a pause or a memory-pressure hold.

        With `save=False` the state is kept in memory only (the next state change, such as a
        pause, an interruption or the end, writes it, and so does the next `save=True`
        checkpoint): for handlers whose state is large and rewritten every page.

        Raises `TaskCancelled` when the task should stop. Returns once it may continue.
        """
        await self._queue._checkpoint(self._run, state, save)

    def progress(self, frac: float, msg: str = "") -> None:
        self._queue._progress(self._run, frac, msg)

    def set_result(self, result: dict[str, Any]) -> None:
        """Store what the task produced (JSON-able); `GET /tasks/{id}` returns it."""
        self._run.result = dict(result)
        self._queue._save(self._run)

    async def wait_for_confirmation(self, result: dict[str, Any]) -> None:
        """Park the task until `TaskQueue.confirm()`, showing `result` meanwhile.

        The lease is released while waiting and taken again on confirmation. Raises
        `TaskCancelled` if the task is cancelled (or the engine stops) while waiting.
        """
        await self._queue._await_confirmation(self._run, result)

    def note(self, text: str) -> None:
        if text not in self._run.notes:
            self._run.notes.append(text)

    def drop_note(self, text: str) -> None:
        """Take back a note (the task's own or its lease's) that turned out not to apply."""
        for notes in (self._run.notes, self._run.lease.notes if self._run.lease else []):
            while text in notes:
                notes.remove(text)


TaskHandler = Callable[[TaskContext, dict[str, Any]], Awaitable[None]]


class TaskQueue:
    def __init__(
        self,
        app_db: AppDB,
        rm: ResourceManager,
        bus: EventBus,
        handlers: dict[str, TaskHandler],
    ) -> None:
        self._db = app_db
        self._rm = rm
        self._bus = bus
        self._handlers = dict(handlers)
        self._not_resumable: set[str] = set()
        self._runs: dict[str, _Run] = {}
        self._tasks: set[asyncio.Task[None]] = set()
        self._closing = False

    def register(self, type_: str, handler: TaskHandler, *, resumable: bool = True) -> None:
        self._handlers[type_] = handler
        if resumable:
            self._not_resumable.discard(type_)
        else:
            self._not_resumable.add(type_)

    # -- public API --------------------------------------------------------

    def submit(
        self, type_: str, params: dict[str, Any], priority: str, estimate: ResourceEstimate
    ) -> str:
        self._check_startable(type_)
        run = _Run(
            id=uuid.uuid4().hex,
            type=type_,
            params=dict(params),
            priority=priority,
            estimate=estimate,
            created_at=_now(),
        )
        self._insert(run)
        self._start(run)
        self._publish_state(run)
        return run.id

    def active(self, type_: str) -> list[TaskRecord]:
        """Tasks of `type_` that are queued, waiting for resources, running or paused."""
        marks = ",".join("?" * len(_ACTIVE))
        rows = self._db.execute(
            f"SELECT * FROM tasks WHERE type = ? AND state IN ({marks}) ORDER BY created_at, rowid",
            (type_, *_ACTIVE),
        )
        records = []
        for row in rows:
            run = self._runs.get(row["id"])
            records.append(self._record(run if run is not None else self._from_row(row)))
        return [r for r in records if r.state.value in _ACTIVE]

    def unfinished_with(self, key: str, value: object) -> list[str]:
        """Ids of tasks not yet finished (including paused, awaiting confirmation and
        interrupted ones) whose params have `key` equal to `value`."""
        marks = ",".join("?" * len(_UNFINISHED))
        rows = self._db.execute(f"SELECT * FROM tasks WHERE state IN ({marks})", _UNFINISHED)
        ids = []
        for row in rows:
            run = self._runs.get(row["id"]) or self._from_row(row)
            if run.params.get(key) == value and run.state.value in _UNFINISHED:
                ids.append(run.id)
        return ids

    async def stop_tasks(self, task_ids: list[str], timeout_s: float) -> bool:
        """Cancel these tasks and wait up to `timeout_s` for every one of them to stop
        running (a running one stops at its next checkpoint). True if they all stopped;
        tasks that already finished are skipped."""
        for task_id in task_ids:
            try:
                self.cancel(task_id)
            except (InvalidTaskState, NotFound):
                pass  # finished (or gone) meanwhile
        pending = [
            run.task
            for task_id in task_ids
            if (run := self._runs.get(task_id)) is not None
            and run.task is not None
            and not run.task.done()
        ]
        if not pending:
            return True
        _, still_running = await asyncio.wait(pending, timeout=timeout_s)
        return not still_running

    def get(self, task_id: str) -> TaskRecord:
        run = self._runs.get(task_id)
        return self._record(run if run is not None else self._load(task_id))

    def page(
        self,
        states: Sequence[str] = (),
        task_type: str | None = None,
        limit: int = 100,
        offset: int = 0,
    ) -> tuple[list[TaskRecord], int]:
        """One page of tasks, newest first, plus the total that match the filters."""
        where: list[str] = []
        args: list[Any] = []
        if states:
            where.append(f"state IN ({','.join('?' * len(states))})")
            args.extend(states)
        if task_type is not None:
            where.append("type = ?")
            args.append(task_type)
        clause = f" WHERE {' AND '.join(where)}" if where else ""
        total = self._db.execute(f"SELECT COUNT(*) AS n FROM tasks{clause}", tuple(args))[0]["n"]
        rows = self._db.execute(
            f"SELECT * FROM tasks{clause} ORDER BY created_at DESC, rowid DESC LIMIT ? OFFSET ?",
            (*args, limit, offset),
        )
        records = []
        for row in rows:
            run = self._runs.get(row["id"])
            records.append(self._record(run if run is not None else self._from_row(row)))
        return records, int(total)

    def list(self) -> list[TaskRecord]:
        rows = self._db.execute("SELECT * FROM tasks ORDER BY created_at DESC, rowid DESC")
        records = []
        for row in rows:
            run = self._runs.get(row["id"])
            records.append(self._record(run if run is not None else self._from_row(row)))
        return records

    def prune_finished(self, older_than_days: int) -> int:
        """Delete completed, failed and cancelled tasks created before the cutoff. Safe from
        a worker thread: it only touches the database, and finished tasks are not live runs."""
        cutoff = (datetime.now(UTC) - timedelta(days=older_than_days)).isoformat()
        marks = ",".join("?" * len(_FINISHED_STATES))
        with self._db.tx() as conn:
            return conn.execute(
                f"DELETE FROM tasks WHERE state IN ({marks}) AND created_at < ?",
                (*_FINISHED_STATES, cutoff),
            ).rowcount

    def forget_finished(self, type_: str, params: dict[str, Any]) -> int:
        """Delete finished or interrupted tasks of `type_` whose params include every item of
        `params` (follow syncs keep one row per dataset). Live runs are never touched.
        Call on the event loop thread."""
        states = (*_FINISHED_STATES, "interrupted")
        marks = ",".join("?" * len(states))
        rows = self._db.execute(
            f"SELECT id, params FROM tasks WHERE type = ? AND state IN ({marks})",
            (type_, *states),
        )
        doomed = [
            row["id"]
            for row in rows
            if row["id"] not in self._runs and params.items() <= json.loads(row["params"]).items()
        ]
        if not doomed:
            return 0
        with self._db.tx() as conn:
            ids = [(i,) for i in doomed]
            return conn.executemany("DELETE FROM tasks WHERE id = ?", ids).rowcount

    def pause(self, task_id: str) -> TaskRecord:
        run = self._live(task_id, _PAUSABLE, "paused")
        if not run.token.paused:
            run.token.pause()
            if run.lease is None:  # queued or waiting for a lease: nothing to give back
                self._set_state(run, TaskState.PAUSED)
            self._interrupt(run)  # e.g. held for memory pressure: release at the checkpoint
        return self._record(run)

    def resume(self, task_id: str) -> TaskRecord:
        run = self._runs.get(task_id)
        if run is not None:
            if run.state is not TaskState.PAUSED:
                raise self._invalid(run.state, "resumed")
            run.token.resume()
            if not run.handler_started:
                self._set_state(run, TaskState.QUEUED)
            self._interrupt(run)
            return self._record(run)
        stored = self._load(task_id)
        if stored.state not in _RESTARTABLE:
            raise self._invalid(stored.state, "resumed")
        if stored.type in self._not_resumable:
            raise InvalidTaskState(
                "This task stopped, so it can't be resumed.",
                "Run it again.",
            )
        return self._restart(stored)

    def cancel(self, task_id: str) -> TaskRecord:
        run = self._runs.get(task_id)
        if run is None:
            stored = self._load(task_id)
            if stored.state not in _RESTARTABLE:  # paused before a restart, or interrupted
                raise self._invalid(stored.state, "cancelled")
            self._finish(stored, TaskState.CANCELLED)
            return self._record(stored)
        if run.state not in _CANCELLABLE:
            raise self._invalid(run.state, "cancelled")
        run.token.cancel(CANCEL_REASON)
        if run.lease is None:  # queued, waiting for a lease or paused: stop right away
            self._finish(run, TaskState.CANCELLED)
        self._interrupt(run)
        return self._record(run)

    def confirm(self, task_id: str) -> TaskRecord:
        """Let a task that is awaiting confirmation carry on."""
        run = self._runs.get(task_id)
        if run is None:
            self._load(task_id)  # NotFound for an unknown id
        if run is None or run.state is not TaskState.AWAITING_CONFIRMATION or run.confirmed:
            raise NotAwaitingConfirmation(
                "This task isn't waiting for confirmation.",
                hint="Refresh the task list to see its current state.",
            )
        run.confirmed = True
        self._set_state(run, TaskState.WAITING_RESOURCES)
        self._interrupt(run)
        return self._record(run)

    def recover(self) -> None:
        """At startup: tasks a previous process left in flight become `interrupted`."""
        marks = ",".join("?" * len(_ORPHANED))
        rows = self._db.execute(f"SELECT * FROM tasks WHERE state IN ({marks})", _ORPHANED)
        for row in rows:
            run = self._from_row(row)
            run.state = TaskState.INTERRUPTED
            self._save(run)
            self._publish_state(run)
        if rows:
            log.info("Marked %d unfinished task(s) as interrupted.", len(rows))

    def signal_shutdown(self) -> None:
        """Stop accepting work and ask every task to stop at its next checkpoint.

        Sync and cheap, so it can run as soon as shutdown is requested, while the HTTP
        server is still draining. Idempotent.
        """
        self._closing = True
        for run in list(self._runs.values()):
            if not run.token.cancelled:
                run.stopping_for_shutdown = True
                run.token.cancel(SHUTDOWN_REASON)
            self._interrupt(run)

    async def shutdown(
        self,
        timeout_s: float = 5.0,
        grace_s: float = 0.5,
        on_cancel: Callable[[], object] | None = None,
    ) -> bool:
        """Signal shutdown, give tasks `timeout_s` to stop at a checkpoint, then cancel the
        rest and give them `grace_s` to unwind. Returns False when some task did not stop
        within `timeout_s` (it was cancelled), True otherwise.

        `on_cancel` runs just before that cancel, only if some task is still running: it
        can interrupt blocking work their worker threads are doing (a cancel can't).

        Tasks that were queued, waiting or running end `interrupted` (resumable after a
        restart); paused tasks stay paused. Every lease is released. Idempotent.
        """
        self.signal_shutdown()
        runs = list(self._runs.values())
        tasks = [r.task for r in runs if r.task is not None and not r.task.done()]
        in_time = True
        if tasks:
            _, pending = await asyncio.wait(tasks, timeout=timeout_s)
            in_time = not pending
            if pending and on_cancel is not None:
                try:
                    on_cancel()
                except Exception:
                    log.exception("Interrupting the tasks' blocking work failed.")
            for task in pending:
                task.cancel()
            if pending:
                _, stuck = await asyncio.wait(pending, timeout=grace_s)
                if stuck:
                    log.error("%d task(s) ignored cancellation at shutdown.", len(stuck))
        for run in list(self._runs.values()):  # only tasks that never unwound
            await self._release_lease(run)
            self._end(run, self._stopped_state(run))
            self._runs.pop(run.id, None)
        return in_time

    # -- driving a task ----------------------------------------------------

    def _check_startable(self, type_: str) -> None:
        if self._closing:
            raise ShuttingDown(
                "The engine is shutting down, so the task was not started.",
                hint="Try again once Quantora has restarted.",
            )
        if type_ not in self._handlers:
            raise UnknownTaskType(f"The engine does not know how to run a '{type_}' task.")

    def _start(self, run: _Run) -> None:
        task = asyncio.get_running_loop().create_task(self._drive(run), name=f"task-{run.id}")
        run.task = task
        self._runs[run.id] = run
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    def _restart(self, stored: _Run) -> TaskRecord:
        """Run an interrupted (or restart-paused) task again from its stored checkpoint."""
        self._check_startable(stored.type)
        params = {**stored.params, CHECKPOINT_PARAM: stored.checkpoint}
        run = _Run(
            id=stored.id,
            type=stored.type,
            params=params,
            priority=stored.priority,
            estimate=stored.estimate,
            created_at=stored.created_at,
            progress=stored.progress,
            notes=list(stored.notes),
            checkpoint=stored.checkpoint,
            started_at=stored.started_at,
        )
        self._save(run)
        self._start(run)
        self._publish_state(run)
        return self._record(run)

    async def _drive(self, run: _Run) -> None:
        handler = self._handlers[run.type]
        outcome: tuple[TaskState, dict[str, Any] | None] = (TaskState.INTERRUPTED, None)
        try:
            await self._acquire(run)
            run.handler_started = True
            await handler(TaskContext(self, run), run.params)
            outcome = (TaskState.COMPLETED, None)
        except TaskCancelled:
            outcome = (self._stopped_state(run), None)
        except TaskInterrupted as exc:
            if run.token.cancelled:  # cancel (or shutdown) asked for first: honour it
                outcome = (self._stopped_state(run), None)
            else:
                if exc.note not in run.notes:
                    run.notes.append(exc.note)
                outcome = (TaskState.INTERRUPTED, None)
        except EngineError as exc:
            outcome = (TaskState.FAILED, exc.to_dict())
        except asyncio.CancelledError:  # hard stop at shutdown
            outcome = (self._stopped_state(run), None)
            raise
        except Exception:
            log.exception("Task %s (%s) failed.", run.id, run.type)
            outcome = (TaskState.FAILED, dict(UNEXPECTED_ERROR))
        finally:
            await self._release_lease(run)
            self._runs.pop(run.id, None)
            self._end(run, *outcome)

    async def _acquire(self, run: _Run) -> None:
        """Wait out a pause, then wait for a lease. Raises TaskCancelled if cancelled."""
        while True:
            if run.token.cancelled:
                raise TaskCancelled(run.token.reason)
            if run.token.paused:
                self._set_state(run, TaskState.PAUSED)
                never: asyncio.Future[None] = asyncio.get_running_loop().create_future()
                try:
                    await self._interruptible(run, never)
                except _Interrupted:
                    pass
                continue
            self._set_state(run, TaskState.WAITING_RESOURCES)
            cm = self._rm.lease(run.estimate)
            try:
                lease = await self._interruptible(run, cm.__aenter__())
            except _Interrupted:
                continue
            run.lease_cm, run.lease = cm, lease
            self._set_state(run, TaskState.RUNNING)
            return

    async def _checkpoint(self, run: _Run, state: dict[str, Any], save: bool = True) -> None:
        run.checkpoint = dict(state)
        self._merge_lease_notes(run)
        if save:
            self._save(run)
        while True:
            if run.token.cancelled:
                raise TaskCancelled(run.token.reason)
            if run.token.paused:
                await self._release_lease(run)
                self._flush_progress(run)
                await self._acquire(run)
                return
            lease = run.lease
            if lease is None or not lease.should_yield():
                return
            self._set_state(run, TaskState.WAITING_RESOURCES)  # held for memory pressure
            try:
                await self._interruptible(run, lease.wait_resume())
            except _Interrupted:
                continue
            self._merge_lease_notes(run)
            self._set_state(run, TaskState.RUNNING)

    async def _await_confirmation(self, run: _Run, result: dict[str, Any]) -> None:
        run.result = dict(result)
        run.confirmed = False
        await self._release_lease(run)
        self._flush_progress(run)
        self._set_state(run, TaskState.AWAITING_CONFIRMATION)
        self._save(run)
        while not run.confirmed:
            if run.token.cancelled:
                raise TaskCancelled(run.token.reason)
            never: asyncio.Future[None] = asyncio.get_running_loop().create_future()
            try:
                await self._interruptible(run, never)
            except _Interrupted:
                pass
        await self._acquire(run)

    async def _interruptible(self, run: _Run, aw: Awaitable[T]) -> T:
        run.waiting = True
        try:
            return await aw
        except asyncio.CancelledError:
            task = asyncio.current_task()
            if run.interrupt_pending and task is not None:
                run.interrupt_pending = False
                if task.uncancel() == 0:  # ours alone, not a real cancellation too
                    raise _Interrupted from None
            raise
        finally:
            run.waiting = False

    def _interrupt(self, run: _Run) -> None:
        if run.waiting and not run.interrupt_pending and run.task is not None:
            run.interrupt_pending = True
            run.task.cancel()

    async def _release_lease(self, run: _Run) -> None:
        cm = run.lease_cm
        if cm is None:
            return
        self._merge_lease_notes(run)
        run.lease_cm = run.lease = None
        await cm.__aexit__(None, None, None)

    def _merge_lease_notes(self, run: _Run) -> None:
        if run.lease is not None:
            for note in run.lease.notes:
                if note not in run.notes:
                    run.notes.append(note)

    def _stopped_state(self, run: _Run) -> TaskState:
        """The state for a task stopped by cancel or shutdown."""
        if not run.stopping_for_shutdown:
            return TaskState.CANCELLED
        return TaskState.PAUSED if run.state is TaskState.PAUSED else TaskState.INTERRUPTED

    # -- state, progress and persistence ----------------------------------

    def _invalid(self, state: TaskState, action: str) -> InvalidTaskState:
        return InvalidTaskState(
            f"This task is {state.value.replace('_', ' ')}, so it can't be {action}.",
            hint="Refresh the task list to see its current state.",
        )

    def _live(self, task_id: str, allowed: frozenset[TaskState], action: str) -> _Run:
        run = self._runs.get(task_id)
        if run is None:
            raise self._invalid(self._load(task_id).state, action)
        if run.state not in allowed:
            raise self._invalid(run.state, action)
        return run

    def _set_state(self, run: _Run, state: TaskState) -> None:
        if run.state is state or run.state.finished:
            return
        run.state = state
        if state is TaskState.RUNNING and run.started_at is None:
            run.started_at = _now()
        self._save(run)
        self._publish_state(run)

    def _finish(self, run: _Run, state: TaskState, error: dict[str, Any] | None = None) -> None:
        if run.state.finished:
            return
        run.error = error
        run.finished_at = _now()
        if state is TaskState.COMPLETED:
            run.progress = 1.0
        self._flush_progress(run)
        self._set_state(run, state)

    def _end(self, run: _Run, state: TaskState, error: dict[str, Any] | None = None) -> None:
        """Record how the driver finished: a final state, or still paused after shutdown."""
        if state.finished:
            self._finish(run, state, error)
        elif run.state is state:
            self._flush_progress(run)
            self._save(run)
        else:
            self._flush_progress(run)
            self._set_state(run, state)

    def _progress(self, run: _Run, frac: float, msg: str) -> None:
        run.progress = min(max(float(frac), 0.0), 1.0)
        run.message = msg
        if run.progress >= 1.0 or time.monotonic() - run.emitted_at >= PROGRESS_INTERVAL_S:
            self._emit_progress(run)

    def _flush_progress(self, run: _Run) -> None:
        if run.emitted is not None and run.emitted != (run.progress, run.message):
            self._emit_progress(run)
        elif run.emitted is None and run.progress > 0:
            self._emit_progress(run)

    def _emit_progress(self, run: _Run) -> None:
        run.emitted_at = time.monotonic()
        run.emitted = (run.progress, run.message)
        data = {"id": run.id, "progress": run.progress, "message": run.message}
        self._bus.publish("task.progress", data)

    def _publish_state(self, run: _Run) -> None:
        self._bus.publish("task.state", self._record(run).model_dump(mode="json"))

    def _record(self, run: _Run) -> TaskRecord:
        created_at = _ms(run.created_at)
        assert created_at is not None
        return TaskRecord(
            id=run.id,
            type=run.type,
            params={k: v for k, v in run.params.items() if not k.startswith("_")},
            state=run.state,
            priority=run.priority,
            progress=run.progress,
            notes=list(run.notes),
            error=None if run.error is None else TaskError.model_validate(run.error),
            result=None if run.result is None else dict(run.result),
            created_at=created_at,
            started_at=_ms(run.started_at),
            finished_at=_ms(run.finished_at),
        )

    def _load(self, task_id: str) -> _Run:
        rows = self._db.execute("SELECT * FROM tasks WHERE id = ?", (task_id,))
        if not rows:
            raise NotFound("That task doesn't exist.", hint="Refresh the task list.")
        return self._from_row(rows[0])

    def _from_row(self, row: sqlite3.Row) -> _Run:
        est = _unjson(row["estimate"]) or {}
        return _Run(
            id=row["id"],
            type=row["type"],
            params=_unjson(row["params"]) or {},
            priority=row["priority"] or "background",
            estimate=ResourceEstimate(
                memory_mb=int(est.get("memory_mb", 0)),
                kind=est.get("kind", "io"),
                priority=est.get("priority", "background"),
            ),
            created_at=_parse_ts(row["created_at"]) or _now(),
            state=TaskState(row["state"]),
            progress=float(row["progress"] or 0.0),
            notes=list(_unjson(row["notes"]) or []),
            error=_unjson(row["error"]),
            result=_unjson(row["result"]),
            checkpoint=_unjson(row["checkpoint"]),
            started_at=_parse_ts(row["started_at"]),
            finished_at=_parse_ts(row["finished_at"]),
        )

    def _columns(self, run: _Run) -> dict[str, Any]:
        stored_params = {k: v for k, v in run.params.items() if k != CHECKPOINT_PARAM}
        return {
            "id": run.id,
            "type": run.type,
            "params": json.dumps(stored_params),
            "state": run.state.value,
            "priority": run.priority,
            "progress": run.progress,
            "notes": json.dumps(run.notes),
            "error": _json(run.error),
            "result": _json(run.result),
            "checkpoint": _json(run.checkpoint),
            "created_at": _iso(run.created_at),
            "started_at": _iso(run.started_at),
            "finished_at": _iso(run.finished_at),
            "estimate": json.dumps(asdict(run.estimate)),
        }

    def _insert(self, run: _Run) -> None:
        cols = self._columns(run)
        names = ", ".join(cols)
        marks = ", ".join(f":{c}" for c in cols)
        self._db.execute(f"INSERT INTO tasks ({names}) VALUES ({marks})", cols)

    def _save(self, run: _Run) -> None:
        cols = self._columns(run)
        sets = ", ".join(f"{c} = :{c}" for c in cols if c != "id")
        self._db.execute(f"UPDATE tasks SET {sets} WHERE id = :id", cols)
