import asyncio
import json
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import datetime
from types import SimpleNamespace

import pytest
import respx
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from quantora_engine.api.routes import live_candle
from quantora_engine.context import EngineContext
from quantora_engine.data import live_equity
from quantora_engine.net import gateway

from .seed import add_instrument, seed_bars

WS_URL = "ws://127.0.0.1:48123/live-candle?instrument_id=1&tf=1h&source=binance&sessions=all"


@pytest.mark.parametrize(
    ("token_ok", "origin", "close_code"),
    [(False, "http://localhost:1420", 4401), (True, "https://elsewhere.test", 4403)],
)
def test_live_candle_uses_loopback_auth(
    client: TestClient, token: str, token_ok: bool, origin: str, close_code: int
) -> None:
    with (
        client.websocket_connect(
            WS_URL,
            subprotocols=["quantora.v1", f"token.{token if token_ok else 'wrong'}"],
            headers={"Origin": origin},
        ) as socket,
        pytest.raises(WebSocketDisconnect) as closed,
    ):
        socket.receive_json()
    assert closed.value.code == close_code


@pytest.mark.respx(assert_all_called=False)
@pytest.mark.parametrize(
    ("feed", "clock", "stamp"),
    [
        ("iex", "2026-12-11T15:10:10Z", "2026-12-11T15:10:01.000000010Z"),
        ("delayed_sip", "2026-12-07T02:25:10Z", "2026-12-07T02:10:01.000000010Z"),
    ],
)
def test_stock_preview_selects_the_session_feed_and_closes_when_offline(
    client: TestClient,
    ctx: EngineContext,
    token: str,
    auth: dict[str, str],
    monkeypatch: pytest.MonkeyPatch,
    respx_mock: respx.MockRouter,
    feed: str,
    clock: str,
    stamp: str,
) -> None:
    now = int(datetime.fromisoformat(clock).timestamp() * 1000)
    monkeypatch.setattr(live_candle, "time", SimpleNamespace(time_ns=lambda: now * 1_000_000))
    monkeypatch.setattr(live_equity, "_now", lambda: now)
    ctx.secrets.set("alpaca.key_id", "fake-key")
    ctx.secrets.set("alpaca.secret_key", "fake-secret")
    respx_mock.get("https://paper-api.alpaca.markets/v2/assets").respond(200, json=[])
    respx_mock.get("https://data-api.binance.vision/api/v3/exchangeInfo").respond(
        200, json={"symbols": []}
    )
    respx_mock.get("https://data.alpaca.markets/v2/stocks/AAPL/trades/latest").respond(404)
    trades = respx_mock.get("https://data.alpaca.markets/v2/stocks/AAPL/trades").respond(
        200, json={"trades": [
            {"x": "V", "z": "C", "i": 4, "t": stamp, "p": 140, "c": ["@"]},
        ]},
    )  # fmt: skip
    received = iter(
        [
            [{"T": "success", "msg": "connected"}],
            [{"T": "success", "msg": "authenticated"}],
            [{"T": "subscription", "trades": ["AAPL"]}],
        ]
    )
    closed: list[bool] = []
    subscriptions: list[dict[str, object]] = []

    async def recv() -> str:
        frame = next(received, None)
        if frame is None:
            await asyncio.Event().wait()
        return json.dumps(frame)

    async def send(raw: str) -> None:
        subscriptions.append(json.loads(raw))

    @asynccontextmanager
    async def socket(url: str, **options: object) -> AsyncIterator[SimpleNamespace]:
        assert url == f"wss://stream.data.alpaca.markets/v2/{feed}"
        assert options["proxy"] is None
        try:
            yield SimpleNamespace(recv=recv, send=send)
        finally:
            closed.append(True)

    monkeypatch.setattr(gateway, "_DirectSocket", socket)
    iid = add_instrument(ctx, "AAPL")
    saved = seed_bars(ctx, iid, "1m", "alpaca", 1)
    protocols = ["quantora.v1", f"token.{token}"]
    url = f"ws://127.0.0.1:48123/live-candle?instrument_id={iid}&tf=1m&source=alpaca&sessions=all"
    response = client.put("/settings/network-mode", headers=auth, json={"mode": "sync"})
    assert response.status_code == 200
    with client.websocket_connect(url, subprotocols=protocols) as ws:
        assert ws.receive_json()["status"] == "connecting"
        frame = ws.receive_json()
        assert frame["status"] == "live"
        assert frame["feed"] == f"alpaca_{feed}"
        assert frame["price"] == 140
        assert frame["candle"]["open"] == 140
        assert frame["candle"]["ts"] == now // 60_000 * 60_000 - (
            15 * 60_000 if feed == "delayed_sip" else 0
        )
        response = client.put("/settings/network-mode", headers=auth, json={"mode": "offline"})
        assert response.status_code == 200
        with pytest.raises(WebSocketDisconnect) as disconnected:
            ws.receive_json()
        assert disconnected.value.code == 1000
    assert closed == [True]
    assert subscriptions[0]["trades"] == ["AAPL"]
    assert trades.calls[0].request.url.params["feed"] == ("sip" if feed == "delayed_sip" else "iex")
    assert ctx.coverage.get(iid)[0].end_ts == saved[0]
