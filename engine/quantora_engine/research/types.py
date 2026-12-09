from dataclasses import dataclass, field
from typing import Any, Literal

EvidenceKind = Literal["observed", "calculated", "statistical_estimate", "model_forecast"]


@dataclass(frozen=True)
class Evidence:
    """One citable result of a tool. `summary` is the compact form that may go to the model."""

    kind: EvidenceKind
    tool: str
    params: dict[str, Any]
    dataset: dict[str, Any]  # instrument_id, symbol, tf, source (empty for cross-dataset tools)
    as_of_ms: int
    summary: dict[str, Any]
    quality_flags: list[str] = field(default_factory=list)
