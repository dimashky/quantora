import socket
from typing import Any

import pytest
import respx
from fastapi.testclient import TestClient

from quantora_engine.context import EngineContext
from tests.llm.fakes import KEY, URL, text_response

PRICES = {
    "as_of": "2026-12-09",
    "models": {"m-small": {"input": 1.0, "cached_input": 0.1, "output": 4.0}},
}


def configure(client: TestClient, auth: dict[str, str]) -> None:
    body = {
        "llm_models": {"api_key": {"light": "m-small", "reasoning": "m-big"}},
        "llm_prices": PRICES,
    }
    assert client.put("/settings", json=body, headers=auth).status_code == 200


def test_status_walks_from_blocked_to_ready(
    client: TestClient, auth: dict[str, str], ctx: EngineContext
) -> None:
    s = client.get("/llm/status", headers=auth).json()
    assert s["can_send"] is False and s["blocked_by"] == "llm.offline"
    assert s["credential_present"] is False and s["tiers"][0]["model"] == ""
    configure(client, auth)
    client.put("/settings/network-mode", json={"mode": "sync"}, headers=auth)
    assert client.get("/llm/status", headers=auth).json()["blocked_by"] == "llm.needs_hybrid"
    client.put("/settings/network-mode", json={"mode": "hybrid"}, headers=auth)
    assert client.get("/llm/status", headers=auth).json()["blocked_by"] == "llm.no_credentials"
    ctx.secrets.set("openai.api_key", KEY)
    s = client.get("/llm/status", headers=auth).json()
    assert s["can_send"] is True and s["blocked_by"] is None
    assert [(t["tier"], t["priced"]) for t in s["tiers"]] == [("light", True), ("reasoning", False)]
    assert KEY not in str(s)


@respx.mock
def test_test_call_end_to_end(
    client: TestClient,
    auth: dict[str, str],
    ctx: EngineContext,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    configure(client, auth)
    client.put("/settings/network-mode", json={"mode": "hybrid"}, headers=auth)
    ctx.secrets.set("openai.api_key", KEY)
    events: list[tuple[str, dict[str, Any]]] = []
    real = ctx.bus.publish
    monkeypatch.setattr(ctx.bus, "publish", lambda t, d: (events.append((t, d)), real(t, d))[1])
    route = respx.post(URL).respond(200, json=text_response("ok"))

    preview = client.post("/llm/test", json={}, headers=auth).json()
    assert preview["sent"] is False and preview["estimated_cost_usd_micros"] > 0
    assert route.call_count == 0

    sent = client.post("/llm/test", json={"confirm": True}, headers=auth).json()
    assert sent["sent"] is True and sent["cost_usd_micros"] == 144
    assert route.call_count == 1

    usage = client.get("/llm/usage?period=day", headers=auth).json()
    assert usage["cost_usd_micros"] == 144 and usage["calls"] == 1
    assert usage["by_model"] == {"m-small": 144} and usage["caps"]["month_usd"] == 20.0
    ledger = ctx.app_db.execute("SELECT cost_usd_micros FROM llm_calls")
    assert [r["cost_usd_micros"] for r in ledger] == [144]
    audit = ctx.app_db.execute("SELECT detail FROM audit_log WHERE kind = 'llm'")
    assert len(audit) == 1
    assert [t for t, _ in events if t == "llm.usage"] == ["llm.usage"]
    assert [d for t, d in events if t == "llm.usage"][0]["day_usd_micros"] == 144


@respx.mock
@pytest.mark.parametrize("mode", ["offline", "sync"])
def test_offline_and_sync_refuse_with_no_socket(
    client: TestClient,
    auth: dict[str, str],
    ctx: EngineContext,
    mode: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    configure(client, auth)
    ctx.secrets.set("openai.api_key", KEY)
    client.put("/settings/network-mode", json={"mode": mode}, headers=auth)

    def refuse(*_: Any, **__: Any) -> None:
        raise AssertionError("a socket was opened")

    monkeypatch.setattr(socket.socket, "connect", refuse)
    route = respx.post(URL).respond(200, json=text_response("ok"))
    r = client.post("/llm/test", json={"confirm": True}, headers=auth)
    assert r.status_code == 409
    assert r.json()["code"] == ("llm.offline" if mode == "offline" else "llm.needs_hybrid")
    assert route.call_count == 0
    assert client.get("/llm/usage", headers=auth).json()["calls"] == 0


def test_no_model_chosen(client: TestClient, auth: dict[str, str]) -> None:
    r = client.post("/llm/test", json={}, headers=auth)
    assert r.status_code == 409 and r.json()["code"] == "llm.model_unknown"


def test_requires_token(client: TestClient) -> None:
    assert client.get("/llm/status").status_code == 401
