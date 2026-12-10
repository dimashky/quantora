import json
from typing import Any

import pytest
import respx
from fastapi.testclient import TestClient

from quantora_engine.assistant import task as at
from quantora_engine.assistant.schemas import AssistantTurn, ViewState
from quantora_engine.context import EngineContext
from quantora_engine.core.errors import EngineError
from quantora_engine.core.settings import (
    LlmModels,
    LlmPrices,
    ModelPrice,
    SettingsPatch,
    TierModels,
)
from tests.api.seed import DAY, add_instrument, seed_bars
from tests.llm.fakes import KEY, URL, text_response


def seed(ctx: EngineContext) -> int:
    iid = add_instrument(ctx, "BTCUSDT", "crypto")
    seed_bars(ctx, iid, "1D", "binance", 120, step=DAY, session="na", scope="single_venue")
    return iid


def hybrid(ctx: EngineContext, *, confirm: bool = False) -> None:
    ctx.update_settings(
        SettingsPatch(
            llm_confirm_each_run=confirm,
            llm_models=LlmModels(
                api_key=TierModels(light="m-small", reasoning="m-big"),
                chatgpt=TierModels(light="", reasoning=""),
            ),
            llm_prices=LlmPrices(
                as_of="2026-12-09",
                models={
                    "m-small": ModelPrice(input=1.0, cached_input=0.1, output=4.0),
                    "m-big": ModelPrice(input=5.0, cached_input=0.5, output=20.0),
                },
            ),
        )
    )
    ctx.set_network_mode("hybrid")
    ctx.secrets.set("openai.api_key", KEY)


def action(type_: str, **kw: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        k: None
        for k in (
            "id params layer on panel tf ts shape points label color drawing_ids model_id horizon "
            "evidence_ids"
        ).split()
    }
    return {**base, "type": type_, **kw}


def turn(
    reply: str = "Done.", actions: list[dict[str, Any]] | None = None, fetch: Any = None
) -> str:
    return json.dumps(
        {
            "reply": reply,
            "evidence_ids": ["E1", "E99"],
            "actions": actions or [],
            "fetch": fetch or [],
        }
    )


def view(iid: int, **kw: Any) -> ViewState:
    return ViewState(instrument_id=iid, tf="1D", **kw)


def last_bar(ctx: EngineContext, iid: int) -> tuple[int, float]:
    from quantora_engine.research import tools as rt

    w = rt._window(ctx, iid, "1D", None, 50)  # noqa: SLF001
    return w.end, float(w.page.column("close").to_pylist()[-1])


def test_schema_is_strict_compatible() -> None:
    schema = AssistantTurn.model_json_schema()
    action_def = schema["$defs"]["Action"]
    assert set(action_def["required"]) == set(action_def["properties"])  # every field required
    assert action_def["additionalProperties"] is False


@respx.mock
async def test_turn_applies_valid_actions_and_rejects_bad_ones(ctx: EngineContext) -> None:
    iid = seed(ctx)
    hybrid(ctx)
    end, close = last_bar(ctx, iid)
    sid = ctx.assistant.create_session("t", confirmed=True)
    out = turn(
        "Added RSI and a level.",
        [
            action("indicator_add", id="rsi", params=[{"name": "n", "value": 14}]),
            action("indicator_add", id="nope"),
            action("indicator_add", id="rsi", params=[{"name": "n", "value": 5000}]),
            action("panel_show", panel="statistics"),
            action("layer_set", layer="structure", on=True),
            action("timeframe_set", tf="1m"),
            action("draw", shape="hline", points=[{"ts": end, "price": close}], label="Key level"),
            action("draw", shape="hline", points=[{"ts": end, "price": close * 100}], label="far"),
        ],
    )
    route = respx.post(URL).respond(200, json=text_response(out))
    res = await at.chat_turn(ctx, sid, "Add RSI and mark a level", view(iid))
    kinds = [a["type"] for a in res["actions"]]
    assert kinds == ["indicator_add", "panel_show", "layer_set", "draw"]
    assert res["evidence_ids"] == ["E1"]  # a made-up id is dropped
    assert len(res["rejected"]) == 4
    reasons = " ".join(r["reason"] for r in res["rejected"])
    assert "far outside" in reasons and "no indicator" in reasons and "no stored bars" in reasons
    assert len(ctx.assistant.drawings(iid, "1D")) == 1  # only the valid drawing is stored
    assert route.call_count == 1
    body = route.calls.last.request.content.decode()
    assert "BTCUSDT" in body and "E1" in body  # compact evidence, not bars
    assert [m["role"] for m in ctx.assistant.messages(sid)] == ["user", "assistant"]
    assert ctx.cost.ledger.run_cost(f"assistant:{sid}") > 0  # a per-session spend key


@respx.mock
async def test_banned_label_and_unknown_forecast_model_are_rejected(ctx: EngineContext) -> None:
    iid = seed(ctx)
    hybrid(ctx)
    end, close = last_bar(ctx, iid)
    sid = ctx.assistant.create_session("t", confirmed=True)
    acts = [
        action("draw", shape="marker", points=[{"ts": end, "price": close}], label="sell here"),
        action("request_forecast", model_id="nope-model", tf="1D", horizon=12),
        action("request_forecast", model_id="baseline:last", tf="1D", horizon=12),
    ]
    respx.post(URL).respond(200, json=text_response(turn("ok", acts)))
    res = await at.chat_turn(ctx, sid, "x", view(iid))
    assert "not allowed" in res["rejected"][0]["reason"]
    assert "no forecasting model" in res["rejected"][1]["reason"]
    assert ctx.assistant.drawings(iid, "1D") == []
    assert res["actions"][0]["needs_confirmation"] is True  # only a request: it never runs here


@respx.mock
async def test_indicators_respect_the_chart_limit_together(ctx: EngineContext) -> None:
    iid = seed(ctx)
    hybrid(ctx)
    sid = ctx.assistant.create_session("t", confirmed=True)
    on = [{"id": i} for i in ("sma", "ema", "atr")]
    acts = [action("indicator_add", id=i) for i in ("rsi", "obv", "cci", "roc", "willr", "hv")]
    respx.post(URL).respond(200, json=text_response(turn("ok", acts)))
    res = await at.chat_turn(ctx, sid, "add lots", view(iid, indicators=on))
    assert len(res["actions"]) == 5 and len(res["rejected"]) == 1  # 3 + 5 = 8, the limit


@respx.mock
async def test_a_fetch_round_adds_evidence_then_answers(ctx: EngineContext) -> None:
    iid = seed(ctx)
    hybrid(ctx)
    sid = ctx.assistant.create_session("t", confirmed=True)
    fetch = [{"tool": "levels", "indicator_ids": None, "k": 5, "n": None}]
    respx.post(URL).mock(
        side_effect=[
            __import__("httpx").Response(200, json=text_response(turn("one sec", None, fetch))),
            __import__("httpx").Response(200, json=text_response(turn("Levels shown.", []))),
        ]
    )
    res = await at.chat_turn(ctx, sid, "where is support?", view(iid))
    assert res["llm_calls"] == 2 and res["reply"] == "Levels shown."


@respx.mock
async def test_levels_come_with_the_first_call(ctx: EngineContext) -> None:
    iid = seed(ctx)
    hybrid(ctx)
    sid = ctx.assistant.create_session("t", confirmed=True)
    route = respx.post(URL).respond(200, json=text_response(turn("Done.")))
    res = await at.chat_turn(ctx, sid, "mark the key levels", view(iid))
    assert res["llm_calls"] == 1
    sent = route.calls[0].request.content.decode()
    assert "levels" in sent
    assert "Never promise to do something later" in sent


@respx.mock
async def test_forbidden_wording_is_removed_from_the_reply(ctx: EngineContext) -> None:
    iid = seed(ctx)
    hybrid(ctx)
    sid = ctx.assistant.create_session("t", confirmed=True)
    reply = (
        "The close rose 3%. Price will rise tomorrow. You should buy now. The line will be drawn."
    )
    respx.post(URL).respond(200, json=text_response(turn(reply)))
    res = await at.chat_turn(ctx, sid, "what now?", view(iid))
    assert res["reply"] == "The close rose 3%. The line will be drawn."
    respx.post(URL).respond(200, json=text_response(turn("You should buy.")))
    res = await at.chat_turn(ctx, sid, "again", view(iid))
    assert res["reply"] == at.SAFE_REPLY


@respx.mock
async def test_clear_and_restore_drawings(ctx: EngineContext) -> None:
    iid = seed(ctx)
    hybrid(ctx)
    end, close = last_bar(ctx, iid)
    sid = ctx.assistant.create_session("t", confirmed=True)
    respx.post(URL).respond(
        200,
        json=text_response(
            turn(
                "ok",
                [action("draw", shape="hline", points=[{"ts": end, "price": close}], label="L")],
            )
        ),
    )
    first = await at.chat_turn(ctx, sid, "mark", view(iid))
    did = first["actions"][0]["drawing"]["id"]
    respx.post(URL).respond(200, json=text_response(turn("cleared", [action("drawings_clear")])))
    res = await at.chat_turn(ctx, sid, "clear", view(iid))
    assert res["actions"][0]["drawing_ids"] == [did]
    assert ctx.assistant.drawings(iid, "1D") == []
    assert ctx.assistant.set_deleted(did, False) and len(ctx.assistant.drawings(iid, "1D")) == 1


@respx.mock
async def test_drawings_keep_their_color_and_default_to_amber(ctx: EngineContext) -> None:
    iid = seed(ctx)
    hybrid(ctx)
    end, close = last_bar(ctx, iid)
    sid = ctx.assistant.create_session("t", confirmed=True)
    pt = [{"ts": end, "price": close}]
    respx.post(URL).respond(
        200,
        json=text_response(
            turn(
                "ok",
                [
                    action("draw", shape="hline", points=pt, label="Support", color="green"),
                    action("draw", shape="hline", points=pt, label="Plain"),
                ],
            )
        ),
    )
    await at.chat_turn(ctx, sid, "mark", view(iid))
    colors = {d["label"]: d["color"] for d in ctx.assistant.drawings(iid, "1D")}
    assert colors == {"Support": "green", "Plain": "amber"}


def test_a_color_outside_the_palette_does_not_validate() -> None:
    import pytest
    from pydantic import ValidationError

    from quantora_engine.assistant.schemas import Action

    base = {k: None for k in Action.model_fields}
    with pytest.raises(ValidationError):
        Action.model_validate({**base, "type": "draw", "color": "#ff0000"})


@respx.mock
async def test_unconfirmed_session_sends_nothing(ctx: EngineContext) -> None:
    iid = seed(ctx)
    hybrid(ctx, confirm=True)
    sid = ctx.assistant.create_session("t", confirmed=False)
    route = respx.post(URL).respond(200, json=text_response(turn()))
    with pytest.raises(EngineError) as err:
        await at.chat_turn(ctx, sid, "hi", view(iid))
    assert err.value.code == "assistant.needs_confirmation" and route.call_count == 0
    ctx.assistant.confirm(sid)
    await at.chat_turn(ctx, sid, "hi", view(iid))
    assert route.call_count == 1


async def test_offline_refuses_without_sending(ctx: EngineContext) -> None:
    iid = seed(ctx)
    hybrid(ctx)
    ctx.set_network_mode("offline")
    sid = ctx.assistant.create_session("t", confirmed=True)
    with pytest.raises(EngineError) as err:
        await at.chat_turn(ctx, sid, "hi", view(iid))
    assert err.value.code == "llm.offline"


@respx.mock
def test_routes_session_confirm_chat_drawings(client: TestClient, ctx: EngineContext) -> None:
    from tests.conftest import AUTH

    iid = seed(ctx)
    hybrid(ctx, confirm=True)
    v = {"instrument_id": iid, "tf": "1D"}
    made = client.post("/assistant/sessions", json={"view": v}, headers=AUTH)
    assert made.status_code == 201 and made.json()["awaiting_confirmation"] is True
    sid = made.json()["session_id"]
    assert "BTCUSDT" in json.dumps(made.json()["payload_preview"])
    blocked = client.post(
        f"/assistant/sessions/{sid}/chat", json={"question": "hi", "view": v}, headers=AUTH
    )
    assert blocked.status_code == 409 and blocked.json()["code"] == "assistant.needs_confirmation"
    assert client.post(f"/assistant/sessions/{sid}/confirm", headers=AUTH).status_code == 204
    respx.post(URL).respond(200, json=text_response(turn("Hello.")))
    ok = client.post(
        f"/assistant/sessions/{sid}/chat", json={"question": "hi", "view": v}, headers=AUTH
    )
    assert ok.status_code == 200 and ok.json()["reply"] == "Hello."
    assert (
        client.get(f"/assistant/sessions/{sid}/messages", headers=AUTH).json()[0]["role"] == "user"
    )
    assert client.get(f"/drawings?instrument_id={iid}", headers=AUTH).json() == []
    assert client.delete("/drawings/nope", headers=AUTH).status_code == 404
