"""AI status, spending and a connection test. Nothing here sends a prompt except the test."""

import time
from typing import Literal

from fastapi import APIRouter
from pydantic import BaseModel

from quantora_engine.api.deps import Ctx
from quantora_engine.llm.routing import Tier, model_for

router = APIRouter(tags=["llm"])


class TierStatus(BaseModel):
    tier: Literal["light", "reasoning"]
    model: str  # empty when none is chosen
    priced: bool


class LlmStatus(BaseModel):
    backend: Literal["api_key", "chatgpt"]
    credential_present: bool
    can_send: bool
    blocked_by: str | None  # an error code such as llm.needs_hybrid, when it cannot send
    tiers: list[TierStatus]
    prices_as_of: str


class Caps(BaseModel):
    month_usd: float
    day_usd: float
    run_usd: float
    call_usd: float
    chatgpt_day_requests: int
    chatgpt_day_tokens: int


class RefusalOut(BaseModel):
    at_ms: int
    model: str
    code: str | None


class LlmUsage(BaseModel):
    period: Literal["day", "month"]
    since_ms: int
    cost_usd_micros: int
    calls: int
    tokens: int
    by_model: dict[str, int]
    caps: Caps
    last_refusal: RefusalOut | None


class TestIn(BaseModel):
    __test__ = False
    confirm: bool = False


class TestOut(BaseModel):
    __test__ = False
    sent: bool
    model: str
    estimated_cost_usd_micros: int
    cost_usd_micros: int | None


@router.get("/llm/status", response_model=LlmStatus)
async def llm_status(ctx: Ctx) -> LlmStatus:
    s = ctx.settings_cache
    models = s.llm_models.api_key if s.llm_backend == "api_key" else s.llm_models.chatgpt
    tiers = [
        TierStatus(tier="light", model=models.light, priced=models.light in s.llm_prices.models),
        TierStatus(
            tier="reasoning", model=models.reasoning, priced=models.reasoning in s.llm_prices.models
        ),
    ]
    can_send, blocked_by = ctx.llm.available()
    return LlmStatus(
        backend=s.llm_backend,
        credential_present=bool(ctx.secrets.get("openai.api_key")),
        can_send=can_send,
        blocked_by=blocked_by,
        tiers=tiers,
        prices_as_of=s.llm_prices.as_of,
    )


@router.get("/llm/usage", response_model=LlmUsage)
async def llm_usage(ctx: Ctx, period: Literal["day", "month"] = "month") -> LlmUsage:
    spend = ctx.cost.spend(period)
    refusal = ctx.cost.ledger.last_refusal()
    return LlmUsage(
        period=period,
        since_ms=spend.since_ms,
        cost_usd_micros=spend.cost_micros,
        calls=spend.calls,
        tokens=spend.tokens,
        by_model=spend.by_model,
        caps=Caps(**ctx.settings_cache.budget.model_dump()),
        last_refusal=(
            RefusalOut(
                at_ms=int(refusal["ts"]),  # type: ignore[call-overload]
                model=str(refusal["model"]),
                code=str(refusal["error_code"]) if refusal["error_code"] else None,
            )
            if refusal
            else None
        ),
    )


@router.post("/llm/test", response_model=TestOut)
async def llm_test(body: TestIn, ctx: Ctx) -> TestOut:
    """Without `confirm`, say what a test would cost. With it, send one tiny request."""
    s = ctx.settings_cache
    tier: Tier = "light"
    model = model_for(s, s.llm_backend, tier)
    prompt = [("user", "Reply with the single word: ok")]
    estimate = ctx.cost.estimate(s.llm_backend, model, sum(len(c) for _, c in prompt), 16)
    if not body.confirm:
        return TestOut(
            sent=False, model=model, estimated_cost_usd_micros=estimate.micros, cost_usd_micros=None
        )
    result = await ctx.llm.call(
        "test", prompt, max_output_tokens=16, schema_version=str(time.time_ns())
    )
    return TestOut(
        sent=True,
        model=model,
        estimated_cost_usd_micros=estimate.micros,
        cost_usd_micros=result.cost_micros,
    )
