import json
import os
import socket
from typing import Any

import pytest
import respx
from pydantic import BaseModel

from quantora_engine.core.errors import EngineError
from quantora_engine.core.settings import Budget
from quantora_engine.net.gateway import NetworkMode
from tests.llm.fakes import (
    KEY,
    URL,
    Rig,
    rows,
    settings,
    text_response,
    tool_response,
    use_settings,
)


class Plan(BaseModel):
    kind: str
    horizon: int


MESSAGES = [("system", "Be brief."), ("user", "What is the trend?")]
PLAN_JSON = json.dumps({"kind": "trend", "horizon": 5})


@respx.mock
async def test_structured_call_ledger_audit_event_spend(rig: Rig) -> None:
    route = respx.post(URL).respond(200, json=text_response(PLAN_JSON))
    out = await rig.client.call("intent", MESSAGES, schema=Plan, research_id="r1")
    assert out.structured == Plan(kind="trend", horizon=5) and not out.cached
    # 60 fresh x 1.0 + 40 cached x 0.1 + 20 output x 4.0
    assert out.cost_micros == 144 and out.usage.cached_tokens == 40
    assert out.usage.reasoning_tokens == 5
    sent = json.loads(route.calls[0].request.content)
    assert sent["store"] is False and sent["model"] == "m-small"
    assert sent["text"]["format"]["strict"] is True
    ledger = rows(rig.db, "SELECT * FROM llm_calls")
    assert [(r["status"], r["cost_usd_micros"], r["research_id"]) for r in ledger] == [
        ("ok", 144, "r1")
    ]
    audit = rows(rig.db, "SELECT * FROM audit_log WHERE kind = 'llm'")
    detail = json.loads(audit[0]["detail"])
    assert detail["cost_usd_micros"] == 144 and detail["tier"] == "light"
    blob = json.dumps(rows(rig.db, "SELECT * FROM audit_log"))
    assert "What is the trend" not in blob and KEY not in blob
    assert rig.cost.spend("day").cost_micros == 144
    assert rig.events == [1]


@respx.mock
async def test_repeat_is_cached_and_free(rig: Rig) -> None:
    route = respx.post(URL).respond(200, json=text_response(PLAN_JSON))
    await rig.client.call("intent", MESSAGES, schema=Plan)
    again = await rig.client.call("intent", MESSAGES, schema=Plan)
    assert (
        again.cached
        and again.cost_micros == 0
        and again.structured == Plan(kind="trend", horizon=5)
    )
    assert route.call_count == 1
    assert [r["status"] for r in rows(rig.db, "SELECT status FROM llm_calls")] == ["ok", "cached"]
    assert rig.cost.spend("day").cost_micros == 144


@respx.mock
@pytest.mark.parametrize(
    ("mode", "code"),
    [(NetworkMode.OFFLINE, "llm.offline"), (NetworkMode.SYNC, "llm.needs_hybrid")],
)
async def test_offline_and_sync_refuse_with_nothing_sent(
    rig: Rig, mode: NetworkMode, code: str
) -> None:
    rig.mode.mode = mode
    route = respx.post(URL).respond(200, json=text_response(PLAN_JSON))
    with pytest.raises(EngineError) as err:
        await rig.client.call("intent", MESSAGES, schema=Plan)
    assert err.value.code == code and route.call_count == 0
    assert rows(rig.db, "SELECT * FROM llm_calls") == []
    assert rig.client.available() == (False, code)


@respx.mock
async def test_refusals_before_sending(rig: Rig) -> None:
    route = respx.post(URL).respond(200, json=text_response(PLAN_JSON))
    rig.secrets.remove("openai.api_key")
    with pytest.raises(EngineError) as e1:
        await rig.client.call("intent", MESSAGES, schema=Plan)
    assert e1.value.code == "llm.no_credentials"
    rig.secrets.set("openai.api_key", KEY)

    use_settings(rig, settings(llm_max_input_chars=1000))
    with pytest.raises(EngineError) as e2:
        await rig.client.call("intent", [("user", "x" * 2000)], schema=Plan)
    assert e2.value.code == "llm.payload_too_large"

    use_settings(
        rig,
        settings(
            llm_models=settings().llm_models.model_copy(
                update={"api_key": settings().llm_models.chatgpt}
            )
        ),
    )
    with pytest.raises(EngineError) as e3:
        await rig.client.call("intent", MESSAGES, schema=Plan)
    assert e3.value.code == "llm.model_unknown"

    use_settings(rig, settings(llm_prices=settings().llm_prices.model_copy(update={"models": {}})))
    with pytest.raises(EngineError) as e4:
        await rig.client.call("intent", MESSAGES, schema=Plan)
    assert e4.value.code == "cost.price_missing"

    use_settings(rig, settings(budget=Budget(call_usd=0.0000001)))
    with pytest.raises(EngineError) as e5:
        await rig.client.call("intent", MESSAGES, schema=Plan, max_output_tokens=1000)
    assert e5.value.code == "cost.budget_exceeded"
    assert route.call_count == 0
    assert [r["status"] for r in rows(rig.db, "SELECT status FROM llm_calls")] == ["refused"]


@respx.mock
async def test_env_key_is_never_used_and_tracing_is_off(
    rig: Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("OPENAI_API_KEY", "sk-env-canary")
    route = respx.post(URL).respond(200, json=text_response("hi"))
    await rig.client.call("test", MESSAGES)
    auth = route.calls[0].request.headers["authorization"]
    assert auth == f"Bearer {KEY}" and "canary" not in auth
    assert os.environ["LANGSMITH_TRACING"] == "false"
    assert os.environ["LANGCHAIN_TRACING_V2"] == "false"


@respx.mock
async def test_no_socket_outside_the_mock(rig: Rig, monkeypatch: pytest.MonkeyPatch) -> None:
    def refuse(*_: Any, **__: Any) -> None:
        raise AssertionError("a real socket was opened")

    monkeypatch.setattr(socket.socket, "connect", refuse)
    respx.post(URL).respond(200, json=text_response(PLAN_JSON))
    out = await rig.client.call("intent", MESSAGES, schema=Plan)
    assert out.structured is not None


@respx.mock
async def test_http_errors_map_and_release(rig: Rig) -> None:
    respx.post(URL).respond(
        401, json={"error": {"message": "bad key", "type": "invalid_request_error"}}
    )
    with pytest.raises(EngineError) as e1:
        await rig.client.call("test", MESSAGES)
    assert e1.value.code == "llm.auth_failed"
    respx.post(URL).respond(429, json={"error": {"message": "slow", "type": "rate_limit"}})
    with pytest.raises(EngineError) as e2:
        await rig.client.call("test", [("user", "again")])
    assert e2.value.code == "provider.rate_limited"  # the gateway's own, after its retries
    statuses = [(r["status"], r["error_code"]) for r in rows(rig.db, "SELECT * FROM llm_calls")]
    assert statuses[0] == ("failed", "llm.auth_failed")
    assert rig.cost.spend("day").cost_micros == 0 and rig.events == []
    assert KEY not in json.dumps(rows(rig.db, "SELECT * FROM audit_log"))


@respx.mock
async def test_bad_shape_is_refused_not_used(rig: Rig) -> None:
    respx.post(URL).respond(200, json=text_response('{"kind": 5}'))
    with pytest.raises(EngineError) as err:
        await rig.client.call("intent", MESSAGES, schema=Plan)
    assert err.value.code in {"llm.refused_schema", "llm.failed"}
    assert rows(rig.db, "SELECT status FROM llm_calls")[0]["status"] == "failed"


@respx.mock
async def test_tool_call(rig: Rig) -> None:
    class GetStats(BaseModel):
        symbol: str

    respx.post(URL).respond(200, json=tool_response("GetStats", {"symbol": "BTCUSDT"}))
    out = await rig.client.call("intent", MESSAGES, tools=[GetStats])
    assert out.tool_calls[0]["name"] == "GetStats" and out.tool_calls[0]["args"] == {
        "symbol": "BTCUSDT"
    }
    assert out.cost_micros == 144
