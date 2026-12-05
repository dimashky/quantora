import asyncio
from typing import Any

import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from quantora_engine.api.events import EventBus
from quantora_engine.context import EngineContext
from quantora_engine.resources.manager import ResourceEstimate
from quantora_engine.tasks.queue import TaskContext

PORT = 48123  # tests/conftest.py serves the app on this port
WS_URL = f"ws://127.0.0.1:{PORT}/events"


async def test_bus_delivers_other_events_immediately() -> None:
    bus = EventBus()
    q = bus.subscribe()
    bus.publish("task.state", {"id": "a"})
    bus.publish("task.state", {"id": "a"})
    assert q.qsize() == 2
    assert q.get_nowait() == {"type": "task.state", "data": {"id": "a"}}
    bus.close()


async def test_bus_coalescing_delivers_final_progress() -> None:
    bus = EventBus()
    q = bus.subscribe()
    for i in range(1, 11):
        bus.publish("task.progress", {"id": "a", "progress": i / 10, "message": ""})
        bus.publish("task.progress", {"id": "b", "progress": i / 100, "message": ""})
    first = [q.get_nowait(), q.get_nowait()]
    assert [e["data"]["progress"] for e in first] == [0.1, 0.01]
    assert q.empty()  # the rest is held back
    trailing = [await asyncio.wait_for(q.get(), 1), await asyncio.wait_for(q.get(), 1)]
    assert {e["data"]["id"]: e["data"]["progress"] for e in trailing} == {"a": 1.0, "b": 0.1}
    await asyncio.sleep(0.3)
    assert q.empty()
    bus.close()


async def test_bus_drops_slow_subscriber_with_sentinel() -> None:
    bus = EventBus(maxsize=3)
    slow = bus.subscribe()
    for i in range(4):
        bus.publish("task.state", {"i": i})
    assert slow.get_nowait() is None  # backlog dropped, then the close sentinel
    bus.publish("task.state", {"i": 5})
    assert slow.empty()  # no longer subscribed
    bus.close()


async def test_bus_close_cancels_pending_flushes() -> None:
    bus = EventBus()
    q = bus.subscribe()
    bus.publish("system.metrics", {"n": 1})
    bus.publish("system.metrics", {"n": 2})  # pending trailing flush
    bus.close()
    assert q.get_nowait()["data"] == {"n": 1}
    assert q.get_nowait() is None
    await asyncio.sleep(0.3)
    assert q.empty()


def _submit_and_cancel(client: TestClient, ctx: EngineContext) -> str:
    async def handler(tc: TaskContext, params: dict[str, Any]) -> None:
        while True:
            await tc.checkpoint({})
            await asyncio.sleep(0.01)

    ctx.queue.register("hold", handler)
    est = ResourceEstimate(100, "io", "background")
    assert client.portal is not None
    task_id: str = client.portal.call(ctx.queue.submit, "hold", {}, "background", est)
    client.portal.call(ctx.queue.cancel, task_id)
    return task_id


@pytest.mark.parametrize(
    "subprotocols",
    [
        ["quantora.v1", "token.wrong"],
        ["quantora.v1"],
        ["token.test-token-0123456789abcdef0123456789abcdef"],  # no protocol version
        None,
    ],
)
def test_ws_requires_token(client: TestClient, subprotocols: list[str] | None) -> None:
    with client.websocket_connect(WS_URL, subprotocols=subprotocols) as ws:
        with pytest.raises(WebSocketDisconnect) as ei:
            ws.receive_json()
    assert ei.value.code == 4401


def test_ws_receives_task_state(client: TestClient, ctx: EngineContext, token: str) -> None:
    with client.websocket_connect(WS_URL, subprotocols=["quantora.v1", f"token.{token}"]) as ws:
        assert ws.accepted_subprotocol == "quantora.v1"
        task_id = _submit_and_cancel(client, ctx)
        states = []
        while len(states) < 2 or states[-1] != "cancelled":
            msg = ws.receive_json()
            assert set(msg) == {"type", "data"}
            if msg["type"] == "task.state":
                assert msg["data"]["id"] == task_id
                states.append(msg["data"]["state"])
        assert states[0] == "queued"
        assert states[-1] == "cancelled"


def test_ws_bad_origin_closes_4403(client: TestClient, token: str) -> None:
    with client.websocket_connect(
        WS_URL,
        subprotocols=["quantora.v1", f"token.{token}"],
        headers={"Origin": "http://evil.com"},
    ) as ws:
        with pytest.raises(WebSocketDisconnect) as ei:
            ws.receive_json()
    assert ei.value.code == 4403


def test_ws_allowed_origin_is_accepted(client: TestClient, token: str) -> None:
    with client.websocket_connect(
        WS_URL,
        subprotocols=["quantora.v1", f"token.{token}"],
        headers={"Origin": "tauri://localhost"},
    ) as ws:
        assert ws.accepted_subprotocol == "quantora.v1"


def test_ws_other_paths_refused(client: TestClient, token: str) -> None:
    url = f"ws://127.0.0.1:{PORT}/other"
    with pytest.raises(WebSocketDisconnect) as ei:
        with client.websocket_connect(url, subprotocols=["quantora.v1", f"token.{token}"]):
            pass
    assert ei.value.code == 1008


def test_ws_host_still_checked(client: TestClient, token: str) -> None:
    with pytest.raises(WebSocketDisconnect) as ei:
        with client.websocket_connect(
            "ws://evil.com/events", subprotocols=["quantora.v1", f"token.{token}"]
        ):
            pass
    assert ei.value.code == 1008


def test_ws_unsubscribes_on_disconnect(client: TestClient, ctx: EngineContext, token: str) -> None:
    with client.websocket_connect(WS_URL, subprotocols=["quantora.v1", f"token.{token}"]):
        assert ctx.bus.subscriber_count == 1
    assert client.portal is not None
    for _ in range(100):
        if ctx.bus.subscriber_count == 0:
            break
        client.portal.call(asyncio.sleep, 0.01)
    assert ctx.bus.subscriber_count == 0
