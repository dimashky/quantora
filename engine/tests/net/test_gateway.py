import asyncio
import json
import logging
import time
from collections.abc import AsyncIterator, Callable

import httpx
import pytest
import respx

from quantora_engine.core.errors import ProviderError
from quantora_engine.net.gateway import (
    BlockedByNetworkMode,
    EgressGateway,
    EgressRefused,
    HostNotAllowed,
    NetworkMode,
)
from quantora_engine.store.sqlite import DEFAULT_MIGRATIONS, AppDB

BINANCE = "https://api.binance.com/api/v3/klines"


class Mode:
    def __init__(self, mode: NetworkMode) -> None:
        self.mode = mode

    def __call__(self) -> NetworkMode:
        return self.mode


@pytest.fixture
def db(tmp_path_factory: pytest.TempPathFactory) -> AppDB:
    d = AppDB.open(tmp_path_factory.mktemp("app") / "app.db", DEFAULT_MIGRATIONS)
    return d


@pytest.fixture
def mode() -> Mode:
    return Mode(NetworkMode.SYNC)


@pytest.fixture
def slept() -> list[float]:
    return []


@pytest.fixture
async def gw(db: AppDB, mode: Mode, slept: list[float]) -> AsyncIterator[EgressGateway]:
    async def fake_sleep(s: float) -> None:
        slept.append(s)

    g = EgressGateway(
        db, mode, frozenset({"api.binance.com", "data.alpaca.markets"}), sleep=fake_sleep
    )
    yield g
    await g.aclose()
    db.close()


def rows(db: AppDB, kind: str) -> list[dict[str, object]]:
    return [dict(r) for r in db.execute("SELECT * FROM audit_log WHERE kind = ?", (kind,))]


@respx.mock
async def test_offline_blocks_and_audits_nothing_sent(
    gw: EgressGateway, mode: Mode, db: AppDB
) -> None:
    mode.mode = NetworkMode.OFFLINE
    route = respx.get(BINANCE).respond(200)
    with pytest.raises(BlockedByNetworkMode) as err:
        await gw.request("GET", BINANCE, provider="binance")
    assert err.value.code == "network.blocked"
    assert isinstance(err.value, EgressRefused)
    assert route.call_count == 0
    assert len(respx.calls) == 0
    assert rows(db, "egress") == []
    assert len(rows(db, "egress_blocked")) == 1


@respx.mock
async def test_offline_beats_allowlist_and_host_not_allowed(gw: EgressGateway, mode: Mode) -> None:
    mode.mode = NetworkMode.OFFLINE
    with pytest.raises(BlockedByNetworkMode):
        await gw.request("GET", "https://example.com", provider="x")


@respx.mock
async def test_host_not_allowed(gw: EgressGateway, db: AppDB) -> None:
    route = respx.get("https://example.com/").respond(200)
    with pytest.raises(HostNotAllowed) as err:
        await gw.request("GET", "https://example.com", provider="x")
    assert err.value.code == "network.host_not_allowed"
    assert route.call_count == 0
    assert rows(db, "egress") == []
    assert len(rows(db, "egress_blocked")) == 1


@pytest.mark.parametrize(
    "url",
    [
        "http://api.binance.com/api/v3/klines",  # not https
        "https://api.binance.com.evil.test/x",  # suffix trick
        "https://evil.api.binance.com/x",  # subdomain
        "https://binance.com/x",
        "https://api.binance.com@evil.test/x",  # userinfo trick
        "https://api.binance.com:8443/x",  # odd port
        "ftp://api.binance.com/x",
    ],
)
@respx.mock
async def test_hardening_refuses(gw: EgressGateway, url: str) -> None:
    with pytest.raises(HostNotAllowed):
        await gw.request("GET", url, provider="x")
    assert len(respx.calls) == 0


@respx.mock
async def test_hybrid_behaves_like_sync(gw: EgressGateway, mode: Mode) -> None:
    mode.mode = NetworkMode.HYBRID
    respx.get(BINANCE).respond(200, json=[])
    assert (await gw.request("GET", BINANCE, provider="binance")).status_code == 200


@respx.mock
async def test_retry_429_then_ok(gw: EgressGateway, db: AppDB, slept: list[float]) -> None:
    route = respx.get(BINANCE).mock(
        side_effect=[
            httpx.Response(429, headers={"Retry-After": "0"}),
            httpx.Response(429, headers={"Retry-After": "0"}),
            httpx.Response(200, json={"ok": True}),
        ]
    )
    r = await gw.request("GET", BINANCE, provider="binance")
    assert r.status_code == 200
    assert route.call_count == 3
    got = rows(db, "egress")
    assert len(got) == 3
    statuses = [json.loads(str(g["detail"]))["status"] for g in got]
    assert statuses == [429, 429, 200]
    assert slept == [0.0, 0.0]


@respx.mock
async def test_5xx_backoff_is_exponential_with_jitter(
    gw: EgressGateway, slept: list[float]
) -> None:
    respx.get(BINANCE).respond(503)
    with pytest.raises(ProviderError) as err:
        await gw.request("GET", BINANCE, provider="binance")
    assert err.value.code == "provider.unavailable"
    assert len(respx.calls) == 5
    assert len(slept) == 4
    for n, delay in enumerate(slept):
        assert 0.5 * 2**n <= delay <= 0.5 * 2**n + 0.25


@respx.mock
async def test_connect_error_is_retried(gw: EgressGateway, db: AppDB) -> None:
    respx.get(BINANCE).mock(
        side_effect=[httpx.ConnectError("no route"), httpx.Response(200, json={})]
    )
    assert (await gw.request("GET", BINANCE, provider="binance")).status_code == 200
    got = [json.loads(str(g["detail"])) for g in rows(db, "egress")]
    assert [g["status"] for g in got] == [None, 200]
    assert got[0]["error"] == "ConnectError"


@respx.mock
async def test_client_errors_are_returned_not_retried(gw: EgressGateway) -> None:
    route = respx.get(BINANCE).respond(401)
    assert (await gw.request("GET", BINANCE, provider="binance")).status_code == 401
    assert route.call_count == 1


@respx.mock
async def test_418_no_retry(gw: EgressGateway) -> None:
    route = respx.get(BINANCE).respond(418, headers={"Retry-After": "120"})
    with pytest.raises(ProviderError) as err:
        await gw.request("GET", BINANCE, provider="binance")
    assert err.value.code == "provider.banned"
    assert route.call_count == 1


@respx.mock
async def test_retry_after_over_a_minute_raises_instead_of_sleeping(
    gw: EgressGateway, slept: list[float]
) -> None:
    route = respx.get(BINANCE).respond(429, headers={"Retry-After": "61"})
    with pytest.raises(ProviderError) as err:
        await gw.request("GET", BINANCE, provider="binance")
    assert err.value.code == "provider.rate_limited"
    assert "61" in (err.value.hint or "")
    assert route.call_count == 1
    assert slept == []


@respx.mock
async def test_retry_after_up_to_a_minute_is_honoured(
    gw: EgressGateway, slept: list[float]
) -> None:
    respx.get(BINANCE).mock(
        side_effect=[httpx.Response(429, headers={"Retry-After": "60"}), httpx.Response(200)]
    )
    await gw.request("GET", BINANCE, provider="binance")
    assert slept == [60.0]


@respx.mock
async def test_audit_has_no_query_values(gw: EgressGateway, db: AppDB, mode: Mode) -> None:
    respx.get(BINANCE).respond(200)
    await gw.request(
        "GET",
        BINANCE + "?apiKey=SECRET",
        provider="binance",
        params={"signature": "SECRET2"},
        headers={"APCA-API-KEY-ID": "SECRET3", "Authorization": "Bearer SECRET4"},
    )
    mode.mode = NetworkMode.OFFLINE
    with pytest.raises(BlockedByNetworkMode):
        await gw.request("GET", BINANCE + "?apiKey=SECRET", provider="binance")
    dump = json.dumps([dict(r) for r in db.execute("SELECT * FROM audit_log")])
    assert "SECRET" not in dump
    detail = json.loads(str(rows(db, "egress")[0]["detail"]))
    assert detail["path"] == "/api/v3/klines"
    assert detail["host"] == "api.binance.com"
    assert detail["provider"] == "binance"
    assert detail["method"] == "GET"
    assert isinstance(detail["ms"], int)


@respx.mock
async def test_redirects_are_not_followed(gw: EgressGateway) -> None:
    route = respx.get(BINANCE).respond(302, headers={"Location": "https://evil.test/steal"})
    evil = respx.get("https://evil.test/steal").respond(200)
    r = await gw.request("GET", BINANCE, provider="binance")
    assert r.status_code == 302
    assert route.call_count == 1
    assert evil.call_count == 0


@respx.mock
async def test_switch_offline_cancels_inflight(gw: EgressGateway, mode: Mode, db: AppDB) -> None:
    async def slow(_: httpx.Request) -> httpx.Response:
        await asyncio.sleep(10)
        return httpx.Response(200)

    respx.get(BINANCE).mock(side_effect=slow)
    pending = asyncio.ensure_future(gw.request("GET", BINANCE, provider="binance"))
    await asyncio.sleep(0.05)
    mode.mode = NetworkMode.OFFLINE
    started = time.monotonic()
    gw.cancel_all()
    with pytest.raises(BlockedByNetworkMode):
        await pending
    assert time.monotonic() - started < 0.5
    got = [json.loads(str(r["detail"])) for r in rows(db, "egress")]
    assert len(got) == 1
    assert got[0]["status"] is None
    assert got[0]["error"] == "cancelled"


@respx.mock
async def test_switch_offline_aborts_a_request_waiting_to_retry(db: AppDB, mode: Mode) -> None:
    g = EgressGateway(db, mode, frozenset({"api.binance.com"}))  # real sleep
    respx.get(BINANCE).respond(429, headers={"Retry-After": "30"})
    pending = asyncio.ensure_future(g.request("GET", BINANCE, provider="binance"))
    await asyncio.sleep(0.1)  # first attempt done, now sleeping 30 s
    mode.mode = NetworkMode.OFFLINE
    g.cancel_all()
    with pytest.raises(BlockedByNetworkMode):
        await asyncio.wait_for(pending, 0.5)
    assert len(respx.calls) == 1
    await g.aclose()


@respx.mock
async def test_caller_cancellation_still_propagates(gw: EgressGateway) -> None:
    async def slow(_: httpx.Request) -> httpx.Response:
        await asyncio.sleep(10)
        return httpx.Response(200)

    respx.get(BINANCE).mock(side_effect=slow)
    pending = asyncio.ensure_future(gw.request("GET", BINANCE, provider="binance"))
    await asyncio.sleep(0.05)
    pending.cancel()
    with pytest.raises(asyncio.CancelledError):
        await pending


async def test_client_is_lazy_shared_and_closed(gw: EgressGateway) -> None:
    assert gw._client is None
    with respx.mock:
        respx.get(BINANCE).respond(200)
        await gw.request("GET", BINANCE, provider="b")
        first = gw._client
        await gw.request("GET", BINANCE, provider="b")
        assert gw._client is first
    assert first is not None
    assert first.trust_env is False
    assert first.follow_redirects is False
    await gw.aclose()
    assert gw._client is None
    assert first.is_closed


async def test_going_offline_closes_idle_connections(gw: EgressGateway, mode: Mode) -> None:
    """Offline sends nothing and keeps no socket open: the keep-alive pool is dropped."""
    with respx.mock:
        respx.get(BINANCE).respond(200)
        await gw.request("GET", BINANCE, provider="b")
        first = gw._client
        assert first is not None
        mode.mode = NetworkMode.OFFLINE
        gw.go_offline()
        assert gw._client is None
        await asyncio.sleep(0)  # the close runs on the loop
        await asyncio.sleep(0)
        assert first.is_closed
        mode.mode = NetworkMode.SYNC
        await gw.request("GET", BINANCE, provider="b")
        assert gw._client is not None and gw._client is not first


@respx.mock
async def test_mode_recheck_between_attempts_is_audited_as_blocked(db: AppDB, mode: Mode) -> None:
    async def flip(_: float) -> None:
        mode.mode = NetworkMode.OFFLINE

    g = EgressGateway(db, mode, frozenset({"api.binance.com"}), sleep=flip)
    respx.get(BINANCE).respond(503)
    with pytest.raises(BlockedByNetworkMode):
        await g.request("GET", BINANCE, provider="binance")
    assert len(respx.calls) == 1
    assert len(rows(db, "egress")) == 1
    blocked = rows(db, "egress_blocked")
    assert len(blocked) == 1
    assert json.loads(str(blocked[0]["detail"]))["reason"] == "network.blocked"
    await g.aclose()


@respx.mock
async def test_5xx_with_long_retry_after_is_unavailable_not_rate_limited(
    gw: EgressGateway,
) -> None:
    respx.get(BINANCE).respond(503, headers={"Retry-After": "120"})
    with pytest.raises(ProviderError) as err:
        await gw.request("GET", BINANCE, provider="binance")
    assert err.value.code == "provider.unavailable"
    assert len(respx.calls) == 1


@pytest.mark.parametrize("url", ["https://", "http://[::1", "not a url", "https://exa mple.com/"])
@respx.mock
async def test_malformed_url_is_refused_and_audited(gw: EgressGateway, db: AppDB, url: str) -> None:
    with pytest.raises(HostNotAllowed):
        await gw.request("GET", url, provider="x")
    assert len(respx.calls) == 0
    assert len(rows(db, "egress_blocked")) == 1
    assert rows(db, "egress") == []


@respx.mock
async def test_request_urls_and_queries_stay_out_of_the_log(
    gw: EgressGateway,
    engine_log: Callable[[Callable[[], list[str]]], Callable[[], str]],
) -> None:
    read_log = engine_log(lambda: [])
    respx.get(BINANCE).respond(200, json=[])
    await gw.request(
        "GET", BINANCE, provider="binance", params={"symbol": "QUERYVALUE123", "limit": 5}
    )
    logging.getLogger("quantora_engine.t").info("marker")  # the log is live
    text = read_log()
    assert "marker" in text
    assert "QUERYVALUE123" not in text
    assert logging.getLogger("httpx").getEffectiveLevel() >= logging.WARNING
    assert logging.getLogger("httpcore").getEffectiveLevel() >= logging.WARNING
