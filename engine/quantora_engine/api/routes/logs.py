import os
from pathlib import Path
from typing import Annotated, BinaryIO

from fastapi import APIRouter, Query, Response
from pydantic import BaseModel, ValidationError

from quantora_engine.api.deps import Ctx
from quantora_engine.core.logging import ENGINE_LOG_BACKUPS, ENGINE_LOG_NAME

router = APIRouter(tags=["logs"])

READ_LIMIT = 256 * 1024
ENTRY_LIMIT = 2_000


class _LogRecord(BaseModel):
    ts: str
    level: str
    logger: str
    msg: str
    exc: str | None = None


class EngineLogEntry(_LogRecord):
    id: str


class EngineLogPage(BaseModel):
    cursor: str | None
    reset: bool
    entries: list[EngineLogEntry]


def _clip(value: str, length: int) -> str:
    return value if len(value) <= length else value[:length] + "…"


def _read_entries(
    file: BinaryIO, identity: str, start: int, end: int, limit: int
) -> tuple[int, list[EngineLogEntry]]:
    if start == end:
        return start, []
    # Include the preceding byte so a bounded snapshot can detect a partial first line.
    probe = int(start > 0)
    file.seek(start - probe)
    data = file.read(end - start + probe)
    offset = start - probe
    complete = data.rfind(b"\n")
    if complete < 0:
        return 0, []
    next_offset = offset + complete + 1
    # Skip an incomplete first line and an incomplete final write. Parse newest first.
    first = data.find(b"\n") + 1 if probe else 0
    if first > complete:
        return next_offset, []
    entries: list[EngineLogEntry] = []
    line_end = next_offset
    for line in reversed(data[first:complete].split(b"\n")):
        entry_id = f"{identity}:{line_end}"
        line_end -= len(line) + 1
        try:
            record = _LogRecord.model_validate_json(line)
        except ValidationError:
            continue
        entries.append(
            EngineLogEntry(
                id=entry_id,
                ts=_clip(record.ts, 64),
                level=_clip(record.level, 32),
                logger=_clip(record.logger, 256),
                msg=_clip(record.msg, 2_048),
                exc=_clip(record.exc, 4_096) if record.exc is not None else None,
            )
        )
        if len(entries) == limit:
            break
    return next_offset, entries


def _file_identity(file: BinaryIO) -> tuple[str, int]:
    stat = os.fstat(file.fileno())
    return f"{stat.st_dev:x}.{stat.st_ino:x}", stat.st_size


def _read_logs(directory: Path, cursor: str | None) -> EngineLogPage:
    path = directory / ENGINE_LOG_NAME
    try:
        file = path.open("rb")
    except FileNotFoundError:
        return EngineLogPage(cursor=None, reset=True, entries=[])

    with file:
        identity, size = _file_identity(file)
        start = max(0, size - READ_LIMIT)
        reset = True
        if cursor is not None:
            previous_identity, _, raw_offset = cursor.rpartition(":")
            previous_offset = int(raw_offset)
            if previous_identity == identity and start <= previous_offset <= size:
                start = previous_offset
                reset = False
        offset, entries = _read_entries(file, identity, start, size, ENTRY_LIMIT)

    # Snapshots can fill the remaining budget from the most recent rotated files.
    if reset:
        remaining = READ_LIMIT - (size - start)
        for index in range(1, ENGINE_LOG_BACKUPS + 1):
            if remaining <= 0 or len(entries) >= ENTRY_LIMIT:
                break
            try:
                with path.with_name(f"{ENGINE_LOG_NAME}.{index}").open("rb") as backup:
                    backup_id, end = _file_identity(backup)
                    if backup_id == identity:
                        continue  # Rotation happened after opening the active file.
                    count = min(end, remaining)
                    _, older = _read_entries(
                        backup, backup_id, end - count, end, ENTRY_LIMIT - len(entries)
                    )
            except FileNotFoundError:
                continue
            entries.extend(older)
            remaining -= count

    return EngineLogPage(cursor=f"{identity}:{offset}", reset=reset, entries=entries)


@router.get("/logs")
def get_logs(
    ctx: Ctx,
    response: Response,
    cursor: Annotated[
        str | None, Query(max_length=64, pattern=r"^[0-9a-f]+\.[0-9a-f]+:[0-9]+$")
    ] = None,
) -> EngineLogPage:
    """Return a bounded page of already-redacted engine logs, newest first."""
    response.headers["Cache-Control"] = "no-store"
    return _read_logs(ctx.paths.logs, cursor)
