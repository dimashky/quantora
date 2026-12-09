import json
from collections.abc import AsyncIterator

import httpx
import pytest
import respx

from quantora_engine.net.gateway import EgressGateway, NetworkMode
from quantora_engine.net.llm_transport import make_llm_client
from quantora_engine.store.sqlite import DEFAULT_MIGRATIONS, AppDB

URL = "https://api.openai.com/v1/responses"


@pytest.fixture
def db(tmp_path_factory: pytest.TempPathFactory) -> AppDB:
    return AppDB.open(tmp_path_factory.mktemp("app") / "app.db", DEFAULT_MIGRATIONS)


@pytest.fixture
async def gw(db: AppDB) -> AsyncIterator[EgressGateway]:
    g = EgressGateway(db, lambda: NetworkMode.HYBRID)
    yield g
    await g.aclose()
    db.close()


@respx.mock
async def test_headers_and_body_pass_through(gw: EgressGateway, db: AppDB) -> None:
    route = respx.post(URL).respond(200, json={"id": "r1"})
    async with make_llm_client(gw) as client:
        r = await client.post(
            URL, json={"input": "hi"}, headers={"Authorization": "Bearer sk-canary"}
        )
    assert r.json() == {"id": "r1"}
    sent = route.calls[0].request
    assert sent.headers["authorization"] == "Bearer sk-canary"
    assert json.loads(sent.content) == {"input": "hi"}
    audit = json.dumps([dict(x) for x in db.execute("SELECT * FROM audit_log")])
    assert "sk-canary" not in audit and "hi" not in json.loads(audit)[0]["detail"]


@respx.mock
async def test_gzip_body_is_decoded_once(gw: EgressGateway) -> None:
    import gzip

    payload = gzip.compress(b'{"ok": true}')
    respx.post(URL).respond(
        200,
        content=payload,
        headers={"Content-Encoding": "gzip", "Content-Type": "application/json"},
    )
    async with make_llm_client(gw) as client:
        assert (await client.post(URL, json={})).json() == {"ok": True}


@respx.mock
async def test_proxy_env_is_ignored(gw: EgressGateway, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("HTTPS_PROXY", "http://127.0.0.1:9")
    respx.post(URL).respond(200, json={})
    async with make_llm_client(gw) as client:
        assert (await client.post(URL, json={})).status_code == 200


@respx.mock
async def test_non_llm_host_is_refused(gw: EgressGateway) -> None:
    from quantora_engine.net.gateway import HostNotAllowed

    async with make_llm_client(gw) as client:
        with pytest.raises(HostNotAllowed):
            await client.post("https://example.com/x", json={})
    assert isinstance(client, httpx.AsyncClient)
    assert len(respx.calls) == 0
