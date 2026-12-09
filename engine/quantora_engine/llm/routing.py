"""Purposes map to tiers, and tiers to the model ids the user chose. Never model names in code."""

from typing import Literal

from quantora_engine.core.settings import Settings
from quantora_engine.llm.errors import LlmModelUnknown

Purpose = Literal["intent", "claim_check", "synthesis", "test"]
Tier = Literal["light", "reasoning"]

_TIER: dict[str, Tier] = {
    "intent": "light",
    "claim_check": "light",
    "test": "light",
    "synthesis": "reasoning",
}


def route(purpose: Purpose) -> Tier:
    return _TIER[purpose]


def model_for(settings: Settings, backend: str, tier: Tier) -> str:
    """The chosen model id, or a refusal. Nothing is guessed."""
    models = settings.llm_models.api_key if backend == "api_key" else settings.llm_models.chatgpt
    model = models.light if tier == "light" else models.reasoning
    if not model.strip():
        raise LlmModelUnknown(tier)
    return model.strip()
