"""Token prices from the user's price table, in integer micro-dollars."""

from dataclasses import dataclass

from quantora_engine.core.errors import EngineError
from quantora_engine.core.settings import LlmPrices, ModelPrice

CHARS_PER_TOKEN = 3.5
ESTIMATE_MARGIN = 1.15


@dataclass(frozen=True)
class Usage:
    """Token counts as the provider reports them. `output_tokens` includes reasoning."""

    input_tokens: int = 0
    cached_tokens: int = 0
    output_tokens: int = 0
    reasoning_tokens: int = 0

    @property
    def total(self) -> int:
        return self.input_tokens + self.output_tokens


class PriceMissing(EngineError):
    status = 409

    def __init__(self, model: str) -> None:
        super().__init__(
            "cost.price_missing",
            f"There is no price for {model or 'the chosen model'}, so Quantora cannot check "
            "the cost and did not send anything.",
            "Add its price in Settings, under AI.",
        )


def price_for(prices: LlmPrices, model: str) -> ModelPrice:
    found = prices.models.get(model)
    if found is None:
        raise PriceMissing(model)
    return found


def cost_micros(price: ModelPrice, usage: Usage) -> int:
    """Dollars per million tokens equal micro-dollars per token, so no scaling is needed."""
    cached = min(usage.cached_tokens, usage.input_tokens)
    fresh = usage.input_tokens - cached
    return round(
        fresh * price.input + cached * price.cached_input + usage.output_tokens * price.output
    )


def estimate_input_tokens(chars: int) -> int:
    return int(-(-chars * ESTIMATE_MARGIN // CHARS_PER_TOKEN))


def usd_to_micros(usd: float) -> int:
    return round(usd * 1_000_000)
