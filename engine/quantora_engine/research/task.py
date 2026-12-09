"""The research run: a fixed pipeline that turns a question into a stored, checked report.

Steps, in order: plan, resource plan, data and analysis, forecasts (one model at a time),
analysts, validator, report, store. Each step ends in a checkpoint, so a resumed run skips
finished work (evidence is already stored, and model calls hit the cache and cost nothing).
At most `MAX_LLM_CALLS` model calls are made. Any model failure, refusal or spent budget falls
back to the local report and says so.
"""

from __future__ import annotations

import asyncio
import json
import time
from collections.abc import Awaitable, Callable
from typing import TYPE_CHECKING, Any, Literal

from pydantic import ValidationError

from quantora_engine.analysis.fingerprint import ENGINE_VERSION
from quantora_engine.core.errors import EngineError
from quantora_engine.cost.manager import Estimate
from quantora_engine.llm.errors import LlmRefusedSchema
from quantora_engine.llm.routing import cost_backend
from quantora_engine.research import report as rp
from quantora_engine.research.analysts import analyse
from quantora_engine.research.plan import (
    INTENT_SYSTEM,
    ExecutionPlan,
    LlmIntent,
    ResearchPlan,
    build_plan,
    estimate_plan,
    local_intent,
)
from quantora_engine.research.tools import TOOLS, run_tool
from quantora_engine.research.validator import check_claims, check_evidence, to_dicts
from quantora_engine.resources.manager import ResourceEstimate
from quantora_engine.tasks.queue import CHECKPOINT_PARAM, TaskContext

if TYPE_CHECKING:
    from quantora_engine.context import EngineContext

RESEARCH_TASK = "research_run"
ESTIMATE = ResourceEstimate(64, "io", "interactive")
MAX_LLM_CALLS = 6
MAX_ROUNDS = 2
INTENT_MAX_OUT = 300
REPORT_MAX_OUT = 2500


def live_runs(ectx: EngineContext) -> dict[str, str]:
    """run_id -> task_id for research tasks that are unfinished, a confirmation wait included."""
    rows = ectx.app_db.execute(
        "SELECT id, params FROM tasks WHERE type = ? AND state IN "
        "('queued', 'waiting_resources', 'running', 'paused', 'awaiting_confirmation')",
        (RESEARCH_TASK,),
    )
    return {str(json.loads(r["params"])["run_id"]): str(r["id"]) for r in rows}


class ResearchBusy(EngineError):
    status = 409

    def __init__(self) -> None:
        super().__init__(
            "research.busy",
            "A research run is already in progress.",
            "Wait for it to finish, or cancel it.",
        )


def submit_research(ectx: EngineContext, question: str, session_id: str | None) -> dict[str, str]:
    question = question.strip()
    if not question:
        raise EngineError("research.empty", "Type a question first.")
    if live_runs(ectx):
        raise ResearchBusy()
    store = ectx.research
    sid = session_id or store.create_session(question[:60])
    s = ectx.settings_cache
    models = s.llm_models.api_key if cost_backend(s) == "api_key" else s.llm_models.chatgpt
    run_id = store.create_run(
        sid,
        question,
        backend=s.llm_backend,
        models={"light": models.light, "reasoning": models.reasoning},
        settings={"network_mode": s.network_mode, "price_as_of": s.llm_prices.as_of},
    )
    store.add_message(sid, "user", question, run_id)
    task_id = ectx.queue.submit(
        RESEARCH_TASK,
        {"run_id": run_id, "session_id": sid, "question": question},
        "interactive",
        ESTIMATE,
    )
    return {"task_id": task_id, "run_id": run_id, "session_id": sid}


def _note_fallback(notes: list[str], reason: str | None) -> None:
    text = f"ChatGPT was not used ({reason}) so the API key was used."
    if reason and text not in notes:
        notes.append(text)


def _step(ectx: EngineContext, run_id: str, step: str, state: str) -> None:
    ectx.bus.publish("research.step", {"run_id": run_id, "step": step, "state": state})


def _json(obj: Any) -> str:
    return json.dumps(obj, separators=(",", ":"), sort_keys=True, allow_nan=False, default=str)


def research_handler(
    ectx: EngineContext,
) -> Callable[[TaskContext, dict[str, Any]], Awaitable[None]]:
    async def handler(tc: TaskContext, params: dict[str, Any]) -> None:
        run_id, sid, question = (
            str(params["run_id"]),
            str(params["session_id"]),
            str(params["question"]),
        )
        try:
            await _run(ectx, tc, params, run_id, sid, question)
        except asyncio.CancelledError:
            ectx.research.update_run(run_id, status="cancelled", finished=int(time.time() * 1000))
            raise
        except BaseException as exc:
            status = "interrupted" if type(exc).__name__ == "TaskInterrupted" else "failed"
            ectx.research.update_run(run_id, status=status, finished=int(time.time() * 1000))
            raise

    return handler


async def _run(
    ectx: EngineContext,
    tc: TaskContext,
    params: dict[str, Any],
    run_id: str,
    sid: str,
    question: str,
) -> None:
    store = ectx.research
    notes: list[str] = []
    cp: dict[str, Any] = dict(params.get(CHECKPOINT_PARAM) or {})
    calls = 0

    # -- can a model be used at all? ----------------------------------------------------
    ai_note = ""
    llm_ok, why = ectx.llm.available()
    if llm_ok:
        try:
            _estimates(ectx, question)
        except EngineError as exc:
            llm_ok, ai_note = False, exc.message
    elif why:
        ai_note = {
            "llm.offline": "AI was not used: Quantora is offline.",
            "llm.needs_hybrid": "AI was not used: the network mode is not Hybrid.",
            "llm.no_credentials": "AI was not used: no OpenAI key is stored.",
        }.get(why, "AI was not used.")

    # -- 1. plan (a confirmation comes first when a model may be called) ------------------
    _step(ectx, run_id, "plan", "running")
    tc.progress(0.05, "Planning.")
    local = local_intent(question)
    if llm_ok and ectx.settings_cache.llm_confirm_each_run and not cp.get("confirmed"):
        preview = build_plan(ectx, question, local, "local")
        exec_preview = estimate_plan(ectx, preview, llm_available=True)
        est_cost, est_calls = _estimates(ectx, question)
        await tc.wait_for_confirmation(
            {
                "kind": "research_confirm",
                "payload_preview": [
                    {"role": "system", "content": INTENT_SYSTEM},
                    {"role": "user", "content": question},
                ],
                "note": "Later, compact evidence summaries (no raw bars) may be sent to "
                "write the report.",
                "est_cost_usd_micros": est_cost,
                "est_llm_calls": est_calls,
                "est_peak_mb": exec_preview.est_peak_mb,
                "steps": [s.tool for s in exec_preview.steps],
                "skipped": exec_preview.skipped,
            }
        )
        cp["confirmed"] = True
    plan_data = cp.get("plan")
    source: Literal["model", "local"]
    if plan_data is None:
        intent, source = local, "local"  # source: Literal["model", "local"]
        if llm_ok:
            try:
                res = await ectx.llm.call(
                    "intent",
                    [("system", INTENT_SYSTEM), ("user", question)],
                    schema=LlmIntent,
                    research_id=run_id,
                    max_output_tokens=INTENT_MAX_OUT,
                    schema_version="intent-" + "1",
                )
                calls += 1
                _note_fallback(notes, res.fell_back_from)
                if isinstance(res.structured, LlmIntent):
                    intent, source = res.structured, "model"
            except EngineError as exc:
                notes.append(f"The AI plan was not used ({exc.message}); a local plan was used.")
                llm_ok = llm_ok and exc.code not in {
                    "cost.budget_exceeded",
                    "llm.offline",
                    "llm.needs_hybrid",
                }
        plan = build_plan(ectx, question, intent, source)
        plan_data = plan.model_dump()
    plan = ResearchPlan.model_validate(plan_data)
    store.update_run(run_id, plan_json=_json(plan_data))
    cp["plan"] = plan_data
    await tc.checkpoint(cp)
    _step(ectx, run_id, "plan", "done")

    # -- 2/3/4. resource plan, data, analysis, forecasts ---------------------------------
    execp = estimate_plan(ectx, plan, llm_available=llm_ok)
    as_of = int(cp.get("as_of_ms") or _as_of(ectx, plan))
    cp["as_of_ms"] = as_of
    done: set[int] = set(cp.get("done", []))
    failed: dict[str, str] = dict(cp.get("failed", {}))
    total = max(1, len(execp.steps))
    sem = asyncio.Semaphore(execp.concurrency)

    async def run_step(i: int) -> None:
        step = execp.steps[i]
        async with sem:
            try:
                evs = await run_tool(ectx, step.tool, step.params)
            except (EngineError, ValidationError) as exc:
                failed[step.tool] = getattr(exc, "message", None) or "invalid arguments"
                return
        for ev in evs:
            store.add_evidence(run_id, ev)
        done.add(i)

    for group in ("analysis", "forecast"):
        idx = [i for i, s in enumerate(execp.steps) if s.group == group and i not in done]
        _step(ectx, run_id, group, "running")
        if group == "analysis":
            for chunk in range(0, len(idx), execp.concurrency):
                await tc.checkpoint({**cp, "done": sorted(done), "failed": failed})
                await asyncio.gather(*(run_step(i) for i in idx[chunk : chunk + execp.concurrency]))
                tc.progress(0.1 + 0.5 * len(done) / total, "Collecting evidence.")
        else:
            for i in idx:  # one model at a time, always
                await tc.checkpoint({**cp, "done": sorted(done), "failed": failed})
                await run_step(i)
                tc.progress(0.1 + 0.5 * len(done) / total, "Running a forecast.")
        _step(ectx, run_id, group, "done")
    cp.update(done=sorted(done), failed=failed)
    await tc.checkpoint(cp)

    # -- 5/6. analysts and validator ---------------------------------------------------
    _step(ectx, run_id, "validate", "running")
    rows = store.evidence(run_id)
    findings, info = analyse(rows)
    asset = ectx.instruments.get(plan.instrument_id).asset_class if plan.instrument_id else None
    concerns = check_evidence(
        rows,
        as_of_ms=as_of,
        now_ms=int(time.time() * 1000),
        asset_class=asset,
        planned_tools=plan.tools,
        failed_tools=failed,
        missing=plan.missing,
        disagreement=info,
    )
    _step(ectx, run_id, "validate", "done")

    # -- 7. report -----------------------------------------------------------------------
    _step(ectx, run_id, "report", "running")
    tc.progress(0.8, "Writing the report.")
    sections = rp.template_sections(findings, concerns)
    mode: Literal["ai", "local"] = "local"
    if ai_note:
        notes.append(ai_note)
    if llm_ok and plan.needs_reasoning and rows:
        payload = _report_payload(question, plan, findings, rows, concerns)
        for attempt in range(2):
            if calls >= MAX_LLM_CALLS:
                break
            try:
                res = await ectx.llm.call(
                    "synthesis",
                    [("system", rp.REPORT_SYSTEM), ("user", payload)],
                    schema=rp.LlmReport,
                    research_id=run_id,
                    max_output_tokens=REPORT_MAX_OUT,
                    schema_version=f"report-{rp.REPORT_VERSION}-{attempt}",
                )
                calls += 1
                _note_fallback(notes, res.fell_back_from)
                if isinstance(res.structured, rp.LlmReport):
                    sections, mode = rp.llm_sections(res.structured), "ai"
                break
            except LlmRefusedSchema:
                calls += 1
                continue  # one repair attempt, then the local report
            except EngineError as exc:
                notes.append(f"AI interpretation was not used: {exc.message}")
                break
        if mode == "local" and not ai_note and not any("AI interpretation" in n for n in notes):
            notes.append("AI interpretation was not used: the answer could not be used.")
    elif llm_ok and not plan.needs_reasoning:
        notes.append("This question only needed numbers, so no AI interpretation was requested.")
    if mode == "ai":
        sections["market_data"]["claims"] = [c for c in template_data(findings)]
    report = rp.finish(
        sections,
        mode=mode,
        plan=plan.model_dump(),
        rows=rows,
        concerns=concerns,
        skipped=execp.skipped,
        settings=_settings_record(ectx, run_id),
        as_of_ms=as_of,
        notes=notes,
    )
    report, claim_concerns = check_claims(report, rows)
    all_concerns = concerns + claim_concerns
    report["concerns"] = to_dicts(all_concerns)
    md = rp.render_markdown(report, question, rows)
    validator = {"concerns": to_dicts(all_concerns), "llm_calls": calls}
    store.save_report(run_id, report, md, validator)
    cost = ectx.cost.ledger.run_cost(run_id)
    store.update_run(
        run_id, status="completed", cost_usd_micros=cost, finished=int(time.time() * 1000)
    )
    headline = next(
        (
            c["text"]
            for s in report["sections"]
            for c in s["claims"]
            if s["key"] == "executive_summary"
        ),
        "The report is ready.",
    )
    store.add_message(sid, "assistant", headline, run_id)
    tc.set_result({"run_id": run_id, "session_id": sid})
    tc.progress(1.0, "Done.")
    _step(ectx, run_id, "report", "done")


def template_data(findings: list[Any]) -> list[dict[str, Any]]:
    """The data-timestamp claims the code writes itself, kept next to model-written sections."""
    return [rp._claim(f) for f in findings if f.topic == "data"]  # noqa: SLF001


def _as_of(ectx: EngineContext, plan: ResearchPlan) -> int:
    if plan.instrument_id is None:
        return 0
    ends = [
        c.end_ts or 0
        for c in ectx.coverage.get(plan.instrument_id)
        if c.timeframe in plan.timeframes
    ]
    return max(ends or [0])


def _estimates(ectx: EngineContext, question: str) -> tuple[int, int]:
    """(estimated micro-dollars, calls) for intent plus one report; raises if a model or price
    is missing, so the caller can fall back to the local path."""
    from quantora_engine.llm.routing import model_for

    s = ectx.settings_cache
    backend = cost_backend(s)
    light, big = model_for(s, backend, "light"), model_for(s, backend, "reasoning")
    a = ectx.cost.estimate(backend, light, len(INTENT_SYSTEM) + len(question), INTENT_MAX_OUT)
    b = ectx.cost.estimate(backend, big, min(s.llm_max_input_chars, 20_000), REPORT_MAX_OUT)
    return a.micros + b.micros, 2


def _report_payload(
    question: str,
    plan: ResearchPlan,
    findings: list[Any],
    rows: list[dict[str, Any]],
    concerns: list[Any],
) -> str:
    return _json(
        {
            "question": question,
            "plan": {
                "type": plan.question_type,
                "symbol": plan.symbol,
                "timeframes": plan.timeframes,
                "horizon": plan.horizon,
            },
            "findings": [{"text": f.text, "evidence_ids": f.evidence_ids} for f in findings],
            "evidence": [
                {
                    "id": r["id"],
                    "tool": r["tool"],
                    "kind": r["kind"],
                    "as_of_ms": r["as_of_ms"],
                    "dataset": r["dataset"],
                    "flags": r["quality_flags"],
                    "summary": r["summary"],
                }
                for r in rows
            ],
            "concerns": [
                {"code": c.code, "text": c.text, "evidence_ids": c.evidence_ids} for c in concerns
            ],
        }
    )


def _settings_record(ectx: EngineContext, run_id: str) -> dict[str, Any]:
    s = ectx.settings_cache
    models = s.llm_models.api_key if cost_backend(s) == "api_key" else s.llm_models.chatgpt
    return {
        "engine": ENGINE_VERSION,
        "profile": ectx.effective_profile().name,
        "network_mode": s.network_mode,
        "backend": s.llm_backend,
        "light_model": models.light or "none",
        "reasoning_model": models.reasoning or "none",
        "prices_as_of": s.llm_prices.as_of or "none",
        "tools": sorted(TOOLS),
    }


__all__ = ["RESEARCH_TASK", "research_handler", "submit_research", "ExecutionPlan", "Estimate"]
