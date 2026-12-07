"""The scanner endpoints: start a scan, list the runs, read one, list the features."""

import json
import socket
import time
from typing import Any

import pytest
from fastapi.testclient import TestClient

from quantora_engine.analysis.scan import FEATURES
from quantora_engine.context import EngineContext
from tests.api.seed import DAY, T0, add_instrument, seed_bars


def seed(ctx: EngineContext, n: int = 4, bars: int = 100) -> list[int]:
    ids = []
    for i in range(n):
        iid = add_instrument(ctx, f"S{i:03d}")
        seed_bars(ctx, iid, "1D", "alpaca", bars, step=DAY, t0=T0, base=50.0 + 5.0 * i)
        ids.append(iid)
    return ids


def scan_body(**over: Any) -> dict[str, Any]:
    return {
        "universe": {"kind": "all"},
        "tf": "1D",
        "adjust": "split",
        "sessions": "all",
        "conditions": [{"feature": "ret_5", "op": ">", "value": 0}],
        **over,
    }


def post(client: TestClient, auth: dict[str, str], payload: dict[str, Any]) -> Any:
    return client.post("/analysis/scan", json=payload, headers=auth)


def wait(client: TestClient, auth: dict[str, str], task_id: str) -> dict[str, Any]:
    for _ in range(400):
        t = client.get(f"/tasks/{task_id}", headers=auth).json()
        if t["state"] in ("completed", "failed", "cancelled", "interrupted"):
            return t  # type: ignore[no-any-return]
        time.sleep(0.05)
    raise AssertionError("task did not finish")


def run_scan(client: TestClient, auth: dict[str, str], **over: Any) -> dict[str, Any]:
    r = post(client, auth, scan_body(**over))
    assert r.status_code == 202, r.text
    task = wait(client, auth, r.json()["task_id"])
    assert task["state"] == "completed", task
    return task  # type: ignore[no-any-return]


def test_post_scan_requires_token_and_host(client: TestClient, auth: dict[str, str]) -> None:
    assert client.post("/analysis/scan", json=scan_body()).status_code == 401
    r = client.post("/analysis/scan", json=scan_body(), headers={**auth, "Host": "evil.com"})
    assert r.status_code == 403
    assert client.get("/analysis/scan/runs").status_code == 401
    assert client.get("/analysis/scan/runs/1").status_code == 401
    assert client.get("/analysis/scan/features").status_code == 401
    bad = {**auth, "Host": "evil.com"}
    assert client.get("/analysis/scan/runs", headers=bad).status_code == 403


def test_post_scan_error_shape(
    client: TestClient, auth: dict[str, str], ctx: EngineContext
) -> None:
    seed(ctx)

    def error(payload: dict[str, Any], status: int) -> dict[str, Any]:
        r = post(client, auth, payload)
        assert r.status_code == status, r.text
        j = r.json()
        assert set(j) == {"code", "message", "hint"}
        assert j["message"]
        return j  # type: ignore[no-any-return]

    j = error(scan_body(conditions=[{"feature": "nope", "op": ">", "value": 1}]), 422)
    assert j["code"] == "analysis.bad_params" and "nope" in j["message"]
    j = error(scan_body(conditions=[]), 422)
    assert j["code"] == "analysis.bad_params"
    five = [{"feature": "rsi", "op": ">", "value": i} for i in range(5)]
    assert "four" in error(scan_body(conditions=five), 422)["message"]
    assert (
        error(scan_body(conditions=[{"feature": "rsi", "op": "==", "value": 1}]), 422)["code"]
        == "request.invalid"
    )
    assert error(scan_body(universe={"kind": "watchlist", "id": 404}), 404)["code"] == (
        "watchlists.not_found"
    )
    assert error(scan_body(tf="1m"), 422)["code"] == "analysis.bad_params"  # no 1m bars
    corr = [{"feature": "corr_change", "op": ">=", "value": 0.3}]
    assert "benchmark" in error(scan_body(conditions=corr), 422)["message"]
    assert (
        error(scan_body(conditions=corr, benchmark_id=99_999), 404)["code"]
        == "instruments.not_found"
    )
    assert error({**scan_body(), "extra": 1}, 422)["code"] == "request.invalid"


def test_post_scan_says_whether_it_reused_the_active_scan(
    client: TestClient, auth: dict[str, str], ctx: EngineContext, monkeypatch: pytest.MonkeyPatch
) -> None:
    seed(ctx, 4)
    real = ctx.analysis.read_latest

    def slow(*a: Any, **kw: Any) -> Any:
        time.sleep(0.3)
        return real(*a, **kw)

    monkeypatch.setattr(ctx.analysis, "read_latest", slow)
    r = post(client, auth, scan_body())
    assert r.status_code == 202 and r.json()["reused"] is False and r.json()["resumed"] is False
    first = r.json()["task_id"]
    again = post(client, auth, scan_body())
    assert again.status_code == 202
    assert again.json() == {"task_id": first, "reused": True, "resumed": False}
    other = post(client, auth, scan_body(conditions=[{"feature": "rsi", "op": ">=", "value": 1}]))
    assert other.status_code == 409
    assert other.json()["code"] == "scan.busy"
    assert other.json()["message"] == "A scan is already running, so this one was not started."
    assert wait(client, auth, first)["state"] == "completed"


def test_get_scan_runs_and_run_detail(
    client: TestClient, auth: dict[str, str], ctx: EngineContext
) -> None:
    ids = seed(ctx, 4)
    short = add_instrument(ctx, "SHORT")
    seed_bars(ctx, short, "1D", "alpaca", 30, step=DAY)
    r = client.get("/analysis/scan/runs", headers=auth)
    assert r.status_code == 200 and r.json() == []
    assert client.get("/analysis/scan/runs/1", headers=auth).status_code == 404
    # a watchlist holding the short one as well, so something is skipped
    with ctx.app_db.tx() as conn:
        wid = conn.execute("INSERT INTO watchlists (name, sort) VALUES ('W', 0)").lastrowid
        conn.executemany(
            "INSERT INTO watchlist_items (watchlist_id, instrument_id, sort) VALUES (?, ?, ?)",
            [(wid, i, k) for k, i in enumerate([*ids, short])],
        )
    task = run_scan(client, auth, universe={"kind": "watchlist", "id": wid}, sort="rel_volume")
    result = task["result"]
    assert result["matched"] == 4 and result["scanned"] == 4 and result["skipped"] == 1
    listed = client.get("/analysis/scan/runs", headers=auth).json()
    assert len(listed) == 1
    row = listed[0]
    assert set(row) == {
        "id", "created_at", "status", "config", "matched", "scanned", "skipped_count",
        "definitions_version",
    }  # fmt: skip
    assert row["id"] == result["run_id"] and row["status"] == "completed"
    assert row["definitions_version"] == "2f" and row["skipped_count"] == 1
    assert row["config"]["sort"] == "rel_volume" and row["config"]["tf"] == "1D"
    detail = client.get(f"/analysis/scan/runs/{row['id']}", headers=auth).json()
    assert set(detail) == {"run", "hits", "skipped", "notes"}
    assert detail["run"] == row
    assert [h["symbol"] for h in detail["hits"]] == ["S000", "S001", "S002", "S003"]
    hit = detail["hits"][0]
    assert set(hit) == {"instrument_id", "symbol", "features", "caveats"}
    assert set(hit["features"]) == set(FEATURES)
    assert set(hit["caveats"]) == {
        "flagged_bars", "stale_bars", "provisional", "volume_scope", "last_ts",
    }  # fmt: skip
    assert hit["caveats"]["volume_scope"] == "consolidated"
    assert detail["skipped"] == [
        {
            "instrument_id": short,
            "symbol": "SHORT",
            "reason": "Only 30 1D bars; at least 60 are needed.",
        }
    ]
    assert any("not recommendations" in n for n in detail["notes"])
    missing = client.get("/analysis/scan/runs/9999", headers=auth)
    assert missing.status_code == 404 and missing.json()["code"] == "scan.not_found"


def test_scan_run_json_strict(client: TestClient, auth: dict[str, str], ctx: EngineContext) -> None:
    seed(ctx, 3)
    run_scan(client, auth)
    for path in ("/analysis/scan/runs", "/analysis/scan/runs/1", "/analysis/scan/features"):
        r = client.get(path, headers=auth)
        assert r.status_code == 200
        json.loads(r.text, parse_constant=lambda c: (_ for _ in ()).throw(ValueError(c)))
        assert "NaN" not in r.text and "Infinity" not in r.text
    hit = client.get("/analysis/scan/runs/1", headers=auth).json()["hits"][0]
    assert hit["features"]["corr_change"] is None  # undefined numbers are null


def test_scan_features_lists_registry(client: TestClient, auth: dict[str, str]) -> None:
    r = client.get("/analysis/scan/features", headers=auth)
    assert r.status_code == 200
    items = r.json()
    assert [i["id"] for i in items] == list(FEATURES)
    for i in items:
        assert set(i) == {"id", "label", "unit", "needs_volume", "description", "caveat"}
    by_id = {i["id"]: i for i in items}
    assert by_id["rel_volume"]["needs_volume"] is True and by_id["rsi"]["needs_volume"] is False
    assert {i["id"] for i in items if i["caveat"]} == {"flagged_bars", "stale_bars", "last_ts"}


def test_scan_makes_no_network_calls(
    client: TestClient,
    auth: dict[str, str],
    ctx: EngineContext,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seed(ctx, 3)
    ctx.set_network_mode("sync")  # the network would be allowed; a scan must still not use it
    calls: list[object] = []

    def refuse(*a: object, **k: object) -> None:
        calls.append(a)
        raise AssertionError("a scan must not touch the network")

    monkeypatch.setattr(socket.socket, "connect", refuse)
    monkeypatch.setattr(ctx.gateway, "request", refuse, raising=False)
    run_scan(client, auth)
    assert calls == []
    rows = ctx.app_db.execute("SELECT kind FROM audit_log WHERE kind LIKE 'egress%'")
    assert rows == []


def test_scan_hit_integers_stay_integers_and_scope_is_an_enum(
    client: TestClient, auth: dict[str, str], ctx: EngineContext
) -> None:
    seed(ctx, 3)
    run_scan(client, auth)
    raw = client.get("/analysis/scan/runs/1", headers=auth).text
    hit = json.loads(raw)["hits"][0]
    assert type(hit["features"]["breakout"]) is int
    assert type(hit["features"]["flagged_bars"]) is int
    assert type(hit["features"]["last_ts"]) is int and type(hit["caveats"]["last_ts"]) is int
    assert "e+" not in raw  # no 1.7e12
    schema = client.get("/openapi.json", headers=auth).json()["components"]["schemas"]
    assert set(schema["ScanCaveats"]["properties"]["volume_scope"]["enum"]) == {
        "single_venue", "consolidated", "unknown",
    }  # fmt: skip


def test_an_old_stored_run_still_loads_after_the_request_model_changes(
    client: TestClient, auth: dict[str, str], ctx: EngineContext
) -> None:
    seed(ctx, 3)
    run_scan(client, auth)
    row = ctx.scans.get_run(1)
    assert row is not None
    config = {**row.config, "a_field_removed_since": 1}  # a key today's request model lacks
    ctx.app_db.execute("UPDATE scan_runs SET config = ? WHERE id = 1", (json.dumps(config),))
    r = client.get("/analysis/scan/runs", headers=auth)
    assert r.status_code == 200 and r.json()[0]["config"]["tf"] == "1D"
    assert client.get("/analysis/scan/runs/1", headers=auth).status_code == 200
