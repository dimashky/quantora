import asyncio
from typing import Any

from fastapi.testclient import TestClient

from quantora_engine.context import EngineContext
from quantora_engine.resources.manager import ResourceEstimate
from quantora_engine.tasks.queue import TaskContext

EST = ResourceEstimate(100, "io", "background")


def _run_to_completion(client: TestClient, ctx: EngineContext) -> str:
    async def handler(tc: TaskContext, params: dict[str, Any]) -> None:
        tc.note("used a test handler")
        await tc.checkpoint({"done": True})

    ctx.queue.register("quick", handler)
    assert client.portal is not None
    params = {"a": 1, "_x": 2}
    task_id: str = client.portal.call(ctx.queue.submit, "quick", params, "background", EST)
    for _ in range(200):
        if ctx.queue.get(task_id).state == "completed":
            break
        client.portal.call(asyncio.sleep, 0.01)
    return task_id


def test_list_tasks(client: TestClient, ctx: EngineContext, auth: dict[str, str]) -> None:
    assert client.get("/tasks", headers=auth).json() == {"items": [], "total": 0}
    task_id = _run_to_completion(client, ctx)
    page = client.get("/tasks", headers=auth).json()
    assert page["total"] == 1 and len(page["items"]) == 1
    rec = page["items"][0]
    assert rec["id"] == task_id
    assert rec["type"] == "quick"
    assert rec["state"] == "completed"
    assert rec["params"] == {"a": 1}  # "_" keys stay internal
    assert rec["progress"] == 1.0
    assert rec["notes"] == ["used a test handler"]
    assert rec["error"] is None
    assert isinstance(rec["created_at"], int) and rec["created_at"] > 1_700_000_000_000
    assert isinstance(rec["finished_at"], int)


def test_tasks_require_token(client: TestClient) -> None:
    assert client.get("/tasks").status_code == 401
    assert client.post("/tasks/x/pause").status_code == 401


def test_invalid_transition_is_409(
    client: TestClient, ctx: EngineContext, auth: dict[str, str]
) -> None:
    task_id = _run_to_completion(client, ctx)
    for action in ("pause", "resume", "cancel"):
        r = client.post(f"/tasks/{task_id}/{action}", headers=auth)
        assert r.status_code == 409, action
        assert r.json()["code"] == "tasks.invalid_state"
        assert set(r.json()) == {"code", "message", "hint"}


def test_unknown_task_is_404(client: TestClient, auth: dict[str, str]) -> None:
    for action in ("pause", "resume", "cancel"):
        r = client.post(f"/tasks/nope/{action}", headers=auth)
        assert r.status_code == 404
        assert r.json()["code"] == "not_found"


def test_pause_resume_cancel_routes(
    client: TestClient, ctx: EngineContext, auth: dict[str, str]
) -> None:
    async def handler(tc: TaskContext, params: dict[str, Any]) -> None:
        while True:
            await tc.checkpoint({})
            await asyncio.sleep(0.01)

    ctx.queue.register("loop", handler)
    assert client.portal is not None
    task_id = client.portal.call(ctx.queue.submit, "loop", {}, "background", EST)

    def state() -> str:
        return str(ctx.queue.get(task_id).state)

    def wait_for(want: str) -> None:
        for _ in range(200):
            if state() == want:
                return
            client.portal.call(asyncio.sleep, 0.01)  # type: ignore[union-attr]
        raise AssertionError(f"state stayed {state()}, wanted {want}")

    wait_for("running")
    assert client.post(f"/tasks/{task_id}/pause", headers=auth).status_code == 200
    wait_for("paused")
    assert ctx.rm.snapshot()["used_mb"] == 0
    r = client.post(f"/tasks/{task_id}/resume", headers=auth)
    assert r.status_code == 200
    wait_for("running")
    r = client.post(f"/tasks/{task_id}/cancel", headers=auth)
    assert r.status_code == 200
    wait_for("cancelled")


def _insert_tasks(ctx: EngineContext, specs: list[tuple[str, str, str]]) -> None:
    """(id, type, state) rows, created one minute apart in the order given (oldest first)."""
    for n, (tid, ttype, state) in enumerate(specs):
        ctx.app_db.execute(
            "INSERT INTO tasks (id, type, params, state, priority, progress, notes, created_at,"
            " estimate) VALUES (?, ?, '{}', ?, 'background', 0, '[]', ?, ?)",
            (
                tid,
                ttype,
                state,
                f"2026-12-01T10:{n:02d}:00+00:00",
                '{"memory_mb": 1, "kind": "io", "priority": "background"}',
            ),
        )


def test_tasks_paged_newest_first(
    client: TestClient, ctx: EngineContext, auth: dict[str, str]
) -> None:
    _insert_tasks(ctx, [(f"t{n}", "quick", "completed") for n in range(7)])
    r = client.get("/tasks", params={"limit": 3, "offset": 3}, headers=auth)
    body = r.json()
    assert body["total"] == 7
    assert [t["id"] for t in body["items"]] == ["t3", "t2", "t1"]  # 4th-6th newest
    first = client.get("/tasks", headers=auth).json()
    assert [t["id"] for t in first["items"]][:2] == ["t6", "t5"]
    assert len(first["items"]) == 7


def test_tasks_filter_by_state_and_type(
    client: TestClient, ctx: EngineContext, auth: dict[str, str]
) -> None:
    _insert_tasks(
        ctx,
        [
            ("a", "sync_bars", "completed"),
            ("b", "sync_bars", "failed"),
            ("c", "import_file", "completed"),
            ("d", "sync_bars", "interrupted"),
        ],
    )

    def ids(**params: Any) -> list[str]:
        body = client.get("/tasks", params=params, headers=auth).json()
        return [t["id"] for t in body["items"]]

    assert ids(state="completed") == ["c", "a"]
    assert ids(state=["completed", "failed"], type="sync_bars") == ["b", "a"]
    assert ids(type="import_file") == ["c"]
    body = client.get("/tasks", params={"state": "failed", "limit": 1}, headers=auth).json()
    assert body["total"] == 1


def test_task_detail_and_404(client: TestClient, ctx: EngineContext, auth: dict[str, str]) -> None:
    task_id = _run_to_completion(client, ctx)
    r = client.get(f"/tasks/{task_id}", headers=auth)
    assert r.status_code == 200 and r.json()["id"] == task_id
    r = client.get("/tasks/nope", headers=auth)
    assert r.status_code == 404 and r.json()["code"] == "not_found"
