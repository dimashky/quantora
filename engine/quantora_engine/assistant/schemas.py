"""What the model may answer with, and what the UI sends about the chart.

`AssistantTurn` is a strict schema (every field required, nullable where optional, no extra
keys) so both OpenAI backends accept it. The model proposes; `actions.py` validates.
"""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from quantora_engine.api.routes.bars import Timeframe

ActionType = Literal[
    "indicator_add",
    "indicator_remove",
    "layer_set",
    "panel_show",
    "timeframe_set",
    "focus_time",
    "draw",
    "drawings_clear",
    "request_forecast",
]
Layer = Literal["structure", "patterns", "forecast"]
Panel = Literal["evidence", "statistics", "structure", "timeframes", "relationships", "regimes"]
Shape = Literal["hline", "trend", "zone", "marker"]
Color = Literal["amber", "green", "red", "blue", "cyan", "purple", "pink", "gray"]
DEFAULT_COLOR: Color = "amber"
FetchTool = Literal[
    "chart_analysis",
    "setup_comparison",
    "price_summary",
    "indicators",
    "volume_stats",
    "levels",
    "patterns",
    "regimes",
    "forecast_track_record",
    "data_coverage",
]

MAX_ACTIONS = 8
MAX_FETCH = 3
MAX_LABEL = 60


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Point(_Strict):
    ts: int  # UTC milliseconds
    price: float


class Param(_Strict):
    name: str
    value: float


class Action(_Strict):
    type: ActionType
    id: str | None  # indicator id
    params: list[Param] | None  # indicator parameters; omitted ones use the defaults
    layer: Layer | None
    on: bool | None
    panel: Panel | None
    tf: Timeframe | None  # timeframe_set, request_forecast
    ts: int | None  # focus_time
    shape: Shape | None
    points: list[Point] | None
    label: str | None
    color: Color | None  # draw: null means amber
    drawing_ids: list[str] | None  # drawings_clear: null clears every AI drawing of this asset
    model_id: str | None  # request_forecast
    horizon: int | None
    evidence_ids: list[str] | None


class FetchRequest(_Strict):
    tool: FetchTool
    indicator_ids: list[str] | None
    k: int | None
    n: int | None


class AssistantTurn(_Strict):
    reply: str
    evidence_ids: list[str]
    actions: list[Action]
    fetch: list[FetchRequest]


# -- what the UI sends ------------------------------------------------------------


class IndicatorState(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: str
    params: dict[str, float] = Field(default_factory=dict)


class Pin(BaseModel):
    model_config = ConfigDict(extra="forbid")
    ts: int
    price: float


class ViewState(BaseModel):
    """The chart as the owner sees it. Small by design: this goes to the model."""

    model_config = ConfigDict(extra="forbid")
    instrument_id: int
    tf: Timeframe
    source: str | None = None
    sessions: Literal["regular", "all"] | None = None
    adjust: Literal["raw", "split"] = "split"
    visible_from_ms: int | None = None
    visible_to_ms: int | None = None
    indicators: list[IndicatorState] = Field(default_factory=list, max_length=8)
    structure: bool = False
    patterns: bool = False
    forecast: bool = False
    panel: Panel | None = None
    pin: Pin | None = None


class AnalysisKey(_Strict):
    instrument_id: int
    tf: Timeframe
    source: str
    sessions: Literal["regular", "all"]


class AnalysisEvidence(_Strict):
    id: str
    tool: str
    kind: str
    as_of_ms: int | None
    summary: dict[str, object]
    source: str | None = None


Bias = Literal["upward", "downward", "sideways", "unclear"]


class RetestSetup(_Strict):
    entry: float
    take_profit: float
    invalidation: float
    potential_move_pct: float
    reward_risk_ratio: float
    evidence_ids: list[str]


class AnalysisDrawing(_Strict):
    id: str
    instrument_id: int
    tf: Timeframe
    shape: Shape
    points: list[Point]
    label: str
    created_by: Literal["ai"] = "ai"
    evidence_ids: list[str]
    color: Color = DEFAULT_COLOR


class AnalysisSnapshot(_Strict):
    revision: int
    can_undo: bool = False
    visible_from_ms: int
    visible_through_ms: int
    as_of_ms: int
    bias: Bias
    reason: str
    setup: RetestSetup | None
    no_setup_reason: str | None
    indicators: list[IndicatorState]
    drawings: list[AnalysisDrawing]
    evidence: list[AnalysisEvidence]
    summary: str
    truncated: bool
    notes: list[str]


class AnalysisDraft(_Strict):
    draft_id: str
    snapshot: AnalysisSnapshot


AssistantMode = Literal["chart_analysis", "timeframe_brief", "setup_comparison"]


class SetupScenario(RetestSetup):
    direction: Literal["upward", "downward"]


class AssistantComparison(_Strict):
    mode: Literal["timeframe_brief", "setup_comparison"]
    visible_through_ms: int
    as_of_ms: int
    summary: str
    evidence: list[AnalysisEvidence]
    scenarios: list[SetupScenario]
    notes: list[str]
