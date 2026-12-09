"""Installing a model is a task, and it does not start while offline if files are missing."""

import asyncio
import hashlib
import json
import shutil

import httpx
import pytest
import respx
from fastapi.testclient import TestClient

from quantora_engine.context import EngineContext
from quantora_engine.models.catalog import CATALOG, ModelSpec, WeightFile
from quantora_engine.models.install import submit_model_install
from quantora_engine.net.gateway import BlockedByNetworkMode
from quantora_engine.tasks.model import TaskState

URL = "https://huggingface.co/org/model/resolve/" + ("b" * 40) + "/config.json"


def _spec(body: bytes) -> ModelSpec:
    return ModelSpec(
        id="fake-model",
        name="Fake",
        family="fake",
        variant="base",
        licence="test",
        outputs="sample_paths",
        channels=("close",),
        uses_volume=False,
        max_context=512,
        min_context=8,
        max_horizon=48,
        weights=(
            WeightFile(
                "org/model",
                "b" * 40,
                "config.json",
                hashlib.sha256(body).hexdigest(),
                len(body),
            ),
        ),
        worker=None,
        peak_mb=64,
    )


@pytest.fixture
def spec(monkeypatch: pytest.MonkeyPatch) -> ModelSpec:
    pinned = _spec(b"{}")
    monkeypatch.setitem(CATALOG, pinned.id, pinned)
    return pinned


async def _wait(ctx: EngineContext, task_id: str):
    for _ in range(100):
        record = ctx.queue.get(task_id)
        if record.state in {
            TaskState.COMPLETED,
            TaskState.FAILED,
            TaskState.INTERRUPTED,
            TaskState.CANCELLED,
        }:
            return record
        await asyncio.sleep(0.02)
    return ctx.queue.get(task_id)


async def test_install_offline_refused_before_queue_when_files_missing(
    ctx: EngineContext, spec: ModelSpec
) -> None:
    with pytest.raises(BlockedByNetworkMode):
        submit_model_install(ctx, spec.id)
    assert ctx.queue.active("model_install") == []


async def test_install_existing_files_work_offline(ctx: EngineContext, spec: ModelSpec) -> None:
    target = ctx.paths.models / spec.id / spec.weights[0].revision / "config.json"
    target.parent.mkdir(parents=True)
    target.write_bytes(b"{}")
    started = submit_model_install(ctx, spec.id)
    record = await _wait(ctx, started.task_id)
    assert record.state is TaskState.COMPLETED
    row = ctx.app_db.execute("SELECT model_id, files FROM model_installs")[0]
    assert row["model_id"] == spec.id
    stored = json.loads(row["files"])
    entry = stored[f"{spec.weights[0].repo_id}/{spec.weights[0].path}"]
    assert entry["revision"] == spec.weights[0].revision
    assert entry["sha256"] == spec.weights[0].sha256
    assert entry["bytes"] == spec.weights[0].bytes


async def test_install_disk_space_refused(
    ctx: EngineContext, spec: ModelSpec, monkeypatch: pytest.MonkeyPatch
) -> None:
    from quantora_engine.models.errors import NotEnoughDisk

    monkeypatch.setattr(
        shutil,
        "disk_usage",
        lambda _path: shutil._ntuple_diskusage(1, 0, 1),  # type: ignore[attr-defined]
    )
    with pytest.raises(NotEnoughDisk):
        submit_model_install(ctx, spec.id)


@respx.mock
async def test_install_checksum_mismatch_does_not_mark_installed(
    ctx: EngineContext, spec: ModelSpec
) -> None:
    ctx.set_network_mode("sync")
    respx.get(URL).mock(return_value=httpx.Response(200, content=b"wrong"))
    started = submit_model_install(ctx, spec.id)
    record = await _wait(ctx, started.task_id)
    assert record.state is TaskState.FAILED
    assert record.error is not None and record.error.code == "models.checksum_mismatch"
    assert ctx.app_db.execute("SELECT model_id FROM model_installs") == []


@respx.mock
async def test_install_audit_row_is_counts_only(ctx: EngineContext, spec: ModelSpec) -> None:
    ctx.set_network_mode("sync")
    respx.get(URL).mock(return_value=httpx.Response(200, content=b"{}"))
    started = submit_model_install(ctx, spec.id)
    record = await _wait(ctx, started.task_id)
    assert record.state is TaskState.COMPLETED
    rows = ctx.app_db.execute("SELECT detail FROM audit_log WHERE kind = 'models'")
    detail = rows[0]["detail"]
    assert '"files": 1' in detail and '"bytes": 2' in detail
    assert "sha256" not in detail and "huggingface" not in detail


async def test_install_interrupted_keeps_partial(
    ctx: EngineContext, spec: ModelSpec, monkeypatch: pytest.MonkeyPatch
) -> None:
    ctx.set_network_mode("sync")
    partial = ctx.paths.models / ".partial" / spec.id / "config.json"

    async def boom(*_args: object, **_kwargs: object) -> None:
        partial.parent.mkdir(parents=True, exist_ok=True)
        partial.write_bytes(b"part")
        raise BlockedByNetworkMode("Quantora went offline, so the download was stopped.")

    monkeypatch.setattr(ctx.gateway, "download", boom)
    started = submit_model_install(ctx, spec.id)
    record = await _wait(ctx, started.task_id)
    assert record.state is TaskState.INTERRUPTED
    assert partial.read_bytes() == b"part"
    assert ctx.app_db.execute("SELECT model_id FROM model_installs") == []


def test_install_route_returns_a_task(
    client: TestClient, auth: dict[str, str], ctx: EngineContext, spec: ModelSpec
) -> None:
    """The route runs in FastAPI's threadpool unless it is async, and the queue needs the loop."""
    target = ctx.paths.models / spec.id / spec.weights[0].revision / "config.json"
    target.parent.mkdir(parents=True)
    target.write_bytes(b"{}")
    response = client.post(f"/models/{spec.id}/install", headers=auth)
    assert response.status_code == 202
    body = response.json()
    assert body["reused"] is False
    assert isinstance(body["task_id"], str) and body["task_id"]
