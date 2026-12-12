import httpx
import pytest

from quantora_engine.assistant.chart_analysis import build_context, build_setup
from quantora_engine.assistant.schemas import ViewState
from quantora_engine.context import EngineContext
from tests.api.seed import DAY, HOUR, add_instrument, seed_bars


@pytest.mark.parametrize(
    ("bias", "close", "entry", "exit_", "stop", "move"),
    [("upward", 105, 100, 110, 95, 10), ("downward", 95, 100, 90, 105, 10)],
)
def test_retest_uses_directional_prices_and_engine_math(
    bias: str, close: float, entry: float, exit_: float, stop: float, move: float
) -> None:
    setup = build_setup(bias, close, entry, exit_, stop, ["levels"])
    assert setup is not None
    assert setup.potential_move_pct == move
    assert setup.reward_risk_ratio == 2
    assert setup.evidence_ids == ["levels"]


@pytest.mark.parametrize(
    "bias,close,entry,exit_,stop",
    [
        ("sideways", 100, 100, 110, 95),
        ("upward", 110, 100, 110, 95),
        ("upward", 105, 100, 110, 100),
        ("downward", 95, 100, 90, 99),
        ("upward", 105, 100, 110, 0),
    ],
)
def test_ineligible_retests_are_omitted(
    bias: str, close: float, entry: float, exit_: float, stop: float
) -> None:
    assert build_setup(bias, close, entry, exit_, stop, ["levels"]) is None


def test_historical_context_uses_visible_range_and_earlier_warmup(ctx: EngineContext) -> None:
    iid = add_instrument(ctx, "BTCUSDT", "crypto")
    ts = seed_bars(ctx, iid, "1D", "binance", 120, step=DAY, session="na")
    context = build_context(
        ctx,
        ViewState(
            instrument_id=iid,
            tf="1D",
            source="binance",
            sessions="all",
            visible_from_ms=ts[76],
            visible_to_ms=ts[85],
        ),
    )
    assert context.bias == "upward"
    assert context.visible_from_ms == ts[76]
    assert context.visible_through_ms == ts[85]
    assert context.close == 185
    assert context.as_of_ms == ts[85] + DAY
    assert context.historical


def _analysis_response(indicator: str, *, tool: str | None = None) -> str:
    import json

    return json.dumps(
        {
            "summary": "The price climbed across the visible window.",
            "evidence_ids": ["E1", "E2"],
            "indicators": [{"id": indicator, "params": []}],
            "drawings": [
                {
                    "shape": "hline",
                    "anchor_ids": ["high"],
                    "label": "Visible high",
                    "color": "amber",
                }
            ],
            "fetch": [{"tool": tool, "indicator_ids": []}] if tool is not None else [],
        }
    )


def test_chart_drafts_apply_with_revision_check_and_support_undo(client, ctx, auth):
    import respx

    from tests.assistant.test_assistant import hybrid
    from tests.llm.fakes import URL, text_response

    iid = add_instrument(ctx, "TEST")
    ts = seed_bars(ctx, iid, "1D", "alpaca", 120, step=DAY)
    hybrid(ctx)
    key = {"instrument_id": iid, "tf": "1D", "source": "alpaca", "sessions": "regular"}
    view = {**key, "visible_from_ms": ts[76], "visible_to_ms": ts[84]}
    session = client.post("/assistant/sessions", headers=auth, json={"view": view})
    route = f"/assistant/sessions/{session.json()['session_id']}/chat"
    with respx.mock as mock:
        mock.post(URL).respond(200, json=text_response(_analysis_response("rsi")))
        first = client.post(
            route,
            headers=auth,
            json={
                "view": view,
                "question": "Analyze chart",
                "analyze": True,
            },
        )
    assert first.status_code == 200, first.text
    draft = first.json()["analysis"]
    assert draft["snapshot"]["visible_through_ms"] == ts[84]
    assert draft["snapshot"]["drawings"][0]["evidence_ids"] == ["E1"]
    assert client.get("/assistant/analysis", headers=auth, params=key).json() is None
    apply = client.post(
        "/assistant/analysis/apply",
        headers=auth,
        json={
            "draft_id": draft["draft_id"],
        },
    )
    assert apply.status_code == 200, apply.text
    assert apply.json()["revision"] == 1
    assert (
        client.post(
            "/assistant/analysis/apply",
            headers=auth,
            json={
                "draft_id": draft["draft_id"],
            },
        ).json()
        == apply.json()
    )
    assert client.get("/assistant/analysis", headers=auth, params=key).json() == apply.json()

    with respx.mock as mock:
        mock.post(URL).respond(200, json=text_response(_analysis_response("sma")))
        requests = [
            client.post(
                route,
                headers=auth,
                json={
                    "view": view,
                    "question": "Find a different indicator",
                    "analyze": True,
                },
            )
            for _ in range(2)
        ]
    drafts = [response.json()["analysis"] for response in requests]
    applied = client.post(
        "/assistant/analysis/apply",
        headers=auth,
        json={
            "draft_id": drafts[0]["draft_id"],
        },
    )
    assert applied.json()["indicators"][0]["id"] == "sma"
    assert applied.json()["revision"] == 2
    assert (
        client.post(
            "/assistant/analysis/apply",
            headers=auth,
            json={
                "draft_id": drafts[1]["draft_id"],
            },
        ).status_code
        == 409
    )
    undo = client.post("/assistant/analysis/undo", headers=auth, json={**key, "revision": 2})
    assert undo.json()["indicators"][0]["id"] == "rsi"
    assert undo.json()["revision"] == 3


async def test_approved_remote_research_failure_preserves_local_result(ctx, monkeypatch):
    from unittest.mock import AsyncMock

    import respx

    from quantora_engine.assistant import chart_analysis
    from quantora_engine.assistant.task import chat_turn
    from quantora_engine.core.errors import EngineError
    from quantora_engine.research.mcp import RemoteTool
    from tests.assistant.test_assistant import hybrid
    from tests.llm.fakes import URL, text_response

    iid = add_instrument(ctx, "TEST")
    ts = seed_bars(ctx, iid, "1D", "alpaca", 120, step=DAY)
    hybrid(ctx)
    tool = "mcp:abc:news"
    monkeypatch.setattr(
        chart_analysis, "approved_tools", lambda _: [RemoteTool(tool, "news", "News")]
    )
    run = AsyncMock(side_effect=EngineError("mcp.unavailable", "News provider was unavailable."))
    monkeypatch.setattr(chart_analysis, "run_remote_tool", run)
    view = ViewState(
        instrument_id=iid,
        tf="1D",
        source="alpaca",
        visible_from_ms=ts[75],
        visible_to_ms=ts[85],
    )
    session = ctx.assistant.create_session("Analysis", confirmed=True)
    with respx.mock as mock:
        mock.post(URL).side_effect = [
            httpx.Response(200, json=text_response(_analysis_response("rsi", tool=tool))),
            httpx.Response(200, json=text_response(_analysis_response("rsi"))),
        ]
        result = await chat_turn(ctx, session, "Analyze chart", view, analyze=True)
    assert result["llm_calls"] == 2
    assert result["analysis"].snapshot.indicators[0].id == "rsi"
    assert "News provider was unavailable." in result["analysis"].snapshot.notes[0]
    assert run.await_args.kwargs["symbol"] == "TEST"
    assert run.await_args.kwargs["historical"] is True


async def test_broad_chat_routes_to_analysis_without_applying_legacy_actions(ctx):
    import respx

    from quantora_engine.assistant.task import chat_turn
    from tests.assistant.test_assistant import hybrid, turn
    from tests.llm.fakes import URL, text_response

    iid = add_instrument(ctx, "TEST")
    ts = seed_bars(ctx, iid, "1D", "alpaca", 120, step=DAY)
    hybrid(ctx)
    view = ViewState(
        instrument_id=iid,
        tf="1D",
        source="alpaca",
        visible_from_ms=ts[75],
        visible_to_ms=ts[85],
    )
    session = ctx.assistant.create_session("Analysis", confirmed=True)
    with respx.mock as mock:
        routing = turn(
            fetch=[
                {
                    "tool": "chart_analysis",
                    "indicator_ids": None,
                    "k": None,
                    "n": None,
                }
            ]
        )
        mock.post(URL).side_effect = [
            httpx.Response(200, json=text_response(routing)),
            httpx.Response(200, json=text_response(_analysis_response("rsi"))),
        ]
        result = await chat_turn(ctx, session, "What is your overall read?", view)
    assert result["llm_calls"] == 2
    assert result["actions"] == []
    assert result["analysis"].snapshot.bias == "upward"
    assert [row["role"] for row in ctx.assistant.messages(session)] == ["user", "assistant"]


def test_equity_daily_cutoff_is_actual_session_end():
    from datetime import datetime
    from zoneinfo import ZoneInfo

    from quantora_engine.assistant.chart_analysis import _period_end

    ny = ZoneInfo("America/New_York")
    start = int(datetime(2025, 11, 26, tzinfo=ny).timestamp() * 1000)
    end = int(datetime(2025, 11, 26, 20, tzinfo=ny).timestamp() * 1000)
    assert _period_end(start, "1D", "equity") == end


def test_comparison_uses_last_closed_bar_per_timeframe(ctx: EngineContext) -> None:
    from quantora_engine.assistant.comparison import _timeframes

    iid = add_instrument(ctx, "BTCUSDT", "crypto")
    ts = seed_bars(ctx, iid, "1D", "binance", 100, step=DAY, session="na")
    seed_bars(ctx, iid, "1W", "binance", 30, step=7 * DAY, session="na", t0=ts[0])
    chart = build_context(
        ctx, ViewState(
            instrument_id=iid, tf="1D", source="binance", sessions="all",
            visible_from_ms=ts[60], visible_to_ms=ts[64],
        ),
    )  # fmt: skip
    evidence, notes = _timeframes(ctx, chart)
    weekly, daily = evidence
    assert weekly.summary["last_ts"] == ts[56]
    assert daily.summary["last_ts"] == ts[64]
    assert weekly.as_of_ms == ts[63]
    assert daily.as_of_ms == chart.as_of_ms
    assert any("1W has insufficient history" in note for note in notes)


def test_setup_comparison_requires_level_anchors_and_clear_data(ctx: EngineContext) -> None:
    from dataclasses import replace

    from quantora_engine.assistant.chart_analysis import Anchor
    from quantora_engine.assistant.comparison import _scenario
    from quantora_engine.assistant.schemas import Point

    iid = add_instrument(ctx, "BTCUSDT", "crypto")
    ts = seed_bars(ctx, iid, "1D", "binance", 100, step=DAY, session="na")
    chart = build_context(
        ctx, ViewState(
            instrument_id=iid, tf="1D", source="binance", sessions="all",
            visible_from_ms=ts[60], visible_to_ms=ts[64],
        ),
    )  # fmt: skip
    anchors = {
        str(price): Anchor(Point(ts=ts[64], price=price), "E3", "level")
        for price in (80, 95, 110, 130)
    }
    chart = replace(chart, close=100, anchors=anchors, setup_blocked=False)
    up, down = _scenario(chart, "upward"), _scenario(chart, "downward")
    assert up is not None and down is not None
    assert (up.entry, up.take_profit, up.invalidation) == (110, 130, 95)
    assert (down.entry, down.take_profit, down.invalidation) == (95, 80, 110)
    assert up.evidence_ids == ["E3"]
    assert _scenario(replace(chart, setup_blocked=True), "upward") is None
    assert _scenario(replace(chart, anchors={}), "downward") is None


@pytest.mark.parametrize("mode", [None, "setup_comparison"])
def test_setup_comparison_follow_up_reuses_result_evidence(client, ctx, auth, mode):
    import json

    import respx

    from tests.assistant.test_assistant import hybrid, turn
    from tests.llm.fakes import URL, text_response

    iid = add_instrument(ctx, "BTCUSDT", "crypto")
    ts = seed_bars(ctx, iid, "1D", "binance", 100, step=DAY, session="na")
    hybrid(ctx)
    view = {
        "instrument_id": iid, "tf": "1D", "source": "binance", "sessions": "all",
        "visible_from_ms": ts[60], "visible_to_ms": ts[64],
    }  # fmt: skip
    session = client.post("/assistant/sessions", headers=auth, json={"view": view})
    route = f"/assistant/sessions/{session.json()['session_id']}/chat"
    with respx.mock as mock:
        provider = mock.post(URL).respond(
            200, json=text_response('{"summary":"Evidence is limited.","evidence_ids":["E1"]}')
        )
        first = client.post(route, headers=auth, json={
            "view": view, "question": "Compare hypothetical setups", "mode": mode,
        })  # fmt: skip
        assert first.status_code == 200, first.text
        result = first.json()
        assert result["llm_calls"] == 0
        assert not provider.calls
        assert (
            result["comparison"]["summary"]
            == "No evidence-backed retest scenarios at this chart cutoff."
        )
        assert result["comparison"]["notes"]
        assert result["comparison"]["scenarios"] == []
        assert result["comparison"]["visible_through_ms"] == ts[64]
        assert result["analysis"] is None
        assert result["actions"] == []
        provider.respond(200, json=text_response(turn("The range had few levels.")))
        second = client.post(route, headers=auth, json={
            "view": view, "question": "Explain the evidence", "result_id": result["result_id"],
        })  # fmt: skip
        assert second.status_code == 200, second.text
        payload = json.loads(provider.calls.last.request.content)
        assert "original_citation" in json.dumps(payload)
        assert "setup_comparison" in json.dumps(payload)


@pytest.mark.parametrize(("tf", "step"), [("1D", DAY), ("4h", 4 * HOUR)])
def test_analyze_chart_finds_a_retest_from_confirmed_history_outside_the_view(
    client, ctx, auth, tf, step
):
    import math

    import pyarrow as pa
    import respx

    from quantora_engine.data.bars import merge_bars
    from tests.assistant.test_assistant import hybrid
    from tests.llm.fakes import URL, text_response

    iid = add_instrument(ctx, "BTCUSDT", "crypto")
    ts = seed_bars(ctx, iid, tf, "binance", 140, step=step, session="na")
    close = [100 + 0.25 * i + 8 * math.sin(i * math.pi / 10) for i in range(len(ts))]
    merge_bars(
        ctx.market_db,
        iid,
        tf,
        "binance",
        pa.table({
            "ts": pa.array(ts, pa.timestamp("ms", tz="UTC")),
            "open": close,
            "high": [price + 1 for price in close],
            "low": [price - 1 for price in close],
            "close": close,
            "volume": [1000.0] * len(ts),
            "session": ["na"] * len(ts),
        }),
    )  # fmt: skip
    hybrid(ctx)
    view = {
        "instrument_id": iid, "tf": tf, "source": "binance", "sessions": "all",
        "visible_from_ms": ts[115], "visible_to_ms": ts[119],
    }  # fmt: skip
    session = client.post("/assistant/sessions", headers=auth, json={"view": view})
    route = f"/assistant/sessions/{session.json()['session_id']}/chat"
    with respx.mock as mock:
        mock.post(URL).respond(200, json=text_response(_analysis_response("rsi")))
        response = client.post(route, headers=auth, json={
            "view": view, "question": "Analyze chart", "analyze": True,
        })  # fmt: skip

    assert response.status_code == 200, response.text
    snapshot = response.json()["analysis"]["snapshot"]
    assert snapshot["bias"] == "upward"
    assert snapshot["no_setup_reason"] is None
    setup = snapshot["setup"]
    assert setup["invalidation"] < setup["entry"] <= close[119] < setup["take_profit"]
    evidence = next(item for item in snapshot["evidence"] if item["id"] in setup["evidence_ids"])
    assert evidence["tool"] == "confirmed_swings"
    assert evidence["summary"]["range_through_ms"] == ts[119]
    assert {item["price"] for item in evidence["summary"]["levels"]} == {
        setup["entry"],
        setup["take_profit"],
        setup["invalidation"],
    }

    with respx.mock as mock:
        provider = mock.post(URL).respond(500)
        compared = client.post(route, headers=auth, json={
            "view": view, "question": "Compare hypothetical setups on this chart",
        })  # fmt: skip
        assert not provider.calls
    assert compared.status_code == 200, compared.text
    result = compared.json()
    assert result["llm_calls"] == 0
    assert result["actions"] == []
    comparison = result["comparison"]
    assert {scenario["direction"] for scenario in comparison["scenarios"]} == {
        "upward",
        "downward",
    }
    evidence = next(item for item in comparison["evidence"] if item["tool"] == "confirmed_swings")
    assert evidence["summary"]["range_through_ms"] == ts[119]
    assert all(evidence["id"] in scenario["evidence_ids"] for scenario in comparison["scenarios"])


@pytest.mark.parametrize(
    "bias,close,prices,expected",
    [
        ("upward", 100, [95, 95, 90, 103, 110], (95, 103, 90)),
        ("downward", 100, [105, 110, 97, 90], (105, 97, 110)),
        ("upward", 100, [95, 90], None),
        ("downward", 100, [105, 90], None),
    ],
)
def test_retest_uses_nearest_ordered_confirmed_levels(bias, close, prices, expected):
    from quantora_engine.assistant.chart_analysis import _retest_levels

    setup = _retest_levels(bias, close, prices, "E3")
    if expected is None:
        assert setup is None
    else:
        assert setup is not None
        assert (setup.entry, setup.take_profit, setup.invalidation) == expected


async def test_setup_comparison_accepts_model_routed_requests(ctx: EngineContext) -> None:
    import respx

    from quantora_engine.assistant.task import chat_turn
    from tests.assistant.test_assistant import hybrid, turn
    from tests.llm.fakes import URL, text_response

    iid = add_instrument(ctx, "BTCUSDT", "crypto")
    ts = seed_bars(ctx, iid, "1D", "binance", 100, step=DAY, session="na")
    hybrid(ctx)
    session = ctx.assistant.create_session("Chart chat", confirmed=True)
    view = ViewState(
        instrument_id=iid, tf="1D", source="binance", sessions="all",
        visible_from_ms=ts[60], visible_to_ms=ts[64],
    )  # fmt: skip
    with respx.mock as mock:
        reply = turn(fetch=[{
            "tool": "setup_comparison", "indicator_ids": None, "k": None, "n": None,
        }])  # fmt: skip
        provider = mock.post(URL).respond(200, json=text_response(reply))
        result = await chat_turn(
            ctx, session, "Where could a retest form in either direction?", view
        )

    assert provider.call_count == result["llm_calls"] == 1
    assert result["comparison"].mode == "setup_comparison"
    assert result["comparison"].scenarios == []
    assert result["actions"] == []
