"""One chat turn: build the chart context, ask the model (at most twice), check what it
proposes, store the exchange. The model never runs code; it answers with a strict schema."""

import json
import re
import time
from typing import Any

from quantora_engine.analysis.registry import REGISTRY
from quantora_engine.assistant import actions as act
from quantora_engine.assistant.chart_analysis import run_chart_analysis
from quantora_engine.assistant.schemas import (
    MAX_ACTIONS,
    MAX_FETCH,
    AssistantTurn,
    FetchRequest,
    ViewState,
)
from quantora_engine.context import EngineContext
from quantora_engine.core.errors import EngineError, NotFound
from quantora_engine.research import summaries as sm
from quantora_engine.research import tools as rt

MAX_OUT = 700
HISTORY_TURNS = 6
FETCH_TOOLS = frozenset(
    {
        "price_summary",
        "indicators",
        "volume_stats",
        "levels",
        "patterns",
        "regimes",
        "forecast_track_record",
        "data_coverage",
    }
)

# Advice, certainty or a promise about the future. Unlike reports, plain "will" is allowed
# ("the line will be drawn"), but not when it says what price will do.
CHAT_BANNED = re.compile(
    r"\b(buy|sell|target|signal|recommend\w*|guarantee\w*|going to"
    r"|will\s+(?:rise|fall|go|reach|hit|break|drop|increase|decrease|continue|rally|crash|"
    r"bounce|reverse|climb|decline))\b",
    re.IGNORECASE,
)
SAFE_REPLY = "I can describe what the stored data shows, but not what price will do."


class NeedsConfirmation(EngineError):
    status = 409

    def __init__(self) -> None:
        super().__init__(
            "assistant.needs_confirmation",
            "Review what will be sent before the assistant is used.",
            "Confirm this chat session first.",
        )


def _catalogue() -> str:
    parts = []
    for d in REGISTRY.values():
        ps = ", ".join(f"{p.name}={p.default}" for p in d.params)
        parts.append(f"{d.id}({ps})" if ps else d.id)
    return "; ".join(parts)


def system_prompt() -> str:
    return (
        "You are the assistant inside Quantora's chart. You help the owner read the chart they "
        "have open and change it. You answer with the required JSON only.\n"
        "RULES\n"
        "- Describe stored data and calculations. Never say what price will do, never give "
        "advice, never use the words buy, sell, target, signal or recommend. Say plainly when "
        "evidence is missing or conflicts.\n"
        "- Cite evidence ids (E1, E2, ...) only from the evidence given below. Never invent one.\n"
        "- Keep the reply short: at most 4 sentences.\n"
        '- Never promise to do something later (no "I will check"). Either do it now in this '
        "answer (actions), ask for the data in `fetch` and leave the reply empty of promises, or "
        "say plainly what is missing. If only one kind of level is in the evidence, draw those "
        "and say the other kind was not found.\n"
        f"- At most {MAX_ACTIONS} actions. Use an action only when the owner asked for a chart "
        "change, or it directly answers the question. Every action field you do not use is null.\n"
        "ACTIONS: indicator_add (id, params), indicator_remove (id), layer_set (layer: "
        "structure|patterns|forecast, on), panel_show (panel: evidence|statistics|structure|"
        "timeframes|relationships|regimes), timeframe_set (tf), focus_time (ts), draw (shape: "
        "hline|trend|zone|marker, points of {ts in UTC ms, price}, label of at most 60 chars), "
        "drawings_clear (drawing_ids or null for all), request_forecast (model_id, tf, horizon: "
        "the owner confirms before it runs).\n"
        "- hline needs 1 point (only its price matters), marker 1, trend 2, zone 2 (corners).\n"
        "- draw takes a color: amber (default), green, red, blue, cyan, purple, pink or gray. "
        "Use colors to tell kinds of marks apart (for example green for support levels, red "
        "for resistance, blue for trends, purple for zones); never to suggest a direction of "
        "price. Say what each color means in the reply when you use more than one.\n"
        "- Draw only prices and times that come from the evidence or the owner's pin.\n"
        f"FETCH: if you need data you were not given, list up to {MAX_FETCH} fetch requests "
        "(tool: price_summary|indicators|volume_stats|levels|patterns|regimes|"
        "forecast_track_record|data_coverage; indicator_ids, k, n or null) and leave actions "
        "empty; you will be asked again with the results.\n"
        "- If the owner requests a broad analysis of the chart, for example 'Analyze this "
        "chart' or 'What is your overall read?', return chart_analysis as the sole fetch "
        "tool with unused fields null, and no actions. Use this only for a broad analysis, "
        "not for a narrow question or an explicit chart edit.\n"
        f"INDICATORS: {_catalogue()}"
    )


def _fetch_params(view: ViewState, f: FetchRequest) -> dict[str, Any]:
    base: dict[str, Any] = {"instrument_id": view.instrument_id}
    ds: dict[str, Any] = {**base, "tf": view.tf, "source": view.source, "bars": 300}
    if f.tool == "data_coverage":
        return base
    if f.tool == "forecast_track_record":
        return {}
    if f.tool == "indicators":
        ids = [i for i in (f.indicator_ids or []) if i in REGISTRY][:8]
        if not ids:
            raise act.Rejected("Name at least one indicator to fetch.")
        return {**ds, "indicators": [{"id": i} for i in ids]}
    if f.tool == "volume_stats":
        return {**ds, "n": f.n or 20}
    if f.tool in {"levels", "patterns"}:
        return {**ds, "k": f.k or 5}
    return ds


async def _run_fetches(
    ctx: EngineContext, view: ViewState, fetches: list[FetchRequest], evidence: dict[str, Any]
) -> list[str]:
    notes: list[str] = []
    for f in fetches[:MAX_FETCH]:
        if f.tool not in FETCH_TOOLS:
            continue
        try:
            for ev in await rt.run_tool(ctx, f.tool, _fetch_params(view, f)):
                evidence[f"E{len(evidence) + 1}"] = ev
        except (act.Rejected, EngineError) as exc:
            notes.append(f"{f.tool}: {getattr(exc, 'message', None) or exc}")
    return notes


def _evidence_json(evidence: dict[str, Any]) -> list[dict[str, Any]]:
    return [
        {"id": k, "kind": v.kind, "tool": v.tool, "dataset": v.dataset, "summary": v.summary}
        for k, v in evidence.items()
    ]


async def _base_context(
    ctx: EngineContext, view: ViewState, evidence: dict[str, Any]
) -> dict[str, Any]:
    inst = ctx.instruments.get(view.instrument_id)
    drawings = [
        {"id": d["id"], "shape": d["shape"], "label": d["label"]}
        for d in ctx.assistant.drawings(view.instrument_id, view.tf)
    ]
    note = None
    try:
        ds = {"instrument_id": view.instrument_id, "tf": view.tf, "source": view.source}
        # Price and the key levels come with every turn, so "mark the key levels" needs no
        # second round. Anything else the model asks for with `fetch`.
        for tool, extra in (("price_summary", {}), ("levels", {"bars": 300, "k": 5})):
            try:
                for ev in await rt.run_tool(ctx, tool, {**ds, **extra}):
                    evidence[f"E{len(evidence) + 1}"] = ev
            except EngineError as exc:
                if tool == "price_summary":
                    raise
                note = note or exc.message
    except EngineError as exc:
        note = exc.message
    return {
        "asset": inst.symbol,
        "asset_class": inst.asset_class,
        "tf": view.tf,
        "visible_from_ms": view.visible_from_ms,
        "visible_to_ms": view.visible_to_ms,
        "on_chart": {
            "indicators": [{"id": i.id, "params": i.params} for i in view.indicators],
            "structure": view.structure,
            "patterns": view.patterns,
            "forecast": view.forecast,
            "panel": view.panel,
        },
        "ai_drawings": drawings,
        "data_note": note,
    }


def payload_preview(base: dict[str, Any], question: str) -> list[dict[str, str]]:
    """What a turn sends, for the confirmation card (the evidence summaries come on top)."""
    return [
        {"role": "system", "content": system_prompt()},
        {"role": "user", "content": json.dumps({"chart": base, "question": question})},
    ]


def _clean_reply(text: str) -> str:
    parts = re.split(r"(?<=[.!?])\s+", text.strip())
    kept = [p for p in parts if p and not CHAT_BANNED.search(p)]
    return " ".join(kept) if kept else SAFE_REPLY


async def chat_turn(
    ctx: EngineContext, session_id: str, question: str, view: ViewState, *, analyze: bool = False
) -> dict[str, Any]:
    session = ctx.assistant.session(session_id)
    if session is None:
        raise NotFound("That assistant session doesn't exist.", code="assistant.not_found")
    if not session["confirmed"]:
        raise NeedsConfirmation()

    async def analysis_result(
        *, prior_calls: int = 0, prior_micros: int = 0, prior_fallback: str | None = None
    ) -> dict[str, Any]:
        draft, calls, micros, fallback = await run_chart_analysis(
            ctx,
            session_id,
            question,
            view,
            prior_calls=prior_calls,
            prior_micros=prior_micros,
            prior_fallback=prior_fallback,
        )
        snapshot = draft.snapshot
        ctx.assistant.add_message(session_id, "user", question)
        ctx.assistant.add_message(session_id, "assistant", snapshot.summary)
        return {
            "reply": snapshot.summary,
            "evidence_ids": [item.id for item in snapshot.evidence],
            "evidence": [],
            "actions": [],
            "rejected": [],
            "analysis": draft,
            "llm_calls": calls,
            "cost_usd_micros": micros,
            "fell_back_from": fallback,
        }

    if analyze:
        return await analysis_result()

    evidence: dict[str, Any] = {}
    base = await _base_context(ctx, view, evidence)
    history = [
        f"{m['role']}: {m['content'][:300]}"
        for m in ctx.assistant.messages(session_id)[-HISTORY_TURNS:]
    ]
    pin = view.pin.model_dump() if view.pin else None

    def user_message(extra: str | None = None) -> str:
        body: dict[str, Any] = {
            "chart": base,
            "pin": pin,
            "evidence": _evidence_json(evidence),
            "earlier": history,
            "question": question,
        }
        if extra:
            body["fetch_notes"] = extra
        return json.dumps(body)

    async def ask(extra: str | None = None) -> Any:
        return await ctx.llm.call(
            "assistant",
            [("system", system_prompt()), ("user", user_message(extra))],
            schema=AssistantTurn,
            research_id=f"assistant:{session_id}",
            max_output_tokens=MAX_OUT,
            schema_version=f"assistant-1-{time.time_ns()}",
        )

    res = await ask()
    turn = res.structured
    assert isinstance(turn, AssistantTurn)
    calls = 1
    fell = res.fell_back_from
    if len(turn.fetch) == 1 and turn.fetch[0].tool == "chart_analysis" and not turn.actions:
        return await analysis_result(
            prior_calls=1, prior_micros=res.cost_micros, prior_fallback=fell
        )
    if turn.fetch:
        notes = await _run_fetches(ctx, view, turn.fetch, evidence)
        res = await ask("; ".join(notes) or None)
        turn = res.structured
        assert isinstance(turn, AssistantTurn)
        calls += 1
        fell = fell or res.fell_back_from

    known = set(evidence)
    applied, rejected = await act.validate_actions(
        ctx, view, turn.actions[:MAX_ACTIONS], session_id, known
    )
    reply = _clean_reply(turn.reply)
    cited = [e for e in turn.evidence_ids if e in known]
    ctx.assistant.add_message(session_id, "user", question)
    ctx.assistant.add_message(session_id, "assistant", reply, applied)
    return {
        "reply": reply,
        "evidence_ids": cited,
        "evidence": [
            {"id": k, "tool": v.tool, "kind": v.kind, "as_of_ms": v.as_of_ms, "summary": v.summary}
            for k, v in evidence.items()
            if k in cited
        ],
        "actions": applied,
        "rejected": rejected,
        "llm_calls": calls,
        "cost_usd_micros": res.cost_micros,
        "fell_back_from": fell,
    }


__all__ = ["chat_turn", "payload_preview", "sm"]
