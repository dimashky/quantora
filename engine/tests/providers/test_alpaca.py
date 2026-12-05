import asyncio
import json
from collections.abc import AsyncIterator
from datetime import UTC, date, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import httpx
import pytest
import respx

from quantora_engine.core.errors import ProviderError
from quantora_engine.core.secrets import SecretStore
from quantora_engine.data.providers.alpaca import AlpacaProvider
from quantora_engine.data.providers.base import BarPage
from quantora_engine.data.symbols import SymbolRef
from quantora_engine.net.gateway import BlockedByNetworkMode, EgressGateway, NetworkMode
from quantora_engine.store.sqlite import DEFAULT_MIGRATIONS, AppDB

FIX = Path(__file__).parent.parent / "fixtures" / "alpaca"
DATA = "https://data.alpaca.markets"
BARS = f"{DATA}/v2/stocks/AAPL/bars"
ACTIONS = f"{DATA}/v1/corporate-actions"
FAR_FUTURE = 4_000_000_000_000
KEY_ID = "PKTESTKEYID123456"
SECRET = "s3cr3t-value-do-not-leak-xyz"
NY = ZoneInfo("America/New_York")

AAPL = SymbolRef(
    provider="alpaca",
    provider_symbol="AAPL",
    symbol="AAPL",
    asset_class="equity",
    exchange="NASDAQ",
)


def ms(text: str) -> int:
    return int(datetime.fromisoformat(text).timestamp() * 1000)


START = ms("2024-07-01T00:00:00+00:00")


def fixture(name: str) -> object:
    return json.loads((FIX / name).read_text())


@pytest.fixture
def secrets() -> SecretStore:
    store = SecretStore()
    store.set("alpaca.key_id", KEY_ID)
    store.set("alpaca.secret_key", SECRET)
    return store


@pytest.fixture
async def gw(tmp_path: Path) -> AsyncIterator[EgressGateway]:
    db = AppDB.open(tmp_path / "app.db", DEFAULT_MIGRATIONS)

    async def no_sleep(_: float) -> None:
        return None

    g = EgressGateway(db, lambda: NetworkMode.SYNC, sleep=no_sleep)
    yield g
    await g.aclose()
    db.close()


def provider(gw: EgressGateway, secrets: SecretStore, now_ms: int = FAR_FUTURE) -> AlpacaProvider:
    return AlpacaProvider(gw, secrets, now_ms=lambda: now_ms)


async def collect(
    p: AlpacaProvider,
    tf: str = "30m",
    start: int = START,
    end: int = FAR_FUTURE,
    limit: int | None = None,
) -> list[BarPage]:
    return [pg async for pg in p.fetch_bars(AAPL, tf, start, end, page_limit=limit)]


@respx.mock
async def test_bars_mapping_and_pagination(gw: EgressGateway, secrets: SecretStore) -> None:
    route = respx.get(BARS).mock(
        side_effect=[
            httpx.Response(200, json=fixture("bars_30m_page1.json")),
            httpx.Response(200, json=fixture("bars_30m_page2.json")),
        ]
    )
    pages = await collect(provider(gw, secrets))
    assert [pg.table.num_rows for pg in pages] == [3, 2]
    assert pages[0].next_start_ms == ms("2024-07-01T14:30:00+00:00")
    assert pages[1].next_start_ms is None
    first = pages[0].table.to_pylist()[1]
    assert first["ts"] == datetime(2024, 7, 1, 13, 30, tzinfo=UTC)
    assert pages[0].table.column("ts").type.tz == "UTC"
    assert (first["open"], first["high"], first["low"], first["close"]) == (
        211.0,
        212.5,
        210.8,
        212.1,
    )
    assert first["volume"] == 884000.0
    assert first["trade_count"] == 5120
    assert first["vwap"] == 211.7
    assert first["turnover"] is None
    sent = route.calls[0].request
    q = sent.url.params
    assert (q["timeframe"], q["feed"], q["adjustment"], q["limit"]) == (
        "30Min",
        "sip",
        "raw",
        "10000",
    )
    assert q["start"] == "2024-07-01T00:00:00Z"
    assert "page_token" not in q
    assert route.calls[1].request.url.params["page_token"] == str(
        fixture("bars_30m_page1.json")["next_page_token"]  # type: ignore[index]
    )
    assert sent.headers["APCA-API-KEY-ID"] == KEY_ID
    assert sent.headers["APCA-API-SECRET-KEY"] == SECRET


@respx.mock
async def test_sessions_tagged_by_calendar(gw: EgressGateway, secrets: SecretStore) -> None:
    respx.get(BARS).mock(
        side_effect=[
            httpx.Response(200, json=fixture("bars_30m_page1.json")),
            httpx.Response(200, json=fixture("bars_30m_page2.json")),
        ]
    )
    pages = await collect(provider(gw, secrets))
    tags = [r["session"] for pg in pages for r in pg.table.to_pylist()]
    assert tags == ["pre", "regular", "regular", "regular", "post"]


@respx.mock
async def test_bar_outside_every_window_is_na_and_kept(
    gw: EgressGateway, secrets: SecretStore
) -> None:
    odd = {
        "bars": [{"t": "2024-07-01T02:00:00Z", "o": 5, "h": 4, "l": 6, "c": 5, "v": -1}],
        "next_page_token": None,
    }
    respx.get(BARS).respond(200, json=odd)
    row = (await collect(provider(gw, secrets)))[0].table.to_pylist()[0]
    assert row["session"] == "na"
    assert (row["high"], row["low"], row["volume"]) == (4.0, 6.0, -1.0)  # not fixed
    assert row["trade_count"] is None and row["vwap"] is None


@respx.mock
async def test_daily_keyed_session_date(gw: EgressGateway, secrets: SecretStore) -> None:
    route = respx.get(BARS).respond(200, json=fixture("bars_1d.json"))
    pages = await collect(provider(gw, secrets), tf="1D")
    rows = pages[0].table.to_pylist()
    assert route.calls[0].request.url.params["timeframe"] == "1Day"
    # 04:00Z in July (EDT) and 05:00Z in December (EST) are both midnight in New York.
    assert rows[0]["ts"].astimezone(NY) == datetime(2024, 7, 1, tzinfo=NY)
    assert rows[1]["ts"].astimezone(NY) == datetime(2024, 12, 2, tzinfo=NY)
    assert rows[1]["ts"] == datetime(2024, 12, 2, 5, tzinfo=UTC)
    assert {r["session"] for r in rows} == {"regular"}


@respx.mock
async def test_weekly_and_monthly_timeframes(gw: EgressGateway, secrets: SecretStore) -> None:
    route = respx.get(BARS).respond(200, json=fixture("bars_1w.json"))
    p = provider(gw, secrets)
    await collect(p, tf="1W")
    await collect(p, tf="1M")
    assert [c.request.url.params["timeframe"] for c in route.calls] == ["1Week", "1Month"]


@respx.mock
async def test_daily_finality_in_new_york_time(gw: EgressGateway, secrets: SecretStore) -> None:
    respx.get(BARS).respond(200, json=fixture("bars_1d.json"))
    # 2024-07-01 ends at NY midnight = 2024-07-02T04:00Z; final 15 minutes later.
    just_before = ms("2024-07-02T04:14:59+00:00")
    just_after = ms("2024-07-02T04:15:00+00:00")
    assert (
        sum(pg.table.num_rows for pg in await collect(provider(gw, secrets, just_before), tf="1D"))
        == 0
    )
    pages = await collect(provider(gw, secrets, just_after), tf="1D")
    assert sum(pg.table.num_rows for pg in pages) == 1


@respx.mock
async def test_weekly_and_monthly_finality(gw: EgressGateway, secrets: SecretStore) -> None:
    data = {
        "bars": [
            {"t": "2024-07-01T04:00:00Z", "o": 1, "h": 2, "l": 1, "c": 2, "v": 3},  # Mon wk
        ],
        "next_page_token": None,
    }
    respx.get(BARS).respond(200, json=data)
    week_end = ms("2024-07-08T04:00:00+00:00")
    gap = 15 * 60_000
    p = provider(gw, secrets, week_end + gap - 1)
    assert not await collect(p, tf="1W")
    assert await collect(provider(gw, secrets, week_end + gap), tf="1W")
    # The same bar is the first of July: its month ends 2024-08-01 00:00 NY.
    month_end = ms("2024-08-01T04:00:00+00:00")
    assert not await collect(provider(gw, secrets, month_end + gap - 1), tf="1M")
    assert await collect(provider(gw, secrets, month_end + gap), tf="1M")


@respx.mock
async def test_15min_delay(gw: EgressGateway, secrets: SecretStore) -> None:
    route = respx.get(BARS).mock(
        side_effect=[
            httpx.Response(200, json=fixture("bars_30m_page1.json")),
            httpx.Response(200, json=fixture("bars_30m_page2.json")),
        ]
    )
    now = ms("2024-07-01T14:20:00+00:00")
    pages = await collect(provider(gw, secrets, now))
    ts = [r["ts"] for pg in pages for r in pg.table.to_pylist()]
    # the 14:00 bar ends 14:30 > 14:05; the 13:30 bar ends 14:00 <= 14:05
    assert ts[-1] == datetime(2024, 7, 1, 13, 30, tzinfo=UTC)
    assert len(ts) == 2
    assert route.call_count == 1  # an unfinished bar ends the range: no further page
    # the request itself is clamped to the last finished open (14:05 - 30m = 13:35)
    assert route.calls[0].request.url.params["end"] == "2024-07-01T13:35:00Z"


@respx.mock
async def test_end_is_exclusive_and_clamped(gw: EgressGateway, secrets: SecretStore) -> None:
    route = respx.get(BARS).respond(200, json=fixture("bars_30m_page2.json"))
    end = ms("2024-07-01T20:00:00+00:00")
    pages = await collect(provider(gw, secrets), end=end)
    assert route.calls[0].request.url.params["end"] == "2024-07-01T19:59:59Z"
    assert [r["ts"].hour for r in pages[0].table.to_pylist()] == [19]  # 20:00 excluded


@respx.mock
async def test_nothing_requested_when_range_not_final(
    gw: EgressGateway, secrets: SecretStore
) -> None:
    route = respx.get(BARS).respond(200, json={"bars": [], "next_page_token": None})
    now = ms("2024-07-01T14:20:00+00:00")
    assert await collect(provider(gw, secrets, now), start=now - 1000) == []
    assert route.call_count == 0


@respx.mock
async def test_null_bars_and_page_limit(gw: EgressGateway, secrets: SecretStore) -> None:
    route = respx.get(BARS).respond(200, json={"bars": None, "next_page_token": None})
    p = provider(gw, secrets)
    assert await collect(p, limit=500) == []
    await collect(p, limit=50_000)
    await collect(p)
    assert [c.request.url.params["limit"] for c in route.calls] == ["500", "10000", "10000"]


@respx.mock
async def test_repeated_page_token_stops(gw: EgressGateway, secrets: SecretStore) -> None:
    page = fixture("bars_30m_page1.json")
    route = respx.get(BARS).respond(200, json=page)
    pages = await collect(provider(gw, secrets))
    assert len(pages) == 2 and route.call_count == 2  # the second page repeats: stop


@respx.mock
async def test_symbol_is_url_quoted(gw: EgressGateway, secrets: SecretStore) -> None:
    route = respx.get(url__regex=r".*/v2/stocks/.*/bars").respond(
        200, json={"bars": [], "next_page_token": None}
    )
    ref = AAPL.model_copy(update={"provider_symbol": "BRK/B"})
    _ = [pg async for pg in provider(gw, secrets).fetch_bars(ref, "30m", START, FAR_FUTURE)]
    assert route.calls[0].request.url.raw_path.startswith(b"/v2/stocks/BRK%2FB/bars")


async def test_missing_credentials(gw: EgressGateway) -> None:
    p = provider(gw, SecretStore())
    with pytest.raises(ProviderError) as err:
        await collect(p)
    assert err.value.code == "provider.missing_credentials"
    assert err.value.hint == "Add your Alpaca key in Data → Providers."
    with pytest.raises(ProviderError) as err2:
        await p.list_symbols()
    assert err2.value.code == "provider.missing_credentials"


async def test_missing_secret_half(gw: EgressGateway) -> None:
    store = SecretStore()
    store.set("alpaca.key_id", KEY_ID)
    with pytest.raises(ProviderError) as err:
        await collect(provider(gw, store))
    assert err.value.code == "provider.missing_credentials"


@respx.mock
async def test_credentials_read_on_every_request(gw: EgressGateway, secrets: SecretStore) -> None:
    route = respx.get(BARS).respond(200, json={"bars": [], "next_page_token": None})
    p = provider(gw, secrets)
    await collect(p)
    secrets.set("alpaca.key_id", "PKNEWKEY")
    await collect(p)
    assert [c.request.headers["APCA-API-KEY-ID"] for c in route.calls] == [KEY_ID, "PKNEWKEY"]


@pytest.mark.parametrize(
    ("key_type", "host"),
    [
        ("paper", "paper-api.alpaca.markets"),
        ("live", "api.alpaca.markets"),
        (None, "paper-api.alpaca.markets"),
    ],
)
@respx.mock
async def test_assets_host_by_key_type(
    gw: EgressGateway, secrets: SecretStore, key_type: str | None, host: str
) -> None:
    if key_type:
        secrets.set("alpaca.key_type", key_type)
    route = respx.get(f"https://{host}/v2/assets").respond(200, json=fixture("assets_small.json"))
    refs = {r.provider_symbol: r for r in await provider(gw, secrets).list_symbols()}
    q = route.calls[0].request.url.params
    assert (q["status"], q["asset_class"]) == ("active", "us_equity")
    assert route.calls[0].request.headers["APCA-API-KEY-ID"] == KEY_ID
    aapl = refs["AAPL"]
    assert (aapl.provider, aapl.exchange, aapl.name) == (
        "alpaca",
        "NASDAQ",
        "Apple Inc. Common Stock",
    )
    assert (aapl.asset_class, aapl.currency, aapl.tz, aapl.status) == (
        "equity",
        "USD",
        "America/New_York",
        "active",
    )
    assert refs["OLDCO"].status == "delisted"
    assert refs["BRK.B"].symbol == "BRK.B"


@respx.mock
async def test_split_ratio(gw: EgressGateway, secrets: SecretStore) -> None:
    route = respx.get(ACTIONS).mock(
        side_effect=[
            httpx.Response(200, json=fixture("splits_page1.json")),
            httpx.Response(200, json=fixture("splits_page2.json")),
        ]
    )
    actions = await provider(gw, secrets).fetch_corporate_actions(
        AAPL, date(2019, 1, 1), date(2024, 12, 31)
    )
    assert [(a.ex_date, a.kind, a.ratio, a.cash) for a in actions] == [
        (date(2019, 3, 1), "split", 0.125, None),  # reverse 1-for-8
        (date(2021, 7, 20), "split", 4.0, None),
        (date(2024, 6, 10), "split", 10.0, None),
    ]
    q = route.calls[0].request.url.params
    assert q["symbols"] == "AAPL"
    assert q["types"] == "forward_split,reverse_split"
    assert (q["start"], q["end"]) == ("2019-01-01", "2024-12-31")
    assert route.calls[1].request.url.params["page_token"] == "Q0F8MQ=="


@pytest.mark.parametrize("status", [403, 404])
@respx.mock
async def test_splits_unavailable(gw: EgressGateway, secrets: SecretStore, status: int) -> None:
    respx.get(ACTIONS).respond(status)
    with pytest.raises(ProviderError) as err:
        await provider(gw, secrets).fetch_corporate_actions(
            AAPL, date(2020, 1, 1), date(2021, 1, 1)
        )
    assert err.value.code == "provider.splits_unavailable"


@respx.mock
async def test_unauthorized_is_not_splits_unavailable(
    gw: EgressGateway, secrets: SecretStore
) -> None:
    respx.get(ACTIONS).respond(401)
    with pytest.raises(ProviderError) as err:
        await provider(gw, secrets).fetch_corporate_actions(
            AAPL, date(2020, 1, 1), date(2021, 1, 1)
        )
    assert err.value.code == "provider.invalid_credentials"


@respx.mock
async def test_bad_response(gw: EgressGateway, secrets: SecretStore) -> None:
    respx.get(BARS).respond(200, json={"bars": [{"t": "garbage"}], "next_page_token": None})
    with pytest.raises(ProviderError) as err:
        await collect(provider(gw, secrets))
    assert err.value.code == "provider.bad_response"


def test_capabilities(gw: EgressGateway, secrets: SecretStore) -> None:
    c = provider(gw, secrets).capabilities()
    assert c.timeframes == ("1m", "5m", "15m", "30m", "1D", "1W", "1M")
    assert (c.earliest, c.delay_ms, c.volume_scope, c.has_turnover) == (
        date(2016, 1, 1),
        900_000,
        "consolidated",
        False,
    )
    assert "equity" in c.asset_classes and "crypto" not in c.asset_classes


async def test_rate_limit_wait_aborts_when_going_offline(
    gw: EgressGateway, secrets: SecretStore
) -> None:
    real = EgressGateway(gw._db, lambda: NetworkMode.SYNC)  # real sleep
    p = AlpacaProvider(real, secrets, now_ms=lambda: FAR_FUTURE)
    await p.bucket.acquire(180)  # drain
    waiter = asyncio.ensure_future(p.list_symbols())  # must wait for a token
    await asyncio.sleep(0.05)
    real.cancel_all()
    with pytest.raises(BlockedByNetworkMode):
        await asyncio.wait_for(waiter, 2)
    await real.aclose()


@respx.mock
async def test_secrets_never_reach_audit_or_exceptions(
    gw: EgressGateway, secrets: SecretStore
) -> None:
    respx.get(BARS).respond(401, text=f"bad key {KEY_ID} {SECRET}")
    respx.get(ACTIONS).respond(500, text=SECRET)
    respx.get("https://paper-api.alpaca.markets/v2/assets").respond(422, text=KEY_ID)
    p = provider(gw, secrets)
    errors: list[ProviderError] = []
    for call in (
        collect(p),
        p.fetch_corporate_actions(AAPL, date(2020, 1, 1), date(2021, 1, 1)),
        p.list_symbols(),
    ):
        with pytest.raises(ProviderError) as err:
            await call
        errors.append(err.value)
    rendered = " ".join(f"{e.code} {e.message} {e.hint} {e!r} {e}" for e in errors)
    audit = json.dumps([dict(r) for r in gw._db.execute("SELECT * FROM audit_log")])
    assert "egress" in audit  # the requests were audited
    for secret in (KEY_ID, SECRET):
        assert secret not in rendered
        assert secret not in audit


@pytest.mark.parametrize("tf", ["1h", "4h", "3m"])
async def test_unsupported_timeframe(gw: EgressGateway, secrets: SecretStore, tf: str) -> None:
    with pytest.raises(ProviderError) as err:
        await collect(provider(gw, secrets), tf=tf)
    assert err.value.code == "provider.unsupported_timeframe"


def test_recorder_does_not_read_environment() -> None:
    source = (FIX.parent / "record_alpaca.py").read_text()
    assert "os.environ" not in source and "getenv" not in source and "sys.argv" not in source
    assert "getpass.getpass" in source
