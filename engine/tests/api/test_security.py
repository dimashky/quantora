from collections.abc import Callable

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from quantora_engine import __version__
from quantora_engine.context import EngineContext
from quantora_engine.core.errors import NotFound


def test_requires_token(client: TestClient, auth: dict[str, str], token: str) -> None:
    r = client.get("/health")
    assert r.status_code == 401
    assert r.json()["code"] == "security.unauthorized"

    r = client.get("/health", headers={"Authorization": "Bearer wrong-token"})
    assert r.status_code == 401

    r = client.get("/health", headers={"Authorization": token})  # no scheme
    assert r.status_code == 401

    r = client.get("/health", headers=auth)
    assert r.status_code == 200
    assert r.json() == {"status": "ok", "version": __version__}


def test_non_ascii_token_is_rejected_not_crashed(client: TestClient) -> None:
    r = client.get("/health", headers={"Authorization": "Bearer ✓".encode()})
    assert r.status_code == 401


@pytest.mark.parametrize(
    "host", ["evil.com", "localhost:48123", "127.0.0.1:1", "127.0.0.1", "127.0.0.1:481234"]
)
def test_rejects_foreign_host(client: TestClient, host: str, auth: dict[str, str]) -> None:
    r = client.get("/health", headers={**auth, "Host": host})
    assert r.status_code == 403
    assert r.json() == {
        "code": "security.bad_host",
        "message": r.json()["message"],
        "hint": r.json()["hint"],
    }
    assert r.json()["message"]


def test_host_checked_before_token(client: TestClient) -> None:
    r = client.get("/health", headers={"Host": "evil.com"})
    assert r.status_code == 403


def test_cors_allows_tauri_origins(client: TestClient) -> None:
    for origin in ("tauri://localhost", "http://tauri.localhost", "http://localhost:1420"):
        r = client.options(
            "/settings",
            headers={
                "Origin": origin,
                "Access-Control-Request-Method": "PUT",
                "Access-Control-Request-Headers": "authorization,content-type",
            },
        )
        assert r.status_code == 200, origin
        assert r.headers["access-control-allow-origin"] == origin


def test_cors_rejects_other_origins(client: TestClient, auth: dict[str, str]) -> None:
    r = client.options(
        "/settings",
        headers={"Origin": "http://evil.com", "Access-Control-Request-Method": "GET"},
    )
    assert "access-control-allow-origin" not in r.headers
    r = client.get("/health", headers={**auth, "Origin": "http://evil.com"})
    assert "access-control-allow-origin" not in r.headers


def test_unauthorized_response_carries_cors_headers(client: TestClient) -> None:
    r = client.get("/health", headers={"Origin": "tauri://localhost"})
    assert r.status_code == 401
    assert r.headers["access-control-allow-origin"] == "tauri://localhost"


def test_engine_error_becomes_its_status_and_shape(
    client: TestClient, auth: dict[str, str]
) -> None:
    app = client.app
    assert isinstance(app, FastAPI)

    def boom() -> None:
        raise NotFound("That instrument doesn't exist.", hint="Check the symbol.")

    app.add_api_route("/boom", boom)
    r = client.get("/boom", headers=auth)
    assert r.status_code == 404
    assert r.json() == {
        "code": "not_found",
        "message": "That instrument doesn't exist.",
        "hint": "Check the symbol.",
    }


def test_unknown_route_uses_error_shape(client: TestClient, auth: dict[str, str]) -> None:
    r = client.get("/nope", headers=auth)
    assert r.status_code == 404
    assert set(r.json()) == {"code", "message", "hint"}


@pytest.mark.parametrize("kind", ["sync", "async"])
def test_unexpected_error_uses_error_shape_and_cors(
    client: TestClient,
    auth: dict[str, str],
    ctx: EngineContext,
    kind: str,
    engine_log: Callable[[Callable[[], list[str]]], Callable[[], str]],
) -> None:
    app = client.app
    assert isinstance(app, FastAPI)
    secret = "SKleakedSECRET-13579"
    ctx.secrets.set("alpaca.secret_key", secret)
    read_log = engine_log(lambda: list(ctx.secrets.values()))

    def boom_sync() -> None:
        raise RuntimeError(f"internal detail {secret}")

    async def boom_async() -> None:
        raise RuntimeError(f"internal detail {secret}")

    app.add_api_route(f"/boom-{kind}", boom_sync if kind == "sync" else boom_async)
    r = client.get(f"/boom-{kind}", headers={**auth, "Origin": "tauri://localhost"})
    assert r.status_code == 500
    assert r.headers["content-type"] == "application/json"
    assert r.headers["access-control-allow-origin"] == "tauri://localhost"
    body = r.json()
    assert set(body) == {"code", "message", "hint"}
    assert body["code"] == "engine.internal"
    assert "internal detail" not in body["message"] and body["hint"]
    logs = read_log()
    assert "internal detail" in logs  # logged for diagnosis ...
    assert secret not in logs  # ... with secrets redacted
