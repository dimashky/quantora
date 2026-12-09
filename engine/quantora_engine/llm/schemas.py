from dataclasses import dataclass, field
from typing import Any

from pydantic import BaseModel

from quantora_engine.cost.prices import Usage


@dataclass(frozen=True)
class LlmResult:
    structured: BaseModel | None
    text: str
    tool_calls: list[dict[str, Any]] = field(default_factory=list)
    usage: Usage = field(default_factory=Usage)
    cost_micros: int = 0
    cached: bool = False
    model: str = ""
    tier: str = ""
    backend: str = ""
    # Set when the first-choice backend could not serve the call: its plain-language reason.
    fell_back_from: str | None = None
