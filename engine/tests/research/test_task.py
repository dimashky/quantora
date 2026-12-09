import asyncio
import json
from typing import Any

import respx
from fastapi.testclient import TestClient

from quantora_engine.context import EngineContext
from quantora_engine.core.settings import (
    LlmModels,
    LlmPrices,
    ModelPrice,
    SettingsPatch,
    TierModels,
)
from quantora_engine.research.plan import find_instrument, local_intent
from tests.api.seed import DAY, add_instrument, seed_bars
from tests.llm.fakes import KEY, URL, text_response

Q = "Why is BTCUSDT trending? Explain the daily momentum."


def seed(ctx: EngineContext) -> int:
    iid = add_instrument(ctx, "BTCUSDT", "crypto")
    seed_bars(ctx, iid, "1D", "binance", 120, step=DAY, session="na", scope="single_venue")
    return iid


async def wait(ctx: EngineContext, run_id: str, *states: str) -> dict[str, Any]:
    for _ in range(400):
        run = ctx.research.run(run_id)
        if run and run["status"] in states:
            return run
        await asyncio.sleep(0.05)
    raise AssertionError(f"run stayed {ctx.research.run(run_id)}")


def hybrid(ctx: EngineContext, *, confirm: bool) -> None:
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


def intent_json() -> str:
    return json.dumps(
        {
            "question_type": "trend",
            "symbol": "BTCUSDT",
            "timeframes": ["1D"],
            "horizon": 0,
            "needs_reasoning": True,
        }
    )


def claims(*items: tuple[str, str, list[str]]) -> list[dict[str, Any]]:
    return [{"text": t, "kind": k, "evidence_ids": ids} for t, k, ids in items]


def report_json(first_id: str) -> str:
    empty: list[dict[str, Any]] = []
    body = {
        k: empty
        for k in (
            "executive_summary technical volume patterns forecasts model_agreement "
            "contradictory scenarios uncertainty"
        ).split()
    }
    body["executive_summary"] = claims(
        ("The close rose over the window.", "fact", [first_id]),
        ("Price will keep rising.", "interpretation", [first_id]),  # banned wording
        ("A claim with a made-up source.", "fact", ["E99"]),
    )
    return json.dumps(body)


def test_local_parser_and_instrument_matching(ctx: EngineContext) -> None:
    seed(ctx)
    assert local_intent("forecast BTCUSDT 10 days ahead").question_type == "forecast"
    assert local_intent("forecast BTCUSDT 10 days ahead").horizon == 10
    assert local_intent("is volume confirming the breakout").question_type == "volume"
    assert find_instrument(ctx, "how is btcusdt doing", "") is not None
    assert find_instrument(ctx, "how is ETHUSDT doing", "") is None
    assert find_instrument(ctx, "anything", "BTCUSDT") is not None


async def test_offline_run_gives_a_local_report(ctx: EngineContext) -> None:
    seed(ctx)
    from quantora_engine.research.task import submit_research

    started = submit_research(ctx, "Give me an overview of BTCUSDT daily", None)
    run = await wait(ctx, started["run_id"], "completed", "failed")
    assert run["status"] == "completed"
    rep = ctx.research.report(started["run_id"])
    assert rep is not None and rep["report"]["mode"] == "local"
    assert "Local report" in rep["report"]["banner"]
    assert "offline" in " ".join(s["note"] for s in rep["report"]["sections"])
    titles = [s["title"] for s in rep["report"]["sections"]]
    assert "Fundamental analysis" in titles and "News and sentiment" in titles
    ids = {r["id"] for r in ctx.research.evidence(started["run_id"])}
    assert ids and all(
        i in ids for s in rep["report"]["sections"] for c in s["claims"] for i in c["evidence_ids"]
    )
    assert ctx.cost.ledger.run_cost(started["run_id"]) == 0
    assert [m["role"] for m in ctx.research.messages(started["session_id"])] == [
        "user",
        "assistant",
    ]


async def test_unknown_symbol_is_reported_not_fetched(ctx: EngineContext) -> None:
    seed(ctx)
    from quantora_engine.research.task import submit_research

    started = submit_research(ctx, "Overview of ETHUSDT please", None)
    await wait(ctx, started["run_id"], "completed")
    rep = ctx.research.report(started["run_id"])
    assert rep is not None
    assert any(c["code"] == "missing_information" for c in rep["report"]["concerns"])
    assert ctx.research.evidence(started["run_id"]) == []


@respx.mock
async def test_ai_run_strips_bad_claims_and_records_cost(ctx: EngineContext) -> None:
    seed(ctx)
    hybrid(ctx, confirm=False)
    from quantora_engine.research.task import submit_research

    route = respx.post(URL).mock(
        side_effect=[
            respx.MockResponse(200, json=text_response(intent_json())),
            respx.MockResponse(200, json=text_response(report_json("E1"))),
        ]
    )
    started = submit_research(ctx, Q, None)
    run = await wait(ctx, started["run_id"], "completed", "failed")
    assert run["status"] == "completed", run
    assert route.call_count == 2
    rep = ctx.research.report(started["run_id"])
    assert rep is not None and rep["report"]["mode"] == "ai"
    summary = next(s for s in rep["report"]["sections"] if s["key"] == "executive_summary")
    assert [c["text"] for c in summary["claims"]] == ["The close rose over the window."]
    codes = [c["code"] for c in rep["report"]["concerns"]]
    assert "claims_removed" in codes
    assert run["cost_usd_micros"] > 0 and run["cost_usd_micros"] == ctx.cost.ledger.run_cost(
        started["run_id"]
    )
    sent = json.dumps([json.loads(c.request.content) for c in route.calls])
    assert "open" not in json.loads(route.calls[1].request.content)["input"][1]["content"][:0]
    assert KEY not in sent and '"bars"' not in sent


@respx.mock
async def test_confirmation_comes_before_any_call(
    ctx: EngineContext, client: TestClient, auth: dict[str, str]
) -> None:
    seed(ctx)
    hybrid(ctx, confirm=True)
    route = respx.post(URL).mock(
        side_effect=[
            respx.MockResponse(200, json=text_response(intent_json())),
            respx.MockResponse(200, json=text_response(report_json("E1"))),
        ]
    )
    r = client.post("/research", json={"question": Q}, headers=auth)
    assert r.status_code == 202, r.text
    run_id = r.json()["run_id"]
    for _ in range(200):
        task = ctx.queue.get(r.json()["task_id"])
        if task.state.value == "awaiting_confirmation":
            break
        await asyncio.sleep(0.05)
    assert task.state.value == "awaiting_confirmation" and route.call_count == 0
    assert task.result and task.result["kind"] == "research_confirm"
    assert client.post("/research", json={"question": Q}, headers=auth).status_code == 409
    assert client.post(f"/research/runs/{run_id}/confirm", headers=auth).status_code == 204
    await wait(ctx, run_id, "completed", "failed")
    assert route.call_count == 2
    detail = client.get(f"/research/runs/{run_id}", headers=auth).json()
    assert detail["report"]["mode"] == "ai" and detail["rendered_md"].startswith("# ")
    assert client.get("/research/sessions", params={"q": "trending"}, headers=auth).json()
    assert client.post("/research/clear", headers=auth).json()["removed"] == 1


@respx.mock
async def test_budget_spent_falls_back_to_the_local_report(ctx: EngineContext) -> None:
    seed(ctx)
    hybrid(ctx, confirm=False)
    from quantora_engine.core.settings import Budget

    ctx.update_settings(SettingsPatch(budget=Budget(month_usd=0, day_usd=0, run_usd=0, call_usd=0)))
    route = respx.post(URL).respond(200, json=text_response(intent_json()))
    from quantora_engine.research.task import submit_research

    started = submit_research(ctx, Q, None)
    run = await wait(ctx, started["run_id"], "completed", "failed")
    assert run["status"] == "completed" and route.call_count == 0
    rep = ctx.research.report(started["run_id"])
    assert rep is not None and rep["report"]["mode"] == "local"
