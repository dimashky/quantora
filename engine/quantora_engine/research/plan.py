"""From a question to a plan: what to look at, which tools to run, which forecasts fit in memory.

Intent can come from a light model call or from a deterministic keyword parser. Either way the
result is checked against the local library: an unknown symbol is reported as missing, never
fetched, and only registered tools can appear.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from quantora_engine.data.providers.base import TF_MS
from quantora_engine.models.baselines import is_baseline
from quantora_engine.models.catalog import CATALOG
from quantora_engine.research.tools import TOOLS

if TYPE_CHECKING:
    from quantora_engine.context import EngineContext

QuestionType = Literal["overview", "trend", "volume", "forecast", "compare_models", "data_quality"]
QUESTION_TYPES: tuple[str, ...] = (
    "overview", "trend", "volume", "forecast", "compare_models", "data_quality",
)  # fmt: skip
DEFAULT_HORIZON = 12
INTENT_VERSION = "1"


class LlmIntent(BaseModel):
    """What the light model returns. Every field is required (strict structured output)."""

    model_config = ConfigDict(extra="forbid")

    question_type: QuestionType
    symbol: str  # as written in the question; "" when none
    timeframes: list[str]  # at most 3; empty when none were asked for
    horizon: int  # steps ahead; 0 when none were asked for
    needs_reasoning: bool


class ResearchPlan(BaseModel):
    model_config = ConfigDict(extra="forbid")

    question_type: QuestionType
    instrument_id: int | None
    symbol: str | None
    timeframes: list[str] = Field(max_length=3)
    horizon: int = Field(ge=1, le=120)
    tools: list[str]
    needs_reasoning: bool
    missing: list[str] = Field(default_factory=list)
    intent_source: Literal["model", "local"] = "local"


INTENT_SYSTEM = (
    "You turn a market research question into a small plan. You do not answer it. "
    "Pick one question_type from: overview, trend, volume, forecast, compare_models, "
    "data_quality. Copy the symbol exactly as the user wrote it, or use an empty string. "
    "timeframes use these labels only: 1m 5m 15m 30m 1h 4h 1D 1W 1M. "
    "needs_reasoning is true when the question asks for interpretation or comparison, "
    "false when it only asks for numbers."
)

_KEYWORDS: list[tuple[QuestionType, tuple[str, ...]]] = [
    (
        "compare_models",
        ("compare model", "models agree", "disagree", "which model", "kronos", "chronos"),
    ),
    (
        "forecast",
        ("forecast", "predict", "outlook", "next week", "next day", "ahead", "where will"),
    ),
    (
        "data_quality",
        ("data quality", "gaps", "missing data", "coverage", "how much data", "stale"),
    ),
    ("volume", ("volume", "breakout", "participation", "money flow", "accumulation")),
    ("trend", ("trend", "momentum", "rsi", "macd", "moving average", "overbought", "oversold")),
]
_TF_WORDS = {
    "daily": "1D", "weekly": "1W", "monthly": "1M", "hourly": "1h", "4-hour": "4h", "4 hour": "4h",
}  # fmt: skip
_TF_RE = re.compile(r"\b(1m|5m|15m|30m|1h|4h|1d|1w|1mo)\b", re.I)
_REASONING_WORDS = ("why", "explain", "compare", "agree", "disagree", "conflict", "should", "risk")


def local_intent(question: str) -> LlmIntent:
    """Keywords only. It names no company, so the symbol is whatever matches the library."""
    q = question.lower()
    qtype: QuestionType = "overview"
    for name, words in _KEYWORDS:
        if any(w in q for w in words):
            qtype = name
            break
    tfs: list[str] = []
    for m in _TF_RE.findall(question):
        label = {"1d": "1D", "1w": "1W", "1mo": "1M"}.get(m.lower(), m.lower())
        if label not in tfs:
            tfs.append(label)
    for word, label in _TF_WORDS.items():
        if word in q and label not in tfs:
            tfs.append(label)
    horizon = 0
    m = re.search(r"(\d{1,3})\s*(?:bars?|steps?|days?|periods?)", q)
    if m:
        horizon = int(m.group(1))
    return LlmIntent(
        question_type=qtype,
        symbol="",
        timeframes=tfs[:3],
        horizon=horizon,
        needs_reasoning=any(w in q for w in _REASONING_WORDS) or qtype == "compare_models",
    )


def find_instrument(ctx: EngineContext, question: str, symbol: str) -> tuple[int, str] | None:
    """The library instrument a question is about. A symbol the model copied wins; otherwise a
    whole-word symbol in the question. Never a fuzzy guess."""
    items = ctx.instruments.list()
    wanted = symbol.strip().upper()
    if wanted:
        for i in items:
            if wanted in {i.symbol.upper(), i.provider_symbol.upper()}:
                return i.id, i.symbol
    words = {w.upper() for w in re.findall(r"[A-Za-z0-9.\-/]{1,20}", question)}
    hits = [i for i in items if i.symbol.upper() in words or i.provider_symbol.upper() in words]
    return (hits[0].id, hits[0].symbol) if len(hits) == 1 else None


def build_plan(
    ctx: EngineContext, question: str, intent: LlmIntent, source: Literal["model", "local"]
) -> ResearchPlan:
    missing: list[str] = []
    found = find_instrument(ctx, question, intent.symbol)
    if found is None:
        missing.append(
            f"The instrument {intent.symbol!r} is not in your library."
            if intent.symbol.strip()
            else "No instrument in your library was named in the question."
        )
    datasets = ctx.analysis.datasets(found[0], None) if found else {}
    tfs = [t for t in intent.timeframes if t in TF_MS]
    for t in list(tfs):
        if found and t not in datasets:
            missing.append(f"There are no {t} bars stored for {found[1]}.")
            tfs.remove(t)
    if found and not tfs:
        default = ctx.settings_cache.default_tf
        tfs = [default] if default in datasets else list(datasets)[:1]
        if not tfs:
            missing.append(f"No bars are stored for {found[1]}.")
    tools = _tools_for(intent.question_type) if found and tfs else []
    return ResearchPlan(
        question_type=intent.question_type,
        instrument_id=found[0] if found else None,
        symbol=found[1] if found else None,
        timeframes=tfs[:3],
        horizon=max(1, min(120, intent.horizon or DEFAULT_HORIZON)),
        tools=tools,
        needs_reasoning=intent.needs_reasoning,
        missing=missing,
        intent_source=source,
    )


def _tools_for(qtype: str) -> list[str]:
    base = ["data_coverage", "price_summary"]
    extra = {
        "overview": ["indicators", "volume_stats", "levels", "regimes"],
        "trend": ["indicators", "regimes", "levels", "mtf"],
        "volume": ["volume_stats", "indicators", "patterns"],
        "forecast": ["regimes", "forecast", "forecast_track_record"],
        "compare_models": ["forecast", "forecast_track_record"],
        "data_quality": [],
    }[qtype]
    tools = base + extra
    assert all(t in TOOLS for t in tools)
    return tools


DEFAULT_INDICATORS: dict[str, list[dict[str, Any]]] = {
    "overview": [
        {"id": "sma", "params": {"n": 20}},
        {"id": "rsi", "params": {"n": 14}},
        {"id": "atr", "params": {"n": 14}},
    ],
    "trend": [
        {"id": "sma", "params": {"n": 20}},
        {"id": "sma", "params": {"n": 50}},
        {"id": "rsi", "params": {"n": 14}},
        {"id": "macd", "params": {}},
        {"id": "adx", "params": {"n": 14}},
    ],
    "volume": [
        {"id": "relvol", "params": {"n": 20}},
        {"id": "obv", "params": {}},
        {"id": "cmf", "params": {"n": 20}},
    ],
    "forecast": [],
    "compare_models": [],
    "data_quality": [],
}


@dataclass(frozen=True)
class Step:
    tool: str
    params: dict[str, Any]
    group: Literal["analysis", "forecast"] = "analysis"


@dataclass
class ExecutionPlan:
    steps: list[Step] = field(default_factory=list)
    concurrency: int = 1
    est_peak_mb: int = 0
    est_llm_calls: int = 0
    skipped: list[str] = field(default_factory=list)


def estimate_plan(ctx: EngineContext, plan: ResearchPlan, *, llm_available: bool) -> ExecutionPlan:
    """Steps, how many may run at once, and what is skipped because it will not fit.
    Pure with respect to the library; reads the profile, pressure and installed models."""
    profile = ctx.effective_profile()
    out = ExecutionPlan()
    elevated = ctx.pressure.state.value != "normal"
    out.concurrency = 1 if elevated else max(1, profile.bg_concurrency)
    if plan.instrument_id is None or not plan.tools:
        return out
    iid, tfs = plan.instrument_id, plan.timeframes
    primary = tfs[0]
    for tool in plan.tools:
        if tool == "data_coverage":
            out.steps.append(Step(tool, {"instrument_id": iid}))
        elif tool == "mtf":
            out.steps.append(Step(tool, {"instrument_id": iid}))
        elif tool == "forecast_track_record":
            out.steps.append(Step(tool, {}))
        elif tool == "indicators":
            specs = DEFAULT_INDICATORS[plan.question_type]
            if specs:
                out.steps.append(
                    Step(tool, {"instrument_id": iid, "tf": primary, "indicators": specs})
                )
        elif tool == "forecast":
            _forecast_steps(ctx, plan, primary, profile.model_budget_mb, out)
        else:
            for tf in tfs if tool in {"price_summary"} else [primary]:
                out.steps.append(Step(tool, {"instrument_id": iid, "tf": tf}))
    out.est_llm_calls = (1 if llm_available else 0) + (1 if llm_available else 0)
    return out


def _forecast_steps(
    ctx: EngineContext, plan: ResearchPlan, tf: str, budget_mb: int, out: ExecutionPlan
) -> None:
    assert plan.instrument_id is not None
    ids = (
        ["baseline:drift", "baseline:last"]
        if plan.question_type == "compare_models"
        else ["baseline:drift"]
    )
    real: list[str] = []
    for mid, spec in CATALOG.items():
        state = str(ctx.models.status(mid).get("state", "not_installed"))
        if state == "not_installed":
            if plan.question_type in {"forecast", "compare_models"}:
                out.skipped.append(f"{spec.name} was not run: it is not installed.")
            continue
        if spec.peak_mb > budget_mb:
            out.skipped.append(
                f"{spec.name} was not run: it needs about {spec.peak_mb} MB and this profile "
                f"allows {budget_mb} MB."
            )
            continue
        real.append(mid)
    chosen = real if plan.question_type == "compare_models" else real[:1]
    for mid in real[len(chosen) :]:
        out.skipped.append(
            f"{CATALOG[mid].name} was not run: one model is enough for this question."
        )
    for mid in [*chosen, *ids]:
        out.steps.append(
            Step(
                "forecast",
                {
                    "instrument_id": plan.instrument_id,
                    "tf": tf,
                    "model_id": mid,
                    "horizon": plan.horizon,
                    "context_bars": 256,
                },
                "forecast",
            )
        )
        if not is_baseline(mid):
            out.est_peak_mb = max(out.est_peak_mb, CATALOG[mid].peak_mb)  # one at a time
