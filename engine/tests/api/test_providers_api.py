import json

import respx
from fastapi.testclient import TestClient
from httpx import Response

from quantora_engine.context import EngineContext

from .seed import add_instrument, seed_bars

KEY_ID, SECRET = "TESTKEYID123", "TESTSECRET456"
PING = "https://data-api.binance.vision/api/v3/ping"
CLOCK_PAPER = "https://paper-api.alpaca.markets/v2/clock"
CLOCK_LIVE = "https://api.alpaca.markets/v2/clock"


def _sync(client: TestClient, auth: dict[str, str]) -> None:
    assert client.put("/settings", json={"network_mode": "sync"}, headers=auth).status_code == 200


def _by_id(client: TestClient, auth: dict[str, str]) -> dict[str, dict[str, object]]:
    r = client.get("/providers", headers=auth)
    assert r.status_code == 200
    return {p["id"]: p for p in r.json()}


def test_status_never_contains_secret_values(
    client: TestClient, auth: dict[str, str], ctx: EngineContext
) -> None:
    ctx.secrets.set("alpaca.key_id", KEY_ID)
    ctx.secrets.set("alpaca.secret_key", SECRET)
    ctx.secrets.set("alpaca.key_type", "live")
    r = client.get("/providers", headers=auth)
    text = json.dumps(r.json())
    assert KEY_ID not in text and SECRET not in text
    alpaca = _by_id(client, auth)["alpaca"]
    assert alpaca["needs_key"] is True
    assert alpaca["key_present"] is True
    assert alpaca["key_type"] == "live"
    assert alpaca["rate"]["kind"] == "token_bucket"
    assert alpaca["capabilities"]["earliest"] == "2016-01-01"


def test_binance_status_needs_no_key(client: TestClient, auth: dict[str, str]) -> None:
    b = _by_id(client, auth)["binance"]
    assert b["needs_key"] is False
    assert b["key_present"] is False
    assert b["key_type"] is None
    assert b["rate"]["kind"] == "weight" and b["rate"]["limit"] == 6000
    assert b["symbols"] == {"count": 0, "fetched_at_ms": None}
    assert b["last_error"] is None
    assert b["capabilities"]["has_turnover"] is True


def test_status_reports_symbols_and_last_error(
    client: TestClient, auth: dict[str, str], ctx: EngineContext
) -> None:
    def seed(conn: object) -> None:
        conn.execute(  # type: ignore[attr-defined]
            "INSERT INTO symbol_universe (provider, provider_symbol, symbol, fetched_at) "
            "VALUES ('binance', 'BTCUSDT', 'BTCUSDT', '2026-01-02 03:04:05+00'), "
            "('binance', 'ETHUSDT', 'ETHUSDT', '2026-01-02 03:04:05+00')"
        )
        conn.execute(  # type: ignore[attr-defined]
            "INSERT INTO coverage (instrument_id, timeframe, source, last_error, "
            "last_error_code, last_error_at) "
            "VALUES (1, '1m', 'binance', 'Binance said no.', 'provider.rejected', "
            "'2026-01-03 00:00:00+00'), "
            "(1, '5m', 'binance', 'Older failure.', 'provider.unavailable', "
            "'2026-01-02 00:00:00+00'), "
            "(1, '1h', 'binance', 'Legacy failure.', NULL, NULL)"
        )

    ctx.market_db.write(seed)
    b = _by_id(client, auth)["binance"]
    assert b["symbols"]["count"] == 2
    assert b["symbols"]["fetched_at_ms"] == 1_767_323_045_000
    # The newest recorded failure wins; the legacy row (no time) never beats a timed one.
    assert b["last_error"] == {
        "code": "provider.rejected",
        "message": "Binance said no.",
        "at_ms": 1_767_398_400_000,
    }
    assert _by_id(client, auth)["alpaca"]["last_error"] is None


def test_test_endpoint_ok_and_offline_refused(client: TestClient, auth: dict[str, str]) -> None:
    with respx.mock(assert_all_called=False) as m:
        route = m.get(PING).mock(return_value=Response(200, json={}))
        r = client.post("/providers/binance/test", headers=auth)
        assert r.status_code == 409
        assert r.json()["code"] == "network.blocked"
        assert r.json()["hint"]
        assert not route.called

        _sync(client, auth)
        r = client.post("/providers/binance/test", headers=auth)
        assert r.status_code == 200
        assert r.json()["ok"] is True and r.json()["latency_ms"] >= 0
        assert route.call_count == 1


def test_alpaca_test_uses_trading_host_for_key_type(
    client: TestClient, auth: dict[str, str], ctx: EngineContext
) -> None:
    ctx.secrets.set("alpaca.key_id", KEY_ID)
    ctx.secrets.set("alpaca.secret_key", SECRET)
    ctx.secrets.set("alpaca.key_type", "live")
    _sync(client, auth)
    with respx.mock(assert_all_called=False) as m:
        paper = m.get(CLOCK_PAPER).mock(return_value=Response(200, json={}))
        live = m.get(CLOCK_LIVE).mock(return_value=Response(200, json={"is_open": True}))
        r = client.post("/providers/alpaca/test", headers=auth)
    assert r.status_code == 200 and r.json()["ok"] is True
    assert live.called and not paper.called


def test_alpaca_test_missing_key(client: TestClient, auth: dict[str, str]) -> None:
    _sync(client, auth)
    with respx.mock(assert_all_called=False) as m:
        paper = m.get(CLOCK_PAPER).mock(return_value=Response(200, json={}))
        live = m.get(CLOCK_LIVE).mock(return_value=Response(200, json={}))
        r = client.post("/providers/alpaca/test", headers=auth)
        assert not paper.called and not live.called
    assert r.status_code == 409
    assert r.json()["code"] == "provider.missing_credentials"
    assert "Settings" in r.json()["hint"]


def test_key_type_is_none_without_a_key(
    client: TestClient, auth: dict[str, str], ctx: EngineContext
) -> None:
    assert _by_id(client, auth)["alpaca"]["key_type"] is None
    ctx.secrets.set("alpaca.key_type", "live")  # a type alone is not a key
    a = _by_id(client, auth)["alpaca"]
    assert a["key_present"] is False and a["key_type"] is None
    ctx.secrets.set("alpaca.key_id", KEY_ID)
    ctx.secrets.set("alpaca.secret_key", SECRET)
    assert _by_id(client, auth)["alpaca"]["key_type"] == "live"
    ctx.secrets.set("alpaca.key_type", "paper")
    assert _by_id(client, auth)["alpaca"]["key_type"] == "paper"


def test_alpaca_test_bad_key_does_not_echo_it(
    client: TestClient, auth: dict[str, str], ctx: EngineContext
) -> None:
    ctx.secrets.set("alpaca.key_id", KEY_ID)
    ctx.secrets.set("alpaca.secret_key", SECRET)
    _sync(client, auth)
    with respx.mock() as m:
        m.get(CLOCK_PAPER).mock(return_value=Response(401, text=f"bad {KEY_ID}"))
        r = client.post("/providers/alpaca/test", headers=auth)
    assert r.json()["code"] == "provider.invalid_credentials"
    assert KEY_ID not in r.text and SECRET not in r.text


def test_unknown_provider_404(client: TestClient, auth: dict[str, str]) -> None:
    r = client.post("/providers/nope/test", headers=auth)
    assert r.status_code == 404
    assert r.json()["code"] == "not_found"


def test_providers_require_token(client: TestClient) -> None:
    assert client.get("/providers").status_code == 401
    assert client.post("/providers/binance/test").status_code == 401


def test_legacy_error_without_code_or_time(
    client: TestClient, auth: dict[str, str], ctx: EngineContext
) -> None:
    ctx.market_db.write(
        lambda c: c.execute(
            "INSERT INTO coverage (instrument_id, timeframe, source, last_error) "
            "VALUES (1, '1h', 'binance', 'Legacy failure.')"
        )
    )
    assert _by_id(client, auth)["binance"]["last_error"] == {
        "code": "provider.sync_failed",
        "message": "Legacy failure.",
        "at_ms": None,
    }


def test_mark_error_records_code_and_time_and_success_clears_it(
    ctx: EngineContext,
) -> None:
    iid = add_instrument(ctx, "AAPL")
    seed_bars(ctx, iid, "1D", "alpaca", 3)
    ctx.coverage.mark_error(iid, "1D", "alpaca", "provider.rejected", "Nope.")
    with ctx.market_db.cursor() as cur:
        row = cur.execute(
            "SELECT last_error_code, last_error, last_error_at IS NOT NULL FROM coverage"
        ).fetchone()
    assert row == ("provider.rejected", "Nope.", True)
    ctx.coverage.mark_synced(iid, "1D", "alpaca")
    with ctx.market_db.cursor() as cur:
        row = cur.execute(
            "SELECT last_error_code, last_error, last_error_at FROM coverage"
        ).fetchone()
    assert row == (None, None, None)
