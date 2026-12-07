"""User-started install of pinned weight files. The only download entry point."""

from __future__ import annotations

import asyncio
import hashlib
import json
import shutil
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any

from quantora_engine.models.catalog import ModelSpec, WeightFile, get_spec, resolve_url
from quantora_engine.models.errors import ChecksumMismatch, NotEnoughDisk
from quantora_engine.net.gateway import BlockedByNetworkMode, NetworkMode
from quantora_engine.resources.manager import ResourceEstimate
from quantora_engine.store.sqlite import AuditEntry, _insert_audit
from quantora_engine.tasks.model import TaskCancelled, TaskInterrupted

if TYPE_CHECKING:
    from quantora_engine.context import EngineContext
    from quantora_engine.tasks.queue import TaskContext

INSTALL_TASK = "model_install"
ESTIMATE = ResourceEstimate(32, "io", "background")


@dataclass(frozen=True)
class InstallStarted:
    task_id: str
    reused: bool


def weight_path(root: Path, spec: ModelSpec, weight: WeightFile) -> Path:
    return root / spec.id / weight.revision / weight.path


def hash_file(path: Path) -> str:
    """SHA-256 of `path` in 1 MB chunks. The file is never held whole in memory."""
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def matching(path: Path, weight: WeightFile) -> bool:
    if not path.is_file():
        return False
    return hash_file(path) == weight.sha256 and path.stat().st_size == weight.bytes


def split_files(models_root: Path, spec: ModelSpec) -> tuple[list[WeightFile], list[WeightFile]]:
    present: list[WeightFile] = []
    missing: list[WeightFile] = []
    for weight in spec.weights:
        bucket = present if matching(weight_path(models_root, spec, weight), weight) else missing
        bucket.append(weight)
    return present, missing


def submit_model_install(ectx: EngineContext, model_id: str) -> InstallStarted:
    spec = get_spec(model_id)
    _, missing = split_files(ectx.paths.models, spec)
    needed = sum(weight.bytes for weight in missing)
    if needed and shutil.disk_usage(ectx.paths.root).free < needed * 2:
        raise NotEnoughDisk(
            "There is not enough free disk for this download.",
            "Free some space, or place the files yourself and install again.",
        )
    if missing and NetworkMode(ectx.settings_cache.network_mode) is NetworkMode.OFFLINE:
        place = ectx.paths.models / spec.id
        raise BlockedByNetworkMode(
            "Quantora is offline, so the model files were not downloaded.",
            "Switch to Sync in Settings to download, "
            f"or place the files in {place} and install again.",
        )
    for record in ectx.queue.active(INSTALL_TASK):
        if record.params.get("model_id") == model_id:
            return InstallStarted(record.id, True)
    task_id = ectx.queue.submit(INSTALL_TASK, {"model_id": model_id}, "background", ESTIMATE)
    return InstallStarted(task_id, False)


def install_handler(
    ectx: EngineContext,
) -> Callable[[TaskContext, dict[str, Any]], Awaitable[None]]:
    async def handler(task: TaskContext, params: dict[str, Any]) -> None:
        spec = get_spec(str(params["model_id"]))
        partial_root = ectx.paths.models / ".partial" / spec.id
        partial_root.mkdir(parents=True, exist_ok=True)
        try:
            await _install(ectx, task, spec, partial_root)
        except BlockedByNetworkMode as exc:
            raise TaskInterrupted(exc.message) from exc

    return handler


async def _install(
    ectx: EngineContext, task: TaskContext, spec: ModelSpec, partial_root: Path
) -> None:
    _, missing = await asyncio.to_thread(split_files, ectx.paths.models, spec)
    total = sum(weight.bytes for weight in spec.weights) or 1
    done = total - sum(weight.bytes for weight in missing)
    for index, weight in enumerate(missing):
        if task.token.cancelled:
            _delete_partials(partial_root)
            raise TaskCancelled()
        partial = partial_root / weight.path
        partial.parent.mkdir(parents=True, exist_ok=True)
        try:
            await ectx.gateway.download(
                resolve_url(weight),
                partial,
                expected_sha256=weight.sha256,
                expected_bytes=weight.bytes,
                provider="huggingface",
                on_progress=_progress(task, done, total),
            )
        except ChecksumMismatch:
            partial.unlink(missing_ok=True)
            raise
        if task.token.cancelled:
            partial.unlink(missing_ok=True)
            raise TaskCancelled()
        target = weight_path(ectx.paths.models, spec, weight)
        target.parent.mkdir(parents=True, exist_ok=True)
        partial.replace(target)
        done += weight.bytes
        await task.checkpoint({"next": index + 1})
    _record(ectx, spec)
    task.set_result({"model_id": spec.id, "bytes": total})


def _progress(task: TaskContext, done: int, total: int) -> Callable[[int, int], None]:
    def report(got: int, _expected: int) -> None:
        task.progress(min(1.0, (done + got) / total), f"{done + got} of {total} bytes")

    return report


def _delete_partials(root: Path) -> None:
    if root.exists():
        shutil.rmtree(root, ignore_errors=True)


def _record(ectx: EngineContext, spec: ModelSpec) -> None:
    files = {
        f"{weight.repo_id}/{weight.path}": {
            "sha256": weight.sha256,
            "bytes": weight.bytes,
            "revision": weight.revision,
        }
        for weight in spec.weights
    }
    total = sum(weight.bytes for weight in spec.weights)
    now = int(time.time() * 1000)
    detail = {"revision": spec.weights[0].revision, "files": len(files), "bytes": total}
    with ectx.app_db.tx() as conn:
        conn.execute(
            """
            INSERT INTO model_installs (model_id, revision, files, bytes, installed_at, verified_at)
            VALUES (?, ?, ?, ?, ?, ?)
            ON CONFLICT(model_id) DO UPDATE SET
                revision = excluded.revision,
                files = excluded.files,
                bytes = excluded.bytes,
                installed_at = excluded.installed_at,
                verified_at = excluded.verified_at
            """,
            (spec.id, spec.weights[0].revision, json.dumps(files), total, now, now),
        )
        _insert_audit(conn, AuditEntry("models", "install", spec.id, detail))
