"""Check every action the model proposed before anything reaches the chart.

The model proposes; this module decides. A rejected action is returned with a plain reason, so
the reply can say what was not done. Nothing here trusts a model-supplied time, price, id or
name: all are checked against the registry, the stored bars and the chart the owner has open.
"""

import asyncio
from typing import Any

import numpy as np
import pyarrow as pa

from quantora_engine.analysis.registry import REGISTRY, Spec, validate_specs
from quantora_engine.assistant.schemas import (
    DEFAULT_COLOR,
    MAX_LABEL,
    Action,
    IndicatorState,
    ViewState,
)
from quantora_engine.context import EngineContext
from quantora_engine.core.errors import EngineError
from quantora_engine.data.providers.base import TF_MS
from quantora_engine.models.baselines import is_baseline
from quantora_engine.models.catalog import get_spec
from quantora_engine.research import tools as rt
from quantora_engine.research.validator import BANNED

PRICE_SPAN = 3.0  # a price may sit this many window ranges beyond the window's high or low
FUTURE_BARS = 120  # a point may sit this many bars past the last stored bar
SHAPE_POINTS = {"hline": 1, "marker": 1, "trend": 2, "zone": 2}


class Rejected(Exception):
    """One action that cannot be applied; the message is the plain reason."""


class _Bars:
    def __init__(self, ts: Any, low: float, high: float, tf: str) -> None:
        self.ts = ts
        self.low = low
        self.high = high
        self.tf = tf

    def snap(self, t: int) -> int:
        end = int(self.ts[-1])
        if t < int(self.ts[0]):
            raise Rejected("A point is before the stored bars on this chart.")
        if t > end + FUTURE_BARS * TF_MS[self.tf]:
            raise Rejected("A point is too far past the latest bar.")
        if t > end:
            return t
        i = int(np.searchsorted(self.ts, t))
        if i >= len(self.ts):
            return end
        if i > 0 and abs(int(self.ts[i - 1]) - t) <= abs(int(self.ts[i]) - t):
            i -= 1
        return int(self.ts[i])

    def check_price(self, p: float) -> float:
        span = max(self.high - self.low, abs(self.high) * 0.01, 1e-9)
        if not (self.low - PRICE_SPAN * span <= p <= self.high + PRICE_SPAN * span):
            raise Rejected("A price is far outside the range of this chart.")
        return float(p)


def _bars(ctx: EngineContext, view: ViewState) -> _Bars:
    w = rt._window(ctx, view.instrument_id, view.tf, view.source, 1000)  # noqa: SLF001
    ts = w.page.column("ts").cast(pa.int64()).to_numpy()
    low = float(np.nanmin(w.page.column("low").to_numpy(zero_copy_only=False)))
    high = float(np.nanmax(w.page.column("high").to_numpy(zero_copy_only=False)))
    return _Bars(ts, low, high, view.tf)


def _label(text: str | None, default: str) -> str:
    label = (text or "").strip()[:MAX_LABEL] or default
    if BANNED.search(label):
        raise Rejected("The label used wording that is not allowed (advice or a forecast).")
    return label


def _check_indicator(ctx: EngineContext, view: ViewState, a: Action) -> dict[str, Any]:
    if not a.id or a.id not in REGISTRY:
        raise Rejected(f"There is no indicator called {a.id!r}.")
    params = {p.name: p.value for p in a.params or []}
    asset = ctx.instruments.get(view.instrument_id).asset_class
    specs = [Spec(id=i.id, params=i.params) for i in view.indicators]
    try:
        validate_specs([*specs, Spec(id=a.id, params=params)], tf=view.tf, asset_class=asset)
    except EngineError as exc:
        raise Rejected(exc.message) from exc
    return {"type": "indicator_add", "id": a.id, "params": params}


def _check_forecast(view: ViewState, a: Action) -> dict[str, Any]:
    model = a.model_id or ""
    try:
        if not is_baseline(model):
            get_spec(model)
    except Exception as exc:  # unknown model id: any catalogue error means "not available"
        raise Rejected(f"There is no forecasting model called {model!r}.") from exc
    horizon = a.horizon if a.horizon is not None else 12
    if not 1 <= horizon <= 120:
        raise Rejected("The forecast horizon must be between 1 and 120 bars.")
    # Never runs here: the owner confirms in the chat, and the app then starts the task.
    return {
        "type": "request_forecast",
        "model_id": model,
        "tf": a.tf or view.tf,
        "horizon": horizon,
        "needs_confirmation": True,
    }


def _draw(
    ctx: EngineContext, view: ViewState, a: Action, bars: _Bars, session_id: str, known: set[str]
) -> dict[str, Any]:
    if a.shape is None:
        raise Rejected("A drawing needs a shape.")
    pts = a.points or []
    if len(pts) != SHAPE_POINTS[a.shape]:
        raise Rejected(f"A {a.shape} needs {SHAPE_POINTS[a.shape]} point(s).")
    points = []
    for p in pts:
        t = bars.snap(p.ts) if a.shape != "hline" else int(bars.ts[-1])
        points.append({"ts": t, "price": bars.check_price(p.price)})
    if a.shape == "zone" and points[0]["price"] == points[1]["price"]:
        raise Rejected("A zone needs two different prices.")
    label = _label(a.label, "AI mark")
    cited = [e for e in (a.evidence_ids or []) if e in known]
    drawing = ctx.assistant.add_drawing(
        instrument_id=view.instrument_id,
        tf=view.tf,
        shape=a.shape,
        points=points,
        label=label,
        session_id=session_id,
        evidence_ids=cited,
        color=a.color or DEFAULT_COLOR,
    )
    return {"type": "draw", "drawing": drawing}


def _clear(ctx: EngineContext, view: ViewState, a: Action) -> dict[str, Any]:
    mine = {d["id"] for d in ctx.assistant.drawings(view.instrument_id, view.tf)}
    wanted = mine if a.drawing_ids is None else mine & set(a.drawing_ids)
    if not wanted:
        raise Rejected("There is no AI drawing to remove.")
    for did in wanted:
        ctx.assistant.set_deleted(did, True)
    return {"type": "drawings_clear", "drawing_ids": sorted(wanted)}


def _validate_one(
    ctx: EngineContext,
    view: ViewState,
    a: Action,
    bars: _Bars | None,
    session_id: str,
    known: set[str],
) -> dict[str, Any]:
    t = a.type
    if t == "indicator_add":
        return _check_indicator(ctx, view, a)
    if t == "indicator_remove":
        if not any(i.id == a.id for i in view.indicators):
            raise Rejected(f"{a.id!r} is not on the chart.")
        return {"type": t, "id": a.id}
    if t == "layer_set":
        if a.layer is None or a.on is None:
            raise Rejected("A layer change needs the layer and on or off.")
        return {"type": t, "layer": a.layer, "on": a.on}
    if t == "panel_show":
        if a.panel is None:
            raise Rejected("Showing a panel needs its name.")
        return {"type": t, "panel": a.panel}
    if t == "timeframe_set":
        have = ctx.analysis.datasets(view.instrument_id, view.source)
        if a.tf is None or a.tf not in have:
            raise Rejected(f"There are no stored bars for {a.tf} on this asset.")
        return {"type": t, "tf": a.tf}
    if t == "focus_time":
        if a.ts is None or bars is None:
            raise Rejected("Focusing needs a time.")
        return {"type": t, "ts": bars.snap(a.ts)}
    if t == "request_forecast":
        return _check_forecast(view, a)
    if t == "drawings_clear":
        return _clear(ctx, view, a)
    if t == "draw" and bars is not None:
        return _draw(ctx, view, a, bars, session_id, known)
    raise Rejected("That action is not available here.")


async def validate_actions(
    ctx: EngineContext,
    view: ViewState,
    actions: list[Action],
    session_id: str,
    known_evidence: set[str],
) -> tuple[list[dict[str, Any]], list[dict[str, str]]]:
    """(applied, rejected). Applied drawings are already stored; the app applies the rest."""

    def work() -> tuple[list[dict[str, Any]], list[dict[str, str]]]:
        try:
            bars: _Bars | None = _bars(ctx, view)
        except EngineError:
            bars = None  # no stored bars: drawing and focus are refused below
        applied: list[dict[str, Any]] = []
        rejected: list[dict[str, str]] = []
        # Indicator additions in one turn must also respect each other (the 8-indicator limit).
        working = view.model_copy(deep=True)
        for a in actions:
            try:
                out = _validate_one(ctx, working, a, bars, session_id, known_evidence)
            except Rejected as exc:
                rejected.append({"type": a.type, "reason": str(exc)})
                continue
            if out["type"] == "indicator_add":
                working.indicators.append(IndicatorState(id=out["id"], params=out["params"]))
            applied.append(out)
        return applied, rejected

    return await asyncio.to_thread(work)
