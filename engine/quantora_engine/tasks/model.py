"""Task states, the cooperative cancel token and the task record the API returns."""

from enum import StrEnum
from typing import Any

from pydantic import BaseModel


class TaskState(StrEnum):
    QUEUED = "queued"
    WAITING_RESOURCES = "waiting_resources"
    RUNNING = "running"
    PAUSED = "paused"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"
    INTERRUPTED = "interrupted"
    AWAITING_CONFIRMATION = "awaiting_confirmation"  # parked until the user confirms

    @property
    def finished(self) -> bool:
        return self in _FINISHED


_FINISHED = frozenset({TaskState.COMPLETED, TaskState.FAILED, TaskState.CANCELLED})


class TaskCancelled(Exception):
    """Raised at a checkpoint once the task's token is cancelled."""


class TaskInterrupted(Exception):
    """Raised by a handler to stop as `interrupted`: resumable from its last checkpoint.

    For stops the user can fix and retry (offline mode, a dropped connection). `note` is
    added to the task's notes so the UI can say why it stopped.
    """

    def __init__(self, note: str) -> None:
        super().__init__(note)
        self.note = note


class CancelToken:
    """Cooperative stop flags, checked by the task at every checkpoint."""

    def __init__(self) -> None:
        self._cancelled = False
        self._paused = False
        self._reason: str | None = None

    def cancel(self, reason: str) -> None:
        if not self._cancelled:
            self._cancelled = True
            self._reason = reason

    def pause(self) -> None:
        self._paused = True

    def resume(self) -> None:
        self._paused = False

    @property
    def cancelled(self) -> bool:
        return self._cancelled

    @property
    def paused(self) -> bool:
        return self._paused

    @property
    def reason(self) -> str | None:
        return self._reason


class TaskError(BaseModel):
    code: str
    message: str
    hint: str | None = None


class TaskRecord(BaseModel):
    """A task as the API shows it. Times are epoch milliseconds (UTC)."""

    id: str
    type: str
    params: dict[str, Any]
    state: TaskState
    priority: str
    progress: float
    notes: list[str]
    error: TaskError | None
    created_at: int
    started_at: int | None
    finished_at: int | None
    result: dict[str, Any] | None = None  # what the task produced, e.g. an import report


class TaskPage(BaseModel):
    """One page of the task list; `total` counts every task matching the filters."""

    items: list[TaskRecord]
    total: int
