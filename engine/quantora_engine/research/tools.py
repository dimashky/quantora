"""A fixed registry of read-only tools. Each wraps an existing engine service (the same code the
API routes run) and returns compact, citable `Evidence`. The model never gets raw bars, SQL,
files or a way to run anything outside this registry."""

import asyncio
import json
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any, Literal

import numpy as np
import pyarrow as pa
from pydantic import BaseModel, ConfigDict, Field

from quantora_engine.analysis.evidence import from_schema_metadata
from quantora_engine.analysis.registry import REGISTRY, Spec, validate_specs
from quantora_engine.api.routes import analysis as ar
from quantora_engine.api.routes import forecasts as fr
from quantora_engine.api.routes.bars import Timeframe
from quantora_engine.context import EngineContext
from quantora_engine.core.errors import EngineError
from quantora_engine.data.flags import GAP_BIT, KIND_BITS, MISSING_VOLUME_BIT
from quantora_engine.models.contract import ForecastRequest
from quantora_engine.models.task import submit_forecast_request
from quantora_engine.research import summaries as sm
from quantora_engine.research.types import Evidence, EvidenceKind

FORECAST_WAIT_S = 900.0


class ToolError(EngineError):
    status = 409

    def __init__(self, code: str, message: str, hint: str | None = None) -> None:
        super().__init__(code, message, hint)


class _P(BaseModel):
    model_config = ConfigDict(extra="forbid")


class InstrumentParams(_P):
    instrument_id: int


class DatasetParams(_P):
    instrument_id: int
    tf: Timeframe
    bars: int = Field(default=300, ge=20, le=1000)  # the latest N stored bars
    source: str | None = None  # default: the dataset's primary source
    visible_from_ms: int | None = None
    visible_to_ms: int | None = None
    sessions: Literal["regular", "all"] | None = None
    adjust: Literal["raw", "split"] = "split"


class IndicatorSpec(_P):
    id: str
    params: dict[str, float] = Field(default_factory=dict)


class IndicatorsParams(DatasetParams):
    indicators: list[IndicatorSpec] = Field(min_length=1, max_length=8)


class VolumeParams(DatasetParams):
    n: int = Field(default=20, ge=2, le=200)


class PivotParams(DatasetParams):
    k: int = Field(default=5, ge=2, le=20)


class MtfParams(_P):
    instrument_id: int
    source: str | None = None


class CorrelationParams(_P):
    instrument_ids: list[int] = Field(min_length=2, max_length=6)
    tf: Timeframe
    bars: int = Field(default=250, ge=40, le=1000)
    window: int = Field(default=60, ge=10, le=200)


class ForecastParams(_P):
    instrument_id: int
    tf: Timeframe
    model_id: str
    horizon: int = Field(default=12, ge=1, le=120)
    context_bars: int = Field(default=256, ge=16, le=512)
    source: str | None = None


class TrackRecordParams(_P):
    model_id: str | None = None


@dataclass(frozen=True)
class Tool:
    name: str
    description: str
    params_model: type[_P]
    run: Callable[[EngineContext, Any], Awaitable[list[Evidence]]]
    heavy: bool = False  # for the resource plan: loads a model or reads long windows
    needs_model: bool = False


@dataclass(frozen=True)
class _Window:
    symbol: str
    source: str
    tf: str
    sessions: Literal["regular", "all"]
    start: int
    end: int
    page: pa.Table
    flags: Any
    volume_scope: str
    adjust: Literal["raw", "split"] = "split"


def _dataset(w: _Window, instrument_id: int) -> dict[str, Any]:
    return {"instrument_id": instrument_id, "symbol": w.symbol, "tf": w.tf, "source": w.source}


def _window(
    ctx: EngineContext,
    instrument_id: int,
    tf: str,
    source: str | None,
    bars: int,
    view: DatasetParams | None = None,
) -> _Window:
    """The latest `bars` stored bars of one dataset. Blocking."""
    inst = ctx.instruments.get(instrument_id)
    cov = ctx.analysis.datasets(instrument_id, source).get(tf)
    if cov is None:
        raise ToolError(
            "research.no_data",
            f"There are no {tf} bars for {inst.symbol}"
            + (f" from {source}." if source else " yet."),
            "Sync this timeframe or import a file.",
        )
    sessions = (view.sessions if view else None) or ctx.settings_cache.sessions
    adjust = view.adjust if view else "split"
    page, flags = ctx.analysis.read_latest(
        instrument_id,
        tf,
        cov.source,
        adjust=adjust,
        sessions=sessions,
        n=bars,
        before=view.visible_to_ms + 1 if view and view.visible_to_ms is not None else None,
    )
    if view and view.visible_from_ms is not None:
        opens = page.column("ts").cast(pa.int64()).to_numpy()
        offset = int(np.searchsorted(opens, view.visible_from_ms))
        page, flags = page.slice(offset), flags[offset:]
    if page.num_rows == 0:
        raise ToolError("research.no_data", f"No {tf} bars for {inst.symbol} fall in this view.")
    ts = page.column("ts").cast(pa.int64()).to_numpy()
    return _Window(
        inst.symbol,
        cov.source,
        tf,
        sessions,
        int(ts[0]),
        int(ts[-1]),
        page,
        flags,
        cov.volume_scope,
        adjust,
    )


def _json(resp: Any) -> dict[str, Any]:
    out: dict[str, Any] = json.loads(resp.body)
    return out


def _calc(
    tool: str,
    params: BaseModel,
    ds: dict[str, Any],
    as_of: int,
    body: dict[str, Any],
    flags: list[str],
    kind: EvidenceKind = "calculated",
) -> Evidence:
    return Evidence(
        kind=kind,
        tool=tool,
        params=params.model_dump(mode="json"),
        dataset=ds,
        as_of_ms=as_of,
        summary=sm.fit(sm.compact(body)),
        quality_flags=flags,
    )


# -- tools -------------------------------------------------------------------


async def data_coverage(ctx: EngineContext, p: InstrumentParams) -> list[Evidence]:
    def work() -> Evidence:
        inst = ctx.instruments.get(p.instrument_id)
        cov = [c.model_dump() for c in ctx.coverage.get(p.instrument_id) if c.bar_count > 0]
        with ctx.market_db.cursor() as cur:
            rows = cur.execute(
                "SELECT kind, count(*) FROM data_issues WHERE instrument_id = ? GROUP BY kind",
                [p.instrument_id],
            ).fetchall()
        issues = {str(k): int(n) for k, n in rows}
        ends = [c["end_ts"] for c in cov if c["end_ts"]]
        return Evidence(
            "observed",
            "data_coverage",
            p.model_dump(mode="json"),
            {"instrument_id": p.instrument_id, "symbol": inst.symbol},
            max(ends) if ends else 0,
            sm.fit(sm.summarise_coverage(cov, issues)),
            [f"issue_{k}:{n}" for k, n in sorted(issues.items())],
        )

    return [await asyncio.to_thread(work)]


async def price_summary(ctx: EngineContext, p: DatasetParams) -> list[Evidence]:
    def work() -> list[Evidence]:
        w = _window(ctx, p.instrument_id, p.tf, p.source, p.bars, p)

        def col(n: str) -> Any:
            return w.page.column(n).to_numpy(zero_copy_only=False).astype(np.float64)

        ts = w.page.column("ts").cast(pa.int64()).to_numpy()
        counts = {"gap": int(((w.flags & GAP_BIT) != 0).sum())}
        counts.update({k: int(((w.flags & bit) != 0).sum()) for k, bit in KIND_BITS.items()})
        gaps = counts["gap"]
        missing = int(((w.flags & MISSING_VOLUME_BIT) != 0).sum())
        obs, calc = sm.summarise_prices(ts, col("high"), col("low"), col("close"), gaps, missing)
        flags = [f"{k}:{n}" for k, n in sorted(counts.items()) if n]
        flags += [f"missing_volume:{missing}"] if missing else []
        ds, params = _dataset(w, p.instrument_id), p.model_dump(mode="json")
        return [
            Evidence("observed", "price_summary", params, ds, w.end, sm.fit(obs), flags),
            Evidence("calculated", "price_summary", params, ds, w.end, sm.fit(calc), flags),
        ]

    return await asyncio.to_thread(work)


async def indicators(ctx: EngineContext, p: IndicatorsParams) -> list[Evidence]:
    w = await asyncio.to_thread(_window, ctx, p.instrument_id, p.tf, p.source, p.bars, p)
    asset = (await asyncio.to_thread(ctx.instruments.get, p.instrument_id)).asset_class
    specs = validate_specs(
        [Spec(id=i.id, params=i.params) for i in p.indicators], tf=p.tf, asset_class=asset
    )
    families = {rs.prefix: str(REGISTRY[rs.id].family) for rs in specs}
    body = ar.SeriesBody(
        instrument_id=p.instrument_id, tf=p.tf, source=w.source, adjust=w.adjust,
        sessions=w.sessions, start=w.start, end=w.end,
        specs=[Spec(id=i.id, params=i.params) for i in p.indicators],
    )  # fmt: skip
    resp = await ar.post_series(body, ctx)
    if resp.status_code != 200:
        raise ToolError(
            "research.too_large", "That calculation is too large to run for a question."
        )
    table = pa.ipc.open_stream(resp.body).read_all()
    evidence = from_schema_metadata(table.schema.metadata)
    cols = {
        n: table.column(n).to_numpy(zero_copy_only=False).astype(np.float64)
        for n in table.column_names
        if n not in {"ts", "flags"}
    }
    summary = sm.fit(sm.summarise_indicators(cols, families))
    return [
        Evidence(
            "calculated", "indicators", p.model_dump(mode="json"), _dataset(w, p.instrument_id),
            w.end, summary, sm.quality_flags(evidence.model_dump()),
        )
    ]  # fmt: skip


async def _window_tool(
    ctx: EngineContext,
    p: DatasetParams,
    tool: str,
    handler: Callable[[Any, EngineContext], Awaitable[Any]],
    body_type: type[BaseModel],
    extra: dict[str, Any],
    kind: EvidenceKind = "calculated",
) -> list[Evidence]:
    w = await asyncio.to_thread(_window, ctx, p.instrument_id, p.tf, p.source, p.bars, p)
    body = body_type(
        instrument_id=p.instrument_id, tf=p.tf, source=w.source, adjust=w.adjust,
        sessions=w.sessions, start=w.start, end=w.end, **extra,
    )  # fmt: skip
    data = _json(await handler(body, ctx))
    flags = sm.quality_flags(data.get("evidence"))
    return [_calc(tool, p, _dataset(w, p.instrument_id), w.end, data, flags, kind)]


async def volume_stats(ctx: EngineContext, p: VolumeParams) -> list[Evidence]:
    return await _window_tool(ctx, p, "volume_stats", ar.post_stats, ar.StatsBody, {"n": p.n})


async def levels(ctx: EngineContext, p: PivotParams) -> list[Evidence]:
    return await _window_tool(ctx, p, "levels", ar.post_levels, ar.LevelsBody, {"k": p.k})


async def patterns(ctx: EngineContext, p: PivotParams) -> list[Evidence]:
    return await _window_tool(ctx, p, "patterns", ar.post_patterns, ar.PatternsBody, {"k": p.k})


async def regimes(ctx: EngineContext, p: DatasetParams) -> list[Evidence]:
    return await _window_tool(
        ctx, p, "regimes", ar.post_regimes, ar.RegimesBody, {}, "statistical_estimate"
    )


async def mtf(ctx: EngineContext, p: MtfParams) -> list[Evidence]:
    data = _json(await ar.post_mtf(ar.MtfBody(instrument_id=p.instrument_id, source=p.source), ctx))
    inst = await asyncio.to_thread(ctx.instruments.get, p.instrument_id)
    ends = [c.end_ts or 0 for c in ctx.coverage.get(p.instrument_id)]
    evs = data.get("evidence")
    flags = sm.merge_flags(evs if isinstance(evs, list) else [evs] if evs else [])
    return [
        _calc(
            "mtf",
            p,
            {"instrument_id": p.instrument_id, "symbol": inst.symbol},
            max(ends or [0]),
            data,
            flags,
        )
    ]


async def correlation(ctx: EngineContext, p: CorrelationParams) -> list[Evidence]:
    ws = [await asyncio.to_thread(_window, ctx, i, p.tf, None, p.bars) for i in p.instrument_ids]
    start, end = max(w.start for w in ws), min(w.end for w in ws)
    body = ar.CorrelationBody(
        instrument_ids=p.instrument_ids, tf=p.tf, adjust="split", sessions=ws[0].sessions,
        start=start, end=end, window=p.window,
    )  # fmt: skip
    data = _json(await ar.post_correlation(body, ctx))
    flags = sm.merge_flags(data.get("evidence") or [])
    ds = {"instrument_ids": p.instrument_ids, "symbols": [w.symbol for w in ws], "tf": p.tf}
    return [_calc("correlation", p, ds, end, data, flags, "statistical_estimate")]


def _close_paths(detail: fr.ForecastDetail) -> tuple[np.ndarray, list[float] | None]:
    values = np.asarray(detail.values, dtype=np.float64)  # rows x steps x channels
    idx = detail.channels.index("close")
    levels = detail.evidence.get("quantile_levels")
    return values[:, :, idx], levels


async def forecast(ctx: EngineContext, p: ForecastParams) -> list[Evidence]:
    w = await asyncio.to_thread(_window, ctx, p.instrument_id, p.tf, p.source, p.context_bars)
    request = ForecastRequest(
        model_id=p.model_id, instrument_id=p.instrument_id, tf=p.tf, source=w.source,
        adjust="split", sessions=w.sessions, as_of=w.end, context_bars=p.context_bars,
        horizon=p.horizon, seed=0,
    )  # fmt: skip
    task_id = submit_forecast_request(ctx, request)
    deadline = time.monotonic() + FORECAST_WAIT_S
    try:
        while True:
            rec = ctx.queue.get(task_id)
            if rec.state.finished:
                break
            if time.monotonic() > deadline:
                raise ToolError(
                    "research.forecast_timeout", "The forecast took too long and was stopped."
                )
            await asyncio.sleep(0.2)
    except BaseException:
        try:
            ctx.queue.cancel(task_id)
        except EngineError:
            pass
        raise
    if rec.state.value != "completed" or not rec.result:
        message = rec.error.message if rec.error else "The forecast did not finish."
        raise ToolError("research.forecast_failed", message)
    detail = await fr.get_forecast(str(rec.result["run_id"]), ctx)
    paths, levels_ = _close_paths(detail)
    last = float(np.asarray(w.page.column("close").to_numpy(zero_copy_only=False))[-1])
    steps = paths.shape[1]

    def band(step: int) -> dict[str, Any]:
        col = paths[:, step]
        if detail.distribution == "point":
            return {"value": sm.sig(float(col[0]))}
        if detail.distribution == "quantiles" and levels_:
            pick = {q: float(col[i]) for i, q in enumerate(levels_)}
            return {f"p{int(q * 100)}": sm.sig(v) for q, v in pick.items() if q in (0.1, 0.5, 0.9)}
        q10, q50, q90 = (float(x) for x in np.quantile(col, [0.1, 0.5, 0.9]))
        return {"p10": sm.sig(q10), "p50": sm.sig(q50), "p90": sm.sig(q90)}

    end_band = band(steps - 1)
    mid = end_band.get("p50", end_band.get("value"))
    summary = {
        "model_id": detail.model_id,
        "model_name": detail.model_name,
        "distribution": detail.distribution,
        "horizon_steps": steps,
        "last_close": sm.sig(last),
        "as_of_ms": w.end,
        "mid_step": band(steps // 2),
        "end_step": end_band,
        "median_change_pct": sm.sig((mid / last - 1) * 100) if mid else None,
        "backend_used": detail.evidence.get("backend_used") or detail.resources.get("backend"),
        "calibrated": bool((detail.evidence.get("calibration") or {}).get("calibrated", False)),
        "statement": (detail.evidence.get("calibration") or {}).get("statement"),
    }
    kind: EvidenceKind = (
        "statistical_estimate"
        if detail.evidence.get("kind") == "statistical_estimate"
        else "model_forecast"
    )
    return [
        Evidence(
            kind,
            "forecast",
            p.model_dump(mode="json"),
            _dataset(w, p.instrument_id),
            w.end,
            sm.fit(summary),
            [],
        )
    ]


async def forecast_track_record(ctx: EngineContext, p: TrackRecordParams) -> list[Evidence]:
    def work() -> Evidence:
        rows = [r for r in ctx.forecasts.list_evaluations() if r.status == "completed"]
        if p.model_id:
            rows = [r for r in rows if p.model_id in json.dumps(r.config)]
        recent = [
            {
                "evaluation_id": r.id,
                "metrics": r.metrics,
                "small_sample": r.small_sample,
                "created_at": r.created_at,
            }
            for r in rows[:5]
        ]
        flags = ["small_sample"] if any(r["small_sample"] for r in recent) else []
        flags.append("uncalibrated")
        return Evidence(
            "statistical_estimate", "forecast_track_record", p.model_dump(mode="json"), {},
            max([int(str(r["created_at"])) for r in recent] or [0]),
            sm.fit(sm.compact({"evaluations": recent, "found": len(rows)})), flags,
        )  # fmt: skip

    return [await asyncio.to_thread(work)]


TOOLS: dict[str, Tool] = {
    t.name: t
    for t in (
        Tool(
            "data_coverage",
            "Which datasets are stored, their date ranges and data issues.",
            InstrumentParams,
            data_coverage,
        ),
        Tool(
            "price_summary",
            "Latest price, window range, returns and drawdown from stored bars.",
            DatasetParams,
            price_summary,
        ),
        Tool(
            "indicators",
            "Latest values of up to 8 named indicators (see the indicator catalogue).",
            IndicatorsParams,
            indicators,
        ),
        Tool(
            "volume_stats",
            "Return and volume statistics, relative volume and breakout behaviour.",
            VolumeParams,
            volume_stats,
        ),
        Tool(
            "levels",
            "Support and resistance levels from pivots, with touches and holds.",
            PivotParams,
            levels,
        ),
        Tool(
            "patterns",
            "Detected chart patterns and how similar ones played out historically.",
            PivotParams,
            patterns,
        ),
        Tool(
            "mtf",
            "Trend, momentum and volatility across every stored timeframe.",
            MtfParams,
            mtf,
            heavy=True,
        ),
        Tool(
            "regimes",
            "Trend, volatility, momentum and drawdown regime labels.",
            DatasetParams,
            regimes,
        ),
        Tool(
            "correlation",
            "Rolling correlation and relative strength between instruments.",
            CorrelationParams,
            correlation,
            heavy=True,
        ),
        Tool(
            "forecast",
            "Run one forecasting model through the scheduler and summarise its close.",
            ForecastParams,
            forecast,
            heavy=True,
            needs_model=True,
        ),
        Tool(
            "forecast_track_record",
            "Stored walk-forward scores of the forecasting models.",
            TrackRecordParams,
            forecast_track_record,
        ),
    )
}


def tool_schemas() -> list[dict[str, Any]]:
    """What the planner may be told: names, descriptions and strict parameter schemas."""
    return [
        {
            "name": t.name,
            "description": t.description,
            "parameters": t.params_model.model_json_schema(),
        }
        for t in TOOLS.values()
    ]


async def run_tool(ctx: EngineContext, name: str, raw: dict[str, Any]) -> list[Evidence]:
    """Validate the arguments against the tool's schema, then run it."""
    tool = TOOLS.get(name)
    if tool is None:
        raise ToolError("research.unknown_tool", f"There is no tool called {name}.")
    return await tool.run(ctx, tool.params_model.model_validate(raw))
