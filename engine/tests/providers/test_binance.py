import asyncio
import json
from collections.abc import AsyncIterator
from datetime import UTC, date, datetime
from pathlib import Path

import httpx
import pyarrow as pa
import pytest
import respx

from quantora_engine.core.errors import ProviderError
from quantora_engine.data.bars import BAR_SCHEMA
from quantora_engine.data.providers.base import BarPage, bar_end_ms, final_cutoff
from quantora_engine.data.providers.binance import BinanceProvider
from quantora_engine.data.symbols import SymbolRef
from quantora_engine.net.gateway import BlockedByNetworkMode, EgressGateway, NetworkMode
from quantora_engine.net.ratelimit import WeightTracker
from quantora_engine.store.sqlite import DEFAULT_MIGRATIONS, AppDB

FIX = Path(__file__).parent.parent / "fixtures" / "binance"
PRIMARY = "https://data-api.binance.vision/api/v3"
FALLBACK = "https://api.binance.com/api/v3"
HOUR = 3_600_000
FAR_FUTURE = 4_000_000_000_000
START = 1_700_002_800_000
P2_START = START + 3 * HOUR

BTC = SymbolRef(
    provider="binance",
    provider_symbol="BTCUSDT",
    symbol="BTCUSDT",
    asset_class="crypto",
    base_asset="BTC",
    quote_asset="USDT",
)


def fixture(name: str) -> object:
    return json.loads((FIX / name).read_text())


@pytest.fixture
async def gw(tmp_path: Path) -> AsyncIterator[EgressGateway]:
    db = AppDB.open(tmp_path / "app.db", DEFAULT_MIGRATIONS)

    async def no_sleep(_: float) -> None:
        return None

    g = EgressGateway(db, lambda: NetworkMode.SYNC, sleep=no_sleep)
    yield g
    await g.aclose()
    db.close()


def provider(gw: EgressGateway, now_ms: int = FAR_FUTURE) -> BinanceProvider:
    return BinanceProvider(gw, now_ms=lambda: now_ms)


async def collect(
    p: BinanceProvider, end: int = FAR_FUTURE, limit: int | None = None
) -> list[BarPage]:
    return [pg async for pg in p.fetch_bars(BTC, "1h", START, end, page_limit=limit)]


@respx.mock
async def test_parse_klines(gw: EgressGateway) -> None:
    respx.get(f"{PRIMARY}/klines").respond(200, json=fixture("klines_page1.json"))
    pages = await collect(provider(gw), limit=3)
    t = pages[0].table
    assert t.schema == BAR_SCHEMA
    row = t.slice(0, 1).to_pylist()[0]
    assert int(row["ts"].timestamp() * 1000) == START
    assert (row["open"], row["high"], row["low"], row["close"]) == (
        35608.0,
        35673.14,
        35518.0,
        35551.19,
    )
    assert row["volume"] == 1252.57466
    assert row["turnover"] == 44608357.8092533
    assert row["trade_count"] == 32676
    assert row["vwap"] is None
    assert row["session"] == "na"
    assert pages[0].next_start_ms == P2_START
    q = respx.calls[0].request.url.params
    assert (q["symbol"], q["interval"], q["startTime"], q["limit"]) == (
        "BTCUSDT",
        "1h",
        str(START),
        "3",
    )


@respx.mock
async def test_limit_is_capped_at_1000(gw: EgressGateway) -> None:
    route = respx.get(f"{PRIMARY}/klines").respond(200, json=[])
    await collect(provider(gw), limit=50_000)
    await collect(provider(gw))
    assert [c.request.url.params["limit"] for c in route.calls] == ["1000", "1000"]


@respx.mock
async def test_drops_open_candle(gw: EgressGateway) -> None:
    respx.get(f"{PRIMARY}/klines").respond(200, json=fixture("klines_page1.json"))
    last_open = START + 2 * HOUR
    pages = await collect(provider(gw, now_ms=last_open + HOUR // 2), limit=3)
    assert pages[0].table.num_rows == 2
    assert pages[0].next_start_ms is None
    # exactly at the close the candle counts as finished
    pages = await collect(provider(gw, now_ms=last_open + HOUR), limit=3)
    assert pages[0].table.num_rows == 3


@respx.mock
@pytest.mark.parametrize(
    ("tf", "first", "second", "third"),
    [
        ("1M", "2026-01-01", "2026-02-01", "2026-03-01"),
        ("1W", "2025-12-29", "2026-01-05", "2026-01-12"),
    ],
)
async def test_live_klines_roll_over_at_calendar_boundaries(
    gw: EgressGateway,
    tf: str,
    first: str,
    second: str,
    third: str,
) -> None:
    previous, opened, ends = (
        int(datetime.fromisoformat(d).replace(tzinfo=UTC).timestamp() * 1000)
        for d in (first, second, third)
    )
    route = respx.get(f"{PRIMARY}/klines").respond(
        200,
        json=[
            [previous, "20", "28", "18", "26", "0", opened - 1],
            [opened, "26", "30", "25", "29", "0", ends - 1],
        ],
    )
    update = await provider(gw, now_ms=opened).live_candle(BTC, tf)
    assert update.closed_ts == previous
    assert update.price == 29
    assert update.candle is not None
    assert (update.candle.ts, update.candle.end_ts) == (opened, ends)
    assert (update.candle.open, update.candle.high, update.candle.low) == (26, 30, 25)
    assert route.calls[0].request.url.params["limit"] == "2"


@respx.mock
async def test_end_is_exclusive_and_clamped(gw: EgressGateway) -> None:
    route = respx.get(f"{PRIMARY}/klines").respond(200, json=[])
    await collect(provider(gw, now_ms=START + 10 * HOUR), end=FAR_FUTURE)
    assert route.calls[0].request.url.params["endTime"] == str(START + 9 * HOUR)  # inclusive open
    await collect(provider(gw), end=START + HOUR)
    assert route.calls[1].request.url.params["endTime"] == str(START + HOUR - 1)  # open time < end


@respx.mock
async def test_pagination_and_repeat_guard(gw: EgressGateway) -> None:
    p1, p2 = fixture("klines_page1.json"), fixture("klines_page2.json")
    route = respx.get(f"{PRIMARY}/klines").mock(
        side_effect=[
            httpx.Response(200, json=p1),
            httpx.Response(200, json=p2),
            httpx.Response(200, json=p2),
        ]
    )
    pages = await collect(provider(gw), limit=3)
    assert [pg.table.num_rows for pg in pages] == [3, 3]
    assert [c.request.url.params["startTime"] for c in route.calls] == [
        str(START),
        str(P2_START),
        str(P2_START + 3 * HOUR),
    ]


@respx.mock
async def test_stops_on_empty_page(gw: EgressGateway) -> None:
    respx.get(f"{PRIMARY}/klines").mock(
        side_effect=[
            httpx.Response(200, json=fixture("klines_page1.json")),
            httpx.Response(200, json=[]),
        ]
    )
    assert len(await collect(provider(gw), limit=3)) == 1


@respx.mock
async def test_odd_values_pass_through(gw: EgressGateway) -> None:
    odd = [[START, "10", "9", "11", "10", "-1", START + HOUR - 1, "0", 0, "0", "0", "0"]]
    respx.get(f"{PRIMARY}/klines").respond(200, json=odd)
    pages = await collect(provider(gw))
    row = pages[0].table.to_pylist()[0]
    assert (row["high"], row["low"], row["volume"]) == (9.0, 11.0, -1.0)


@pytest.mark.parametrize("status", [451, 403])
@respx.mock
async def test_fallback_host_and_sticky(gw: EgressGateway, status: int) -> None:
    primary = respx.get(f"{PRIMARY}/klines").respond(status)
    fallback = respx.get(f"{FALLBACK}/klines").respond(200, json=fixture("klines_page1.json"))
    p = provider(gw)
    assert len(await collect(p, limit=3)) == 1
    assert (primary.call_count, fallback.call_count) == (1, 2)  # page 2 start is past the data
    await collect(p, limit=3)
    assert primary.call_count == 1  # stays on the fallback


@pytest.mark.parametrize("status", [451, 403])
@respx.mock
async def test_refused_fallback_unpins_back_to_the_primary(gw: EgressGateway, status: int) -> None:
    """A transient primary outage pins the fallback; if the fallback refuses this user
    (e.g. a US user and api.binance.com), the next request tries the primary again."""
    primary_down = True

    def primary_side(request: httpx.Request) -> httpx.Response:
        if primary_down:
            raise httpx.ConnectError("down")
        return httpx.Response(200, json=fixture("klines_page1.json"))

    primary = respx.get(f"{PRIMARY}/klines").mock(side_effect=primary_side)
    fallback = respx.get(f"{FALLBACK}/klines").respond(status)
    p = provider(gw)
    with pytest.raises(ProviderError) as err:
        await collect(p, limit=3)
    assert err.value.code == "provider.rejected"
    assert fallback.call_count == 1
    primary_down = False  # the outage is over
    assert len(await collect(p, limit=3)) == 1
    assert fallback.call_count == 1  # back on the primary, not stuck on the refusing host
    assert primary.call_count >= 2


@respx.mock
async def test_fallback_on_connect_failure(gw: EgressGateway) -> None:
    respx.get(f"{PRIMARY}/klines").mock(side_effect=httpx.ConnectError("down"))
    respx.get(f"{FALLBACK}/klines").respond(200, json=fixture("klines_page1.json"))
    assert len(await collect(provider(gw), limit=3)) == 1


@respx.mock
async def test_ban_never_falls_back(gw: EgressGateway) -> None:
    respx.get(f"{PRIMARY}/klines").respond(418, headers={"Retry-After": "30"})
    other = respx.get(f"{FALLBACK}/klines").respond(200, json=[])
    with pytest.raises(ProviderError) as err:
        await collect(provider(gw))
    assert err.value.code == "provider.banned"
    assert other.call_count == 0


@respx.mock
async def test_weights_acquired_and_observed(gw: EgressGateway) -> None:
    respx.get(f"{PRIMARY}/klines").respond(200, json=[], headers={"X-MBX-USED-WEIGHT-1M": "123"})
    p = provider(gw)
    await collect(p)
    assert p.weights.used >= 123


@respx.mock
async def test_list_symbols_precision(gw: EgressGateway) -> None:
    respx.get(f"{PRIMARY}/exchangeInfo").respond(200, json=fixture("exchangeInfo_small.json"))
    refs = {r.provider_symbol: r for r in await provider(gw).list_symbols()}
    btc = refs["BTCUSDT"]
    assert btc.price_precision == 2
    assert (btc.base_asset, btc.quote_asset, btc.asset_class) == ("BTC", "USDT", "crypto")
    assert btc.provider == "binance"
    assert refs["ETHBTC"].price_precision == 5
    assert "BTCEUR" not in refs  # quote not in {USDT, USDC, BTC}


@respx.mock
async def test_list_symbols_only_trading(gw: EgressGateway) -> None:
    info = fixture("exchangeInfo_small.json")
    assert isinstance(info, dict)
    for s in info["symbols"]:
        if s["symbol"] == "LUNAUSDT":
            s["status"] = "BREAK"
    respx.get(f"{PRIMARY}/exchangeInfo").respond(200, json=info)
    refs = {r.provider_symbol for r in await provider(gw).list_symbols()}
    assert "LUNAUSDT" not in refs and "BTCUSDT" in refs


async def test_capabilities_and_corporate_actions(gw: EgressGateway) -> None:
    p = provider(gw)
    c = p.capabilities()
    assert (c.earliest, c.delay_ms, c.volume_scope, c.has_turnover) == (
        date(2017, 7, 14),
        0,
        "single_venue",
        True,
    )
    assert {"1m", "4h", "1D", "1M"} <= set(c.timeframes)
    assert await p.fetch_corporate_actions(BTC, date(2020, 1, 1), date(2021, 1, 1)) == []


def test_final_cutoff() -> None:
    assert final_cutoff(10 * HOUR, HOUR, 0) == 9 * HOUR  # open + tf <= now
    assert final_cutoff(10 * HOUR, HOUR, 1000) == 9 * HOUR - 1000


def test_pages_are_arrow_tables() -> None:
    assert isinstance(BarPage(BAR_SCHEMA.empty_table(), None).table, pa.Table)


async def test_weight_wait_aborts_when_going_offline(gw: EgressGateway) -> None:
    real = EgressGateway(gw._db, lambda: NetworkMode.SYNC)  # real sleep
    tracker = WeightTracker(1000, 0.8, sleep=real.sleep)
    await tracker.acquire(700)
    waiter = asyncio.ensure_future(tracker.acquire(200))  # past the ceiling: waits
    await asyncio.sleep(0.05)
    real.cancel_all()
    with pytest.raises(BlockedByNetworkMode):
        await asyncio.wait_for(waiter, 2)
    await real.aclose()


async def test_unsupported_timeframe(gw: EgressGateway) -> None:
    with pytest.raises(ProviderError) as err:
        await collect_tf(provider(gw), "3m")
    assert err.value.code == "provider.unsupported_timeframe"


async def collect_tf(p: BinanceProvider, tf: str) -> list[BarPage]:
    return [pg async for pg in p.fetch_bars(BTC, tf, START, FAR_FUTURE)]


# -- monthly bars ---------------------------------------------------------------------


def month_ms(y: int, m: int, d: int = 1) -> int:
    return int(datetime(y, m, d, tzinfo=UTC).timestamp() * 1000)


def test_month_bar_ends_at_the_next_january() -> None:
    assert bar_end_ms(month_ms(2023, 12), "1M") == month_ms(2024, 1)
    assert bar_end_ms(month_ms(2024, 2), "1M") == month_ms(2024, 3)  # a leap February


@respx.mock
async def test_month_pages_are_contiguous_across_years_without_the_open_month(
    gw: EgressGateway,
) -> None:
    opens = [month_ms(2023 + i // 12, i % 12 + 1) for i in range(24)]  # 2023-01 .. 2024-12
    asked: list[dict[str, str]] = []
    server = {"ignores_end": False}  # True: a server that sends the open month anyway

    def klines(request: httpx.Request) -> httpx.Response:
        q = dict(request.url.params)
        asked.append(q)
        start, end, limit = int(q["startTime"]), int(q["endTime"]), int(q["limit"])
        got = [o for o in opens if o >= start and (o <= end or server["ignores_end"])][:limit]
        return httpx.Response(
            200, json=[[o, "1", "2", "0.5", "1.5", "10", 0, "15", 3] for o in got]
        )

    respx.get(f"{PRIMARY}/klines").mock(side_effect=klines)
    now = month_ms(2024, 12, 20)  # December 2024 is still open
    for ignores_end in (False, True):
        server["ignores_end"] = ignores_end
        asked.clear()
        pages = [pg async for pg in provider(gw, now_ms=now).fetch_bars(
            BTC, "1M", month_ms(2023, 1), now, page_limit=5)]  # fmt: skip
        got = [int(t.value) for pg in pages for t in pg.table.column("ts")]
        assert got == opens[:23]  # every finished month once, in order, across the new year
        assert [pg.next_start_ms for pg in pages[:-1]] == [opens[i] for i in (5, 10, 15, 20)]
        assert pages[-1].next_start_ms is None
        assert all(int(q["endTime"]) < month_ms(2024, 12) for q in asked)
