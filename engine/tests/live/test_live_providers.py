"""Live provider checks (marker `live`; deselected by default, run with `pytest -m live`).

Binance needs no key and is checked here. Alpaca needs the user's own key, which never
reaches a test: `python -m tests.live.alpaca_live_check` is run by the user in a terminal and
writes alpaca_live_results.json; the Alpaca tests skip until that file exists, then assert on it.
"""

import asyncio
import json
import time
from collections.abc import AsyncIterator
from typing import Any

import pytest

from quantora_engine.context import EngineContext
from quantora_engine.data import sync
from quantora_engine.data.bars import read_bars
from quantora_engine.data.symbols import SymbolRef
from tests.live import alpaca_live_check as check

DAY_MS = 86_400_000

needs_results = pytest.mark.skipif(
    not check.RESULTS.exists(), reason="run `python -m tests.live.alpaca_live_check` first"
)


@pytest.fixture
async def eng(ctx: EngineContext) -> AsyncIterator[EngineContext]:
    ctx.set_network_mode("sync")
    yield ctx
    await ctx.queue.shutdown(timeout_s=1)
    await ctx.gateway.aclose()
    ctx.bus.close()


@pytest.mark.live
async def test_binance_live_btcusdt_1d(eng: EngineContext) -> None:
    ref = SymbolRef(
        provider="binance",
        provider_symbol="BTCUSDT",
        symbol="BTCUSDT",
        asset_class="crypto",
        currency="USDT",
        base_asset="BTC",
        quote_asset="USDT",
        tz="UTC",
    )
    iid = eng.instruments.add(ref).id
    now = int(time.time() * 1000)
    start = (now // DAY_MS - 10) * DAY_MS  # 00:00 UTC, ten days ago
    (task_id,) = sync.submit_syncs(eng, [(iid, "1D")], start_ms=start)
    async with asyncio.timeout(60):
        while (rec := eng.queue.get(task_id)).state not in ("completed", "failed", "interrupted"):
            await asyncio.sleep(0.1)
    assert rec.state == "completed", rec.error
    bars = read_bars(eng.market_db, iid, "1D", "binance").to_pylist()
    assert len(bars) >= 10
    last_open = int(bars[-1]["ts"].timestamp() * 1000)
    assert last_open + DAY_MS <= now  # the bar for today, still open, was not stored
    assert all(b["high"] >= b["low"] and b["volume"] >= 0 for b in bars)


def _results() -> dict[str, Any]:
    data: dict[str, Any] = json.loads(check.RESULTS.read_text())
    return data["checks"]


@needs_results
@pytest.mark.live
def test_alpaca_live_sip_volume() -> None:
    sip = _results()["sip_volume"]
    assert "error" not in sip, sip.get("error")
    assert sip["consolidated_volume"] == check.CONSOLIDATED_VOLUME
    gap = abs(sip["alpaca_volume"] - check.CONSOLIDATED_VOLUME) / check.CONSOLIDATED_VOLUME
    assert gap <= check.VOLUME_TOLERANCE, "SIP volume is not consolidated: use single_venue"


@needs_results
@pytest.mark.live
def test_alpaca_live_splits_shape() -> None:
    splits = _results()["splits"]
    assert "error" not in splits, splits.get("error")
    assert {"ex_date": check.SPLIT_EX_DATE.isoformat(), "ratio": check.SPLIT_RATIO} in splits[
        "actions"
    ]


@needs_results
@pytest.mark.live
def test_alpaca_live_daily_ext_hours() -> None:
    daily = _results()["daily_ext_hours"]
    assert "error" not in daily, daily.get("error")
    assert daily["verdict"] in ("includes_extended_hours", "regular_only")


def test_results_writer_refuses_a_key(tmp_path: Any) -> None:
    out = tmp_path / "r.json"
    with pytest.raises(SystemExit):
        check.write_results({"x": "PKABCDEF123"}, ["PKABCDEF123"], out)
    assert not out.exists()
    check.write_results({"x": "fine"}, ["PKABCDEF123"], out)
    assert out.exists()
