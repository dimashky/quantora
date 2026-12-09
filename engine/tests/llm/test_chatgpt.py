import asyncio
import base64
import json
import urllib.parse
from typing import Any

import pytest
import respx
from pydantic import BaseModel

from quantora_engine.core.errors import EngineError
from quantora_engine.core.settings import LlmModels, TierModels
from quantora_engine.llm import chatgpt_auth as ca
from quantora_engine.llm.cache import LlmCache
from quantora_engine.llm.client import LlmClient
from quantora_engine.net.gateway import NetworkMode
from tests.llm.fakes import Rig, rows, settings, use_settings

CODEX = "https://chatgpt.com/backend-api/codex/responses"


def jwt(claims: dict[str, Any]) -> str:
    def enc(d: dict[str, Any]) -> str:
        return base64.urlsafe_b64encode(json.dumps(d).encode()).rstrip(b"=").decode()

    return f"{enc({'alg': 'none'})}.{enc(claims)}.sig"


def token_body(access: str = "at-1", refresh: str | None = "rt-1", expires_in: int = 3600) -> dict:
    body: dict[str, Any] = {
        "access_token": access,
        "expires_in": expires_in,
        "id_token": jwt(
            {
                "email": "me@example.test",
                ca.CLAIMS: {"chatgpt_account_id": "acct-9", "chatgpt_plan_type": "plus"},
            }
        ),
    }
    if refresh is not None:
        body["refresh_token"] = refresh
    return body


class Sink:
    def __init__(self) -> None:
        self.changes: list[dict[str, Any]] = []

    def __call__(self, change: dict[str, Any]) -> None:
        self.changes.append(change)


@pytest.fixture
def auth(rig: Rig) -> tuple[ca.ChatGptAuth, Sink, list[float]]:
    sink, now = Sink(), [1_000_000.0]
    return ca.ChatGptAuth(rig.gateway, rig.secrets, lambda: sink, lambda: now[0]), sink, now


async def browse(path: str) -> str:
    reader, writer = await asyncio.open_connection("127.0.0.1", ca.REDIRECT_PORT)
    writer.write(f"GET {path} HTTP/1.1\r\nHost: localhost\r\n\r\n".encode())
    await writer.drain()
    data = (await reader.read()).decode()
    writer.close()
    return data.split("\r\n", 1)[0]


def test_pkce_and_authorize_url() -> None:
    verifier, challenge = ca.pkce_pair()
    assert 43 <= len(verifier) <= 128 and challenge != verifier
    q = dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(ca.authorize_url("st", challenge)).query))
    assert q["client_id"] == ca.CLIENT_ID and q["code_challenge_method"] == "S256"
    assert q["redirect_uri"] == "http://localhost:1455/auth/callback" and q["state"] == "st"


@respx.mock
async def test_login_stores_tokens_and_hands_them_to_the_shell(rig: Rig, auth: Any) -> None:
    a, sink, now = auth
    route = respx.post(ca.TOKEN_URL).respond(200, json=token_body())
    url = await a.start_login()
    state = dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(url).query))["state"]
    assert (await browse("/auth/callback?code=x&state=wrong")).endswith("400 Bad Request")
    assert (await browse("/other")).endswith("404 Not Found")
    assert (await browse(f"/auth/callback?code=abc&state={state}")).endswith("200 OK")
    await asyncio.wait_for(a._login, 5)  # type: ignore[arg-type]  # noqa: SLF001
    form = dict(urllib.parse.parse_qsl(route.calls[0].request.content.decode()))
    assert form["grant_type"] == "authorization_code" and form["code"] == "abc"
    assert form["client_id"] == ca.CLIENT_ID and "code_verifier" in form
    st = a.status()
    assert st["signed_in"] and st["email"] == "me@example.test" and st["plan"] == "plus"
    (change,) = sink.changes
    assert change["set"]["chatgpt.access_token"] == "at-1"
    assert change["set"]["chatgpt.account_id"] == "acct-9"
    assert await a.access() == ("at-1", "acct-9")  # not due: no refresh
    assert route.call_count == 1
    # the listener is gone, and the tokens are not in the audit log
    with pytest.raises(OSError):
        await browse("/auth/callback")
    blob = json.dumps(rows(rig.db, "SELECT * FROM audit_log"))
    assert "at-1" not in blob and "rt-1" not in blob and "auth.openai.com" in blob


@respx.mock
async def test_a_second_callback_is_refused(auth: Any) -> None:
    a, _, _ = auth
    respx.post(ca.TOKEN_URL).respond(200, json=token_body())
    url = await a.start_login()
    state = dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(url).query))["state"]
    path = f"/auth/callback?code=abc&state={state}"
    assert (await browse(path)).endswith("200 OK")
    try:
        again = await browse(path)
    except OSError:
        again = "closed"
    assert again in {"closed", "HTTP/1.1 400 Bad Request"}
    await asyncio.wait_for(a._login, 5)  # noqa: SLF001


@respx.mock
async def test_refresh_rotates_and_failure_asks_to_sign_in_again(rig: Rig, auth: Any) -> None:
    a, sink, now = auth
    rig.secrets.set("chatgpt.refresh_token", "rt-1")
    rig.secrets.set("chatgpt.access_token", "at-1")
    rig.secrets.set("chatgpt.expires_at", str(now[0] + 100))  # inside the 5-minute skew
    route = respx.post(ca.TOKEN_URL).respond(200, json=token_body("at-2", "rt-2"))
    assert (await a.access())[0] == "at-2"
    form = dict(urllib.parse.parse_qsl(route.calls[0].request.content.decode()))
    assert form == {
        "grant_type": "refresh_token",
        "refresh_token": "rt-1",
        "client_id": ca.CLIENT_ID,
    }
    assert rig.secrets.get("chatgpt.refresh_token") == "rt-2"
    now[0] += 10_000
    respx.post(ca.TOKEN_URL).respond(400, json={"error": "invalid_grant"})
    with pytest.raises(EngineError) as err:
        await a.access()
    assert err.value.code == "llm.chatgpt_refresh_failed"
    assert "rt-2" not in err.value.message + err.value.hint


async def test_signed_out_and_sign_out(rig: Rig, auth: Any) -> None:
    a, sink, _ = auth
    with pytest.raises(EngineError) as err:
        await a.access()
    assert err.value.code == "llm.chatgpt_signed_out"
    rig.secrets.set("chatgpt.refresh_token", "rt")
    a.sign_out()
    assert not a.signed_in() and sink.changes[-1]["remove"] == list(ca.TOKEN_NAMES)


@respx.mock
async def test_sign_in_is_refused_outside_hybrid(rig: Rig, auth: Any) -> None:
    a, _, _ = auth
    route = respx.post(ca.TOKEN_URL).respond(200, json=token_body())
    rig.mode.mode = NetworkMode.SYNC
    url = await a.start_login()
    state = dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(url).query))["state"]
    await browse(f"/auth/callback?code=abc&state={state}")
    await asyncio.wait_for(a._login, 5)  # noqa: SLF001
    assert route.call_count == 0 and not a.signed_in()
    assert "Hybrid" in (a.status()["error"] or "")


class Plan(BaseModel):
    kind: str


def sse(text: str) -> str:
    item = {"type": "message", "id": "m1", "role": "assistant", "status": "completed",
            "content": [{"type": "output_text", "text": text, "annotations": []}]}  # fmt: skip
    resp = {"id": "r1", "object": "response", "created_at": 1, "status": "completed",
            "model": "gpt-x", "output": [item],
            "usage": {"input_tokens": 10, "output_tokens": 5, "total_tokens": 15,
                      "input_tokens_details": {"cached_tokens": 0},
                      "output_tokens_details": {"reasoning_tokens": 0}}}  # fmt: skip
    events = [
        {"type": "response.created", "response": {**resp, "status": "in_progress", "output": []}},
        {"type": "response.output_item.added", "output_index": 0,
         "item": {**item, "status": "in_progress", "content": []}},
        {"type": "response.content_part.added", "item_id": "m1", "output_index": 0,
         "content_index": 0, "part": {"type": "output_text", "text": "", "annotations": []}},
        {"type": "response.output_text.delta", "item_id": "m1", "output_index": 0,
         "content_index": 0, "delta": text},
        {"type": "response.output_item.done", "output_index": 0, "item": item},
        {"type": "response.completed", "response": resp},
    ]  # fmt: skip
    return "".join(f"event: {e['type']}\ndata: {json.dumps(e)}\n\n" for e in events)


@respx.mock
async def test_call_uses_the_codex_endpoint_and_counts_tokens_not_dollars(rig: Rig) -> None:
    rig.secrets.set("chatgpt.refresh_token", "rt")
    rig.secrets.set("chatgpt.access_token", "at-live")
    rig.secrets.set("chatgpt.account_id", "acct-9")
    rig.secrets.set("chatgpt.expires_at", "9999999999")
    use_settings(
        rig,
        settings(
            llm_backend="chatgpt",
            llm_models=LlmModels(chatgpt=TierModels(light="gpt-x", reasoning="gpt-x")),
        ),
    )
    a = ca.ChatGptAuth(rig.gateway, rig.secrets, lambda: None)
    client = LlmClient(
        gateway=rig.gateway,
        http_client=rig.client._http,  # noqa: SLF001
        cost=rig.cost,
        cache=LlmCache(rig.db),
        secrets=rig.secrets,
        app_db=rig.db,
        settings_getter=lambda: rig._box["s"],  # type: ignore[attr-defined]  # noqa: SLF001
        mode_getter=rig.mode,
        chatgpt=a,
    )
    route = respx.post(CODEX).respond(
        200, text=sse('{"kind": "trend"}'), headers={"content-type": "text/event-stream"}
    )
    out = await client.call(
        "intent", [("system", "Be brief."), ("user", "Trend?")], schema=Plan, research_id="r"
    )
    assert out.structured == Plan(kind="trend") and out.cost_micros == 0
    req = route.calls[0].request
    sent = json.loads(req.content)
    assert req.headers["authorization"] == "Bearer at-live"
    assert req.headers["chatgpt-account-id"] == "acct-9" and req.headers["originator"] == "quantora"
    assert sent["store"] is False and sent["stream"] is True and "max_output_tokens" not in sent
    assert sent["input"][0]["role"] == "developer"
    (row,) = rows(rig.db, "SELECT * FROM llm_calls")
    assert row["backend"] == "chatgpt" and row["cost_usd_micros"] == 0
    assert row["input_tokens"] == 10 and row["output_tokens"] == 5


# -- auto mode: ChatGPT first, the API key as the backup -------------------------------


def auto_client(rig: Rig, *, signed_in: bool, api_key: bool = True) -> LlmClient:
    if signed_in:
        rig.secrets.set("chatgpt.refresh_token", "rt")
        rig.secrets.set("chatgpt.access_token", "at-live")
        rig.secrets.set("chatgpt.account_id", "acct-9")
        rig.secrets.set("chatgpt.expires_at", "9999999999")
    if not api_key:
        rig.secrets.remove("openai.api_key")
    use_settings(
        rig,
        settings(
            llm_backend="auto",
            llm_models=LlmModels(
                api_key=TierModels(light="m-small", reasoning="m-big"),
                chatgpt=TierModels(light="gpt-x", reasoning="gpt-x"),
            ),
        ),
    )
    return LlmClient(
        gateway=rig.gateway,
        http_client=rig.client._http,  # noqa: SLF001
        cost=rig.cost,
        cache=LlmCache(rig.db),
        secrets=rig.secrets,
        app_db=rig.db,
        settings_getter=lambda: rig._box["s"],  # type: ignore[attr-defined]  # noqa: SLF001
        mode_getter=rig.mode,
        chatgpt=ca.ChatGptAuth(rig.gateway, rig.secrets, lambda: None),
    )


API = "https://api.openai.com/v1/responses"
MSG = [("system", "Be brief."), ("user", "Trend?")]


def api_reply() -> dict[str, Any]:
    from tests.llm.fakes import text_response

    return text_response('{"kind": "api"}')


@respx.mock
async def test_auto_uses_chatgpt_when_it_can(rig: Rig) -> None:
    client = auto_client(rig, signed_in=True)
    chat = respx.post(CODEX).respond(200, text=sse('{"kind": "chat"}'))
    api = respx.post(API).respond(200, json=api_reply())
    out = await client.call("intent", MSG, schema=Plan)
    assert out.structured == Plan(kind="chat") and out.backend == "chatgpt"
    assert out.fell_back_from is None and chat.call_count == 1 and api.call_count == 0


@respx.mock
async def test_auto_falls_back_when_signed_out(rig: Rig) -> None:
    client = auto_client(rig, signed_in=False)
    chat = respx.post(CODEX).respond(200, text=sse('{"kind": "chat"}'))
    respx.post(API).respond(200, json=api_reply())
    out = await client.call("intent", MSG, schema=Plan)
    assert out.structured == Plan(kind="api") and out.backend == "api_key"
    assert "not signed in" in (out.fell_back_from or "") and chat.call_count == 0
    assert out.cost_micros > 0  # the API key costs money, and the ledger says which backend
    assert [r["backend"] for r in rows(rig.db, "SELECT backend FROM llm_calls")] == ["api_key"]


@respx.mock
async def test_auto_falls_back_on_a_plan_limit_and_on_our_own_caps(rig: Rig) -> None:
    client = auto_client(rig, signed_in=True)
    limited = respx.post(CODEX).respond(429, json={"error": {"type": "usage_limit_reached"}})
    respx.post(API).respond(200, json=api_reply())
    out = await client.call("intent", MSG, schema=Plan, schema_version="a")
    assert out.backend == "api_key" and out.fell_back_from
    # the token cap set in Settings counts as "limit reached" too
    s = rig._box["s"]  # type: ignore[attr-defined]  # noqa: SLF001
    use_settings(
        rig,
        s.model_copy(update={"budget": s.budget.model_copy(update={"chatgpt_day_requests": 0})}),
    )
    before = limited.call_count
    out = await client.call("intent", MSG, schema=Plan, schema_version="b")
    assert out.backend == "api_key" and limited.call_count == before


@respx.mock
async def test_auto_reports_the_first_reason_when_the_key_is_not_set_up(rig: Rig) -> None:
    client = auto_client(rig, signed_in=False, api_key=False)
    with pytest.raises(EngineError) as err:
        await client.call("intent", MSG, schema=Plan)
    assert err.value.code == "llm.chatgpt_signed_out"


@respx.mock
async def test_auto_does_not_fall_back_when_the_network_mode_refuses(rig: Rig) -> None:
    client = auto_client(rig, signed_in=True)
    rig.mode.mode = NetworkMode.SYNC
    api = respx.post(API).respond(200, json=api_reply())
    with pytest.raises(EngineError) as err:
        await client.call("intent", MSG, schema=Plan)
    assert err.value.code == "llm.needs_hybrid" and api.call_count == 0
    assert client.available() == (False, "llm.needs_hybrid")


# -- model list --------------------------------------------------------------------------


def test_parse_model_ids_reads_the_common_shapes() -> None:
    assert ca.parse_model_ids({"models": [{"slug": "a"}, {"id": "b"}, "c", {"slug": "a"}]}) == [
        "a",
        "b",
        "c",
    ]
    assert ca.parse_model_ids({"data": [{"model": "x", "visibility": "hide"}, {"id": "y"}]}) == [
        "y"
    ]
    assert ca.parse_model_ids(["m1", {"slug": "m2"}]) == ["m1", "m2"]
    with pytest.raises(ValueError):
        ca.parse_model_ids({"oops": 1})


@respx.mock
async def test_list_models_sends_the_session_and_returns_ids(rig: Rig) -> None:
    client = auto_client(rig, signed_in=True)
    route = respx.get(url__startswith=ca.MODELS_URL.split("?")[0]).respond(
        200, json={"models": [{"slug": "gpt-x"}, {"slug": "gpt-y"}]}
    )
    assert await client._chatgpt.list_models() == ["gpt-x", "gpt-y"]  # noqa: SLF001
    sent = route.calls.last.request
    assert sent.headers["authorization"] == "Bearer at-live"
    assert sent.headers["chatgpt-account-id"] == "acct-9"


@respx.mock
async def test_list_models_failures_are_plain(rig: Rig) -> None:
    client = auto_client(rig, signed_in=True)
    respx.get(url__startswith=ca.MODELS_URL.split("?")[0]).respond(404, json={})
    with pytest.raises(EngineError) as err:
        await client._chatgpt.list_models()  # noqa: SLF001
    assert err.value.code == "llm.chatgpt_models_unavailable"
    respx.get(url__startswith=ca.MODELS_URL.split("?")[0]).respond(200, json={"models": []})
    with pytest.raises(EngineError):
        await client._chatgpt.list_models()  # noqa: SLF001


def test_models_route_refuses_outside_hybrid(client: Any) -> None:
    from tests.conftest import AUTH

    got = client.post("/llm/chatgpt/models", headers=AUTH)
    assert got.json()["code"] == "llm.offline"
