import json
from typing import Any

import pytest
from pydantic import ValidationError

from quantora_engine.context import EngineContext
from quantora_engine.research import summaries as sm
from quantora_engine.research.tools import TOOLS, ToolError, run_tool, tool_schemas
from tests.api.seed import DAY, add_instrument, seed_bars

N = 120


def seed(ctx: EngineContext, tf: str = "1D", n: int = N, skip: set[int] | None = None) -> int:
    iid = add_instrument(ctx, "BTCUSDT", "crypto")
    seed_bars(ctx, iid, tf, "binance", n, step=DAY, session="na", scope="single_venue", skip=skip)
    return iid


async def test_registry_is_fixed_and_strict() -> None:
    assert set(TOOLS) == {
        "data_coverage", "price_summary", "indicators", "volume_stats", "levels", "patterns",
        "mtf", "regimes", "correlation", "forecast", "forecast_track_record",
    }  # fmt: skip
    for schema in tool_schemas():
        assert schema["parameters"]["additionalProperties"] is False, schema["name"]
    with pytest.raises(ToolError) as err:
        await run_tool(None, "drop_table", {})  # type: ignore[arg-type]
    assert err.value.code == "research.unknown_tool"


async def test_unknown_argument_is_refused(ctx: EngineContext) -> None:
    iid = seed(ctx)
    with pytest.raises(ValidationError):
        await run_tool(ctx, "price_summary", {"instrument_id": iid, "tf": "1D", "sql": "x"})
    with pytest.raises(ValidationError):
        await run_tool(ctx, "price_summary", {"instrument_id": iid, "tf": "1D", "bars": 5})


async def test_data_coverage(ctx: EngineContext) -> None:
    iid = seed(ctx)
    (ev,) = await run_tool(ctx, "data_coverage", {"instrument_id": iid})
    assert ev.kind == "observed" and ev.dataset["symbol"] == "BTCUSDT"
    row = ev.summary["datasets"][0]
    assert row["tf"] == "1D" and row["bars"] == N and row["primary"] is True


async def test_price_summary_gives_observed_and_calculated(ctx: EngineContext) -> None:
    iid = seed(ctx)
    obs, calc = await run_tool(
        ctx, "price_summary", {"instrument_id": iid, "tf": "1D", "bars": 100}
    )
    assert (obs.kind, calc.kind) == ("observed", "calculated")
    assert obs.summary["last_close"] == 100 + N - 1 and obs.summary["bars"] == 100
    assert calc.summary["returns"]["20_bars_pct"] == round((219 / 199 - 1) * 100, 3)
    assert obs.as_of_ms == obs.summary["last_ts_ms"]


async def test_flagged_bars_reach_quality_flags(ctx: EngineContext) -> None:
    iid = seed(ctx)
    ts = 1_700_000_000_000 + 50 * DAY

    def flag(conn: Any) -> None:
        conn.execute(
            "INSERT INTO data_issues (instrument_id, timeframe, source, ts_start, ts_end, kind) "
            "VALUES (?, '1D', 'binance', epoch_ms(?), epoch_ms(?), 'outlier')",
            [iid, ts, ts],
        )

    ctx.market_db.write(flag)
    obs, calc = await run_tool(
        ctx, "price_summary", {"instrument_id": iid, "tf": "1D", "bars": 200}
    )
    assert "outlier:1" in obs.quality_flags and obs.quality_flags == calc.quality_flags


async def test_no_data_is_a_plain_refusal(ctx: EngineContext) -> None:
    iid = seed(ctx)
    with pytest.raises(ToolError) as err:
        await run_tool(ctx, "price_summary", {"instrument_id": iid, "tf": "1h"})
    assert err.value.code == "research.no_data"


async def test_indicators_summary_with_families(ctx: EngineContext) -> None:
    iid = seed(ctx)
    (ev,) = await run_tool(
        ctx,
        "indicators",
        {
            "instrument_id": iid,
            "tf": "1D",
            "indicators": [{"id": "sma", "params": {"n": 20}}, {"id": "rsi", "params": {"n": 14}}],
        },
    )
    cols = ev.summary["indicators"]
    assert (
        cols["sma_20.value"]["family"] == "trend" and cols["rsi_14.value"]["family"] == "momentum"
    )
    assert cols["sma_20.value"]["latest"] == pytest.approx(sm.sig(100 + N - 1 - 9.5), rel=1e-3)
    assert len(cols["sma_20.value"]["tail"]) == 5
    assert ev.kind == "calculated"


@pytest.mark.parametrize("tool", ["volume_stats", "levels", "patterns", "regimes"])
async def test_window_tools_return_compact_evidence(ctx: EngineContext, tool: str) -> None:
    iid = seed(ctx)
    (ev,) = await run_tool(ctx, tool, {"instrument_id": iid, "tf": "1D", "bars": 100})
    assert sm.size(ev.summary) <= sm.DEFAULT_CAP
    assert ev.dataset == {
        "instrument_id": iid,
        "symbol": "BTCUSDT",
        "tf": "1D",
        "source": "binance",
    }
    assert ev.kind == ("statistical_estimate" if tool == "regimes" else "calculated")
    json.dumps(ev.summary, allow_nan=False)


async def test_mtf_and_correlation(ctx: EngineContext) -> None:
    a = seed(ctx)
    b = add_instrument(ctx, "ETHUSDT", "crypto")
    seed_bars(ctx, b, "1D", "binance", N, step=DAY, session="na", scope="single_venue", base=50)
    (m,) = await run_tool(ctx, "mtf", {"instrument_id": a})
    assert m.kind == "calculated" and sm.size(m.summary) <= sm.DEFAULT_CAP
    (c,) = await run_tool(ctx, "correlation", {"instrument_ids": [a, b], "tf": "1D", "bars": 100})
    assert c.kind == "statistical_estimate" and c.dataset["symbols"] == ["BTCUSDT", "ETHUSDT"]


async def test_baseline_forecast_goes_through_the_task_queue(ctx: EngineContext) -> None:
    iid = seed(ctx, tf="1D")
    (ev,) = await run_tool(
        ctx,
        "forecast",
        {
            "instrument_id": iid,
            "tf": "1D",
            "model_id": "baseline:drift",
            "horizon": 5,
            "context_bars": 40,
        },
    )
    assert ev.kind == "statistical_estimate" and ev.tool == "forecast"
    assert ev.summary["horizon_steps"] == 5 and ev.summary["calibrated"] is False
    assert ev.summary["last_close"] == 100 + N - 1
    assert ev.summary["end_step"], ev.summary
    assert ctx.models.loaded() == [] if hasattr(ctx.models, "loaded") else True


async def test_track_record_is_uncalibrated_and_empty_at_first(ctx: EngineContext) -> None:
    (ev,) = await run_tool(ctx, "forecast_track_record", {})
    assert ev.kind == "statistical_estimate" and "uncalibrated" in ev.quality_flags
    assert ev.summary["found"] == 0


def test_summary_helpers() -> None:
    assert sm.sig(0.000123456) == 0.0001235 and sm.sig(1234.5678) == 1235
    assert sm.sig(float("nan")) is None and sm.sig(float("inf")) is None
    big: dict[str, Any] = {"rows": [{"v": i * 1.234567} for i in range(40)], "evidence": {"x": 1}}
    out = sm.fit(sm.compact(big), cap=100)
    assert "evidence" not in out and out["rows_total"] == 40 and out["reduced"] == ["rows"]
    assert sm.size(out) <= 100
    assert sm.quality_flags({"flagged_counts": {"gap": 3}, "provisional": {"active": True}}) == [
        "gap:3",
        "provisional",
    ]
