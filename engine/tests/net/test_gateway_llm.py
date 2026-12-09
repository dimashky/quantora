import asyncio
import json
from collections.abc import AsyncIterator

import httpx
import pytest
import respx

from quantora_engine.net.gateway import (
    BlockedByNetworkMode,
    EgressGateway,
    HostNotAllowed,
    LlmNeedsHybrid,
    NetworkMode,
)
from quantora_engine.store.sqlite import DEFAULT_MIGRATIONS, AppDB

URL = "https://api.openai.com/v1/responses"


class Mode:
    def __init__(self, mode: NetworkMode) -> None:
        self.mode = mode

    def __call__(self) -> NetworkMode:
        return self.mode


@pytest.fixture
def db(tmp_path_factory: pytest.TempPathFactory) -> AppDB:
    return AppDB.open(tmp_path_factory.mktemp("app") / "app.db", DEFAULT_MIGRATIONS)


@pytest.fixture
def mode() -> Mode:
    return Mode(NetworkMode.HYBRID)


@pytest.fixture
async def gw(db: AppDB, mode: Mode) -> AsyncIterator[EgressGateway]:
    async def no_sleep(_: float) -> None:
        return None

    g = EgressGateway(db, mode, frozenset({"api.binance.com"}), sleep=no_sleep)
    yield g
    await g.aclose()
    db.close()


def rows(db: AppDB, kind: str) -> list[dict[str, object]]:
    return [dict(r) for r in db.execute("SELECT * FROM audit_log WHERE kind = ?", (kind,))]


@respx.mock
async def test_hybrid_sends_body_and_audits_without_it(gw: EgressGateway, db: AppDB) -> None:
    route = respx.post(URL).respond(200, json={"ok": True})
    r = await gw.request_llm(
        "POST",
        URL,
        provider="openai",
        content=b'{"secret-prompt": 1}',
        headers={"Authorization": "Bearer sk-canary"},
    )
    assert r.status_code == 200
    assert route.calls[0].request.content == b'{"secret-prompt": 1}'
    blob = json.dumps(rows(db, "egress"))
    assert "secret-prompt" not in blob and "sk-canary" not in blob
    assert len(rows(db, "egress")) == 1


@respx.mock
async def test_sync_refuses_llm(gw: EgressGateway, mode: Mode, db: AppDB) -> None:
    mode.mode = NetworkMode.SYNC
    route = respx.post(URL).respond(200)
    with pytest.raises(LlmNeedsHybrid) as err:
        await gw.request_llm("POST", URL, provider="openai", content=b"{}")
    assert err.value.code == "network.llm_needs_hybrid"
    assert route.call_count == 0
    assert len(rows(db, "egress_blocked")) == 1


@respx.mock
async def test_offline_refuses_llm(gw: EgressGateway, mode: Mode) -> None:
    mode.mode = NetworkMode.OFFLINE
    route = respx.post(URL).respond(200)
    with pytest.raises(BlockedByNetworkMode):
        await gw.request_llm("POST", URL, provider="openai", content=b"{}")
    assert route.call_count == 0


@respx.mock
async def test_request_refuses_llm_host_in_every_mode(gw: EgressGateway) -> None:
    route = respx.get(URL).respond(200)
    with pytest.raises(HostNotAllowed):
        await gw.request("GET", URL, provider="x")
    assert route.call_count == 0


@pytest.mark.parametrize(
    "url",
    [
        "https://api.binance.com/api/v3/klines",  # a provider host is not an LLM host
        "http://api.openai.com/v1/responses",
        "https://api.openai.com.evil.test/v1",
        "https://api.openai.com@evil.test/v1",
        "https://api.openai.com:8443/v1",
    ],
)
@respx.mock
async def test_llm_hardening(gw: EgressGateway, url: str) -> None:
    with pytest.raises(HostNotAllowed):
        await gw.request_llm("POST", url, provider="openai", content=b"{}")
    assert len(respx.calls) == 0


@respx.mock
async def test_redirect_is_not_followed(gw: EgressGateway) -> None:
    respx.post(URL).respond(302, headers={"Location": "https://evil.test/x"})
    r = await gw.request_llm("POST", URL, provider="openai", content=b"{}")
    assert r.status_code == 302
    assert len(respx.calls) == 1


@respx.mock
async def test_cancel_all_aborts_in_flight(gw: EgressGateway) -> None:
    started = asyncio.Event()

    async def slow(request: httpx.Request) -> httpx.Response:
        started.set()
        await asyncio.sleep(30)
        return httpx.Response(200)

    respx.post(URL).mock(side_effect=slow)
    task = asyncio.ensure_future(gw.request_llm("POST", URL, provider="openai", content=b"{}"))
    await started.wait()
    gw.cancel_all()
    with pytest.raises(BlockedByNetworkMode):
        await task


@respx.mock
async def test_mode_change_during_backoff_refuses(gw: EgressGateway, mode: Mode, db: AppDB) -> None:
    async def to_sync(_: float) -> None:
        mode.mode = NetworkMode.SYNC

    gw._sleep = to_sync  # noqa: SLF001
    route = respx.post(URL).respond(500)
    with pytest.raises(LlmNeedsHybrid):
        await gw.request_llm("POST", URL, provider="openai", content=b"{}")
    assert route.call_count == 1
