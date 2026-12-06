"""EventBus (in-process fan-out of engine events) and the WS `/events` endpoint.

Each event is `{"type": ..., "data": ...}`. High-rate types are coalesced per key: at most
one event per (type, key) every 250 ms, the latest value wins, and a trailing flush makes
sure the last value is always delivered. Everything runs on the event loop thread: the
trailing flushes are `call_later` timers, so no helper tasks exist that could leak.
"""

import asyncio
import json
import logging
import time
from collections.abc import Callable, Hashable
from typing import Any

from fastapi import APIRouter, WebSocket
from starlette.websockets import WebSocketDisconnect

from quantora_engine.api.security import WS_PROTOCOL

log = logging.getLogger(__name__)

COALESCE_WINDOW_S = 0.25
QUEUE_MAXSIZE = 1000
# Sent after the stream ends (subscriber fell behind, or the engine is stopping): the
# client should reconnect and refetch its state.
_RECONNECT_CLOSE = 1013

Event = dict[str, Any]
_Key = tuple[str, Hashable]

_COALESCED: dict[str, Callable[[dict[str, Any]], Hashable]] = {
    "task.progress": lambda data: data["id"],
    "system.metrics": lambda _data: None,
    "analysis.updated": lambda data: (data["instrument_id"], data["tf"], data["source"]),
}


def _end_stream(q: "asyncio.Queue[Event | None]") -> None:
    """Queue the end-of-stream sentinel, dropping the backlog if there is no room for it
    (the reader reconnects and refetches anyway)."""
    if q.full():
        while not q.empty():
            q.get_nowait()
    q.put_nowait(None)


class EventBus:
    def __init__(self, window_s: float = COALESCE_WINDOW_S, maxsize: int = QUEUE_MAXSIZE) -> None:
        self._window_s = window_s
        self._maxsize = maxsize
        self._subscribers: list[asyncio.Queue[Event | None]] = []
        self._last_sent: dict[_Key, float] = {}
        self._pending: dict[_Key, dict[str, Any]] = {}
        self._timers: dict[_Key, asyncio.TimerHandle] = {}
        self._closed = False

    @property
    def subscriber_count(self) -> int:
        return len(self._subscribers)

    def subscribe(self) -> "asyncio.Queue[Event | None]":
        """A queue of events; `None` means the stream ended and the reader should stop."""
        q: asyncio.Queue[Event | None] = asyncio.Queue(self._maxsize)
        if self._closed:
            q.put_nowait(None)
        else:
            self._subscribers.append(q)
        return q

    def unsubscribe(self, q: "asyncio.Queue[Event | None]") -> None:
        if q in self._subscribers:
            self._subscribers.remove(q)

    def publish(self, type_: str, data: dict[str, Any]) -> None:
        """Deliver an event to every subscriber. Call on the event loop thread."""
        if self._closed:
            return
        key_of = _COALESCED.get(type_)
        if key_of is None:
            self._deliver(type_, data)
            return
        key = (type_, key_of(data))
        if key in self._timers:  # a trailing flush is already due: latest value wins
            self._pending[key] = data
            return
        now = time.monotonic()
        last = self._last_sent.get(key)
        if last is None or now - last >= self._window_s:
            self._send_coalesced(key, data, now)
            return
        self._pending[key] = data
        delay = self._window_s - (now - last)
        self._timers[key] = asyncio.get_running_loop().call_later(delay, self._flush, key)

    def close(self) -> None:
        """Cancel pending flushes and end every subscriber's stream. Idempotent."""
        self._closed = True
        for timer in self._timers.values():
            timer.cancel()
        self._timers.clear()
        self._pending.clear()
        for q in self._subscribers:
            _end_stream(q)
        self._subscribers.clear()

    # -- internals ---------------------------------------------------------

    def _flush(self, key: _Key) -> None:
        self._timers.pop(key, None)
        data = self._pending.pop(key, None)
        if data is not None and not self._closed:
            self._send_coalesced(key, data, time.monotonic())

    def _send_coalesced(self, key: _Key, data: dict[str, Any], now: float) -> None:
        self._last_sent[key] = now
        self._deliver(key[0], data)
        if len(self._last_sent) > 256:  # forget keys (finished tasks) outside the window
            self._last_sent = {
                k: t
                for k, t in self._last_sent.items()
                if now - t < self._window_s or k in self._timers
            }

    def _deliver(self, type_: str, data: dict[str, Any]) -> None:
        event: Event = {"type": type_, "data": data}
        for q in list(self._subscribers):
            try:
                q.put_nowait(event)
            except asyncio.QueueFull:
                log.warning("An event subscriber fell behind; disconnecting it.")
                self._subscribers.remove(q)
                _end_stream(q)


router = APIRouter()


async def _send_events(ws: WebSocket, q: "asyncio.Queue[Event | None]") -> None:
    while (event := await q.get()) is not None:
        await ws.send_text(json.dumps(event))
    await ws.close(code=_RECONNECT_CLOSE)


async def _until_disconnect(ws: WebSocket) -> None:
    while (await ws.receive())["type"] != "websocket.disconnect":
        pass  # the client has nothing to say; ignore anything it sends


@router.websocket("/events")
async def events(ws: WebSocket) -> None:
    """Auth (token, Origin) is checked by TokenAuthMiddleware before this runs."""
    bus: EventBus = ws.app.state.ctx.bus
    q = bus.subscribe()
    try:
        await ws.accept(subprotocol=WS_PROTOCOL)
        async with asyncio.TaskGroup() as tg:
            sender = tg.create_task(_send_events(ws, q))
            receiver = tg.create_task(_until_disconnect(ws))
            sender.add_done_callback(lambda _: receiver.cancel())
            receiver.add_done_callback(lambda _: sender.cancel())
    except* WebSocketDisconnect:
        pass
    finally:
        bus.unsubscribe(q)
