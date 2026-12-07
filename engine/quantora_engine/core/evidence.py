"""Evidence kinds shared by analysis and models. Analysis keeps its own meta type."""

from typing import Literal

EvidenceKind = Literal[
    "observed",
    "calculated",
    "historical_observation",
    "model_forecast",
    "statistical_estimate",
    "ai_interpretation",
    "assumption",
]
