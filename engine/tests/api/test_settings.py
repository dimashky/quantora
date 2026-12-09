import asyncio
import json
import time
from typing import Any

import pytest
from fastapi.testclient import TestClient

from quantora_engine.context import EngineContext
from quantora_engine.core.paths import DataPaths
from quantora_engine.core.secrets import SecretStore
from quantora_engine.core.settings import Settings, SettingsPatch

DEFAULTS = {
    "theme": "dark",
    "updown": "standard",
    "display_tz": "exchange",
    "default_tf": "1D",
    "sessions": "regular",
    "profile_override": None,
    "network_mode": "offline",
    "audit_retention_days": 180,
    "refresh_on_launch": False,
    "onboarded": False,
    "llm_backend": "api_key",
    "llm_models": {
        "api_key": {"light": "", "reasoning": ""},
        "chatgpt": {"light": "", "reasoning": ""},
    },
    "llm_prices": {"as_of": "", "models": {}},
    "budget": {
        "month_usd": 20.0,
        "day_usd": 2.0,
        "run_usd": 0.5,
        "call_usd": 0.1,
        "chatgpt_day_requests": 200,
        "chatgpt_day_tokens": 2000000,
    },
    "llm_confirm_each_run": True,
    "llm_max_input_chars": 60000,
}


def test_settings_defaults_and_put(client: TestClient, auth: dict[str, str]) -> None:
    r = client.get("/settings", headers=auth)
    assert r.status_code == 200
    assert r.json()["network_mode"] == "offline"
    assert r.json() == DEFAULTS

    r = client.put("/settings", json={"theme": "daylight"}, headers=auth)
    assert r.status_code == 200
    assert r.json() == {**DEFAULTS, "theme": "daylight"}

    r = client.get("/settings", headers=auth)
    assert r.json() == {**DEFAULTS, "theme": "daylight"}


def test_settings_require_token(client: TestClient) -> None:
    assert client.get("/settings").status_code == 401
    assert client.put("/settings", json={"theme": "daylight"}).status_code == 401


@pytest.mark.parametrize(
    "body",
    [
        {"colour": "blue"},  # unknown key
        {"theme": "pink"},  # not a theme
        {"theme": None},  # only profile_override may be null
        {"audit_retention_days": 0},
        {"network_mode": "online"},
        {"updown": "red_green"},  # legacy names are read from storage, never accepted
        {"sessions": "extended"},  # the values match /bars: regular|all
    ],
)
def test_put_rejects_invalid(
    client: TestClient, body: dict[str, Any], auth: dict[str, str]
) -> None:
    r = client.put("/settings", json=body, headers=auth)
    assert r.status_code == 422
    assert r.json()["code"] == "request.invalid"
    assert set(r.json()) == {"code", "message", "hint"}
    assert client.get("/settings", headers=auth).json() == DEFAULTS


def test_profile_override_set_and_cleared(client: TestClient, auth: dict[str, str]) -> None:
    r = client.put("/settings", json={"profile_override": "economy"}, headers=auth)
    assert r.json()["profile_override"] == "economy"
    r = client.put("/settings", json={"profile_override": None}, headers=auth)
    assert r.json()["profile_override"] is None


def test_settings_persist_across_restart(paths: DataPaths) -> None:
    ctx = EngineContext.create(paths, SecretStore())
    try:
        updated = ctx.update_settings(SettingsPatch(theme="daylight", audit_retention_days=30))
        assert updated.theme == "daylight"
    finally:
        ctx.close()

    ctx = EngineContext.create(paths, SecretStore())
    try:
        s = ctx.settings_cache
        assert s.theme == "daylight"
        assert s.audit_retention_days == 30
        assert s.network_mode == Settings().network_mode
    finally:
        ctx.close()


def test_close_is_idempotent(paths: DataPaths) -> None:
    ctx = EngineContext.create(paths, SecretStore())
    ctx.close()
    ctx.close()


def test_sessions_all_is_accepted_and_persisted(
    client: TestClient, auth: dict[str, str], ctx: EngineContext
) -> None:
    r = client.put("/settings", json={"sessions": "all"}, headers=auth)
    assert r.status_code == 200
    assert r.json()["sessions"] == "all"
    assert ctx.app_db.get_setting("sessions", None) == "all"
    assert client.get("/settings", headers=auth).json()["sessions"] == "all"


def _audit_rows(ctx: EngineContext) -> list[tuple[str, str, dict[str, Any]]]:
    rows = ctx.app_db.execute("SELECT kind, action, detail FROM audit_log ORDER BY id")
    return [(r["kind"], r["action"], json.loads(r["detail"])) for r in rows]


def test_settings_change_is_audited(
    client: TestClient, auth: dict[str, str], ctx: EngineContext
) -> None:
    body = {"theme": "daylight", "profile_override": "economy"}
    assert client.put("/settings", json=body, headers=auth).status_code == 200
    assert _audit_rows(ctx) == [("settings", "update", {"changes": body})]


@pytest.mark.parametrize("body", [{}, {"theme": "dark", "network_mode": "offline"}])
def test_noop_settings_put_is_not_audited(
    client: TestClient, auth: dict[str, str], ctx: EngineContext, body: dict[str, Any]
) -> None:
    assert client.put("/settings", json=body, headers=auth).status_code == 200
    assert _audit_rows(ctx) == []


def test_put_network_mode_persists_audits_and_notices(
    client: TestClient, auth: dict[str, str], ctx: EngineContext
) -> None:
    r = client.put("/settings/network-mode", json={"mode": "sync"}, headers=auth)
    assert r.status_code == 200
    assert r.json()["network_mode"] == "sync"
    assert client.get("/settings", headers=auth).json()["network_mode"] == "sync"
    audit = client.get("/audit?kind=settings", headers=auth).json()
    assert audit[0]["detail"] == {"changes": {"network_mode": "sync"}}
    assert client.put("/settings/network-mode", json={"mode": "x"}, headers=auth).status_code == 422
    assert client.put("/settings/network-mode", json={"mode": "sync"}).status_code == 401


def test_network_mode_routes_share_one_path(
    client: TestClient, auth: dict[str, str], ctx: EngineContext, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls: list[str] = []
    cancelled: list[bool] = []
    original = ctx.set_network_mode
    monkeypatch.setattr(ctx, "set_network_mode", lambda m: (calls.append(m), original(m))[1])
    monkeypatch.setattr(ctx.gateway, "cancel_all", lambda: cancelled.append(True))
    client.put("/settings", json={"network_mode": "sync", "theme": "daylight"}, headers=auth)
    client.put("/settings/network-mode", json={"mode": "offline"}, headers=auth)
    assert calls == ["sync", "offline"]
    assert cancelled == [True]
    assert ctx.settings_cache.theme == "daylight"
    client.put("/settings", json={"theme": "dark"}, headers=auth)
    assert calls == ["sync", "offline"]  # untouched when the patch has no network_mode


def test_set_network_mode_publishes_notice_only_on_change(ctx: EngineContext) -> None:
    published: list[tuple[str, dict[str, object]]] = []
    ctx.bus.publish = lambda t, d: published.append((t, d))  # type: ignore[method-assign]
    ctx.set_network_mode("sync")
    ctx.set_network_mode("sync")
    ctx.set_network_mode("offline")
    assert [(t, d["mode"]) for t, d in published] == [
        ("engine.notice", "sync"),
        ("engine.notice", "offline"),
    ]


def test_audit_endpoint_pages_filters_and_orders(
    client: TestClient, auth: dict[str, str], ctx: EngineContext
) -> None:
    for i in range(5):
        ctx.app_db.audit("egress", "request", "api.binance.com", {"n": i})
    ctx.app_db.audit("other", "x")
    r = client.get("/audit?kind=egress&limit=2&offset=1", headers=auth)
    assert r.status_code == 200
    body = r.json()
    assert [b["detail"]["n"] for b in body] == [3, 2]
    assert all(isinstance(b["ts"], int) and b["ts"] > 1_600_000_000_000 for b in body)
    assert len(client.get("/audit", headers=auth).json()) == 6
    assert client.get("/audit?kind=egress'%20OR%201=1", headers=auth).json() == []
    assert client.get("/audit?limit=0", headers=auth).status_code == 422
    assert client.get("/audit").status_code == 401


def test_network_mode_route_aborts_inflight_request_and_notifies(
    client: TestClient, auth: dict[str, str], ctx: EngineContext
) -> None:
    import httpx
    import respx

    from quantora_engine.net.gateway import BlockedByNetworkMode

    client.put("/settings/network-mode", json={"mode": "sync"}, headers=auth)
    loop = ctx._loop
    assert loop is not None
    sub = ctx.bus.subscribe()
    seen: list[bool] = []
    original = ctx.set_network_mode

    def spy(mode: Any) -> Any:
        seen.append(asyncio.get_running_loop() is loop)  # raises if called off the loop
        return original(mode)

    ctx.set_network_mode = spy  # type: ignore[method-assign]

    async def slow(_: httpx.Request) -> httpx.Response:
        await asyncio.sleep(10)
        return httpx.Response(200)

    with respx.mock:
        respx.get("https://api.binance.com/x").mock(side_effect=slow)
        fut = asyncio.run_coroutine_threadsafe(
            ctx.gateway.request("GET", "https://api.binance.com/x", provider="b"), loop
        )
        time.sleep(0.2)
        started = time.monotonic()
        r = client.put("/settings/network-mode", json={"mode": "offline"}, headers=auth)
        assert r.status_code == 200
        with pytest.raises(BlockedByNetworkMode):
            fut.result(timeout=0.5)
        assert time.monotonic() - started < 0.5
    assert seen == [True]
    event = asyncio.run_coroutine_threadsafe(asyncio.wait_for(sub.get(), 1), loop).result(2)
    assert event is not None
    assert event["type"] == "engine.notice"
    assert event["data"]["mode"] == "offline"


@pytest.mark.parametrize(
    ("stored", "expected"),
    [("green_red", "standard"), ("red_green", "colorblind"), ("colorblind", "colorblind")],
)
def test_legacy_updown_values_are_read_as_current_names(
    paths: DataPaths, stored: str, expected: str
) -> None:
    ctx = EngineContext.create(paths, SecretStore())
    try:
        ctx.app_db.set_settings({"updown": stored})
    finally:
        ctx.close()
    ctx = EngineContext.create(paths, SecretStore())
    try:
        assert ctx.settings_cache.updown == expected
    finally:
        ctx.close()


def test_put_updown_accepts_colorblind(client: TestClient, auth: dict[str, str]) -> None:
    r = client.put("/settings", json={"updown": "colorblind"}, headers=auth)
    assert r.status_code == 200
    assert r.json()["updown"] == "colorblind"


def test_llm_settings_roundtrip_and_validation(client: TestClient, auth: dict[str, str]) -> None:
    body = {
        "llm_models": {"api_key": {"light": "m-small", "reasoning": "m-big"}},
        "llm_prices": {
            "as_of": "2026-12-09",
            "models": {"m-small": {"input": 0.5, "cached_input": 0.05, "output": 2.0}},
        },
        "budget": {"month_usd": 5.0},
        "llm_confirm_each_run": False,
    }
    r = client.put("/settings", json=body, headers=auth)
    assert r.status_code == 200, r.text
    got = client.get("/settings", headers=auth).json()
    assert got["llm_models"]["api_key"]["reasoning"] == "m-big"
    assert got["llm_prices"]["models"]["m-small"]["output"] == 2.0
    assert got["budget"]["month_usd"] == 5.0 and got["budget"]["run_usd"] == 0.5
    assert got["llm_confirm_each_run"] is False
    for bad in (
        {"budget": {"month_usd": -1}},
        {"llm_backend": "other"},
        {"llm_max_input_chars": 10},
        {"llm_prices": {"models": {"m": {"input": -1, "cached_input": 0, "output": 0}}}},
        {"llm_models": None},
    ):
        assert client.put("/settings", json=bad, headers=auth).status_code == 422, bad
