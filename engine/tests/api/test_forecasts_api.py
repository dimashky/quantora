"""Forecast and evaluation routes."""

from __future__ import annotations

import time
from typing import Any

import pyarrow as pa
from fastapi.testclient import TestClient

from quantora_engine.context import EngineContext
from quantora_engine.data.bars import merge_bars
from tests.api.seed import add_instrument, seed_bars


def _wait(client: TestClient, auth: dict[str, str], task_id: str) -> dict[str, Any]:
    for _ in range(400):
        body = client.get(f"/tasks/{task_id}", headers=auth).json()
        if body["state"] in {"completed", "failed", "cancelled", "interrupted"}:
            return body  # type: ignore[no-any-return]
        time.sleep(0.02)
    raise AssertionError("task did not finish")


def _seed(ctx: EngineContext) -> tuple[int, list[int]]:
    iid = add_instrument(ctx, "BTCUSDT", "crypto")
    ts = seed_bars(ctx, iid, "1m", "binance", 8, step=60_000, session="na", scope="single_venue")
    return iid, ts


def _body(iid: int, **over: object) -> dict[str, object]:
    data: dict[str, object] = {
        "model_id": "baseline:last",
        "instrument_id": iid,
        "tf": "1m",
        "source": "binance",
        "adjust": "raw",
        "sessions": "all",
        "context_bars": 4,
        "horizon": 2,
        "samples": 1,
        "seed": 5,
        "backend": "cpu",
    }
    data.update(over)
    return data


def test_forecast_routes_round_trip(
    client: TestClient, auth: dict[str, str], ctx: EngineContext
) -> None:
    iid, ts = _seed(ctx)
    denied = client.post("/forecasts", json=_body(iid))
    assert denied.status_code == 401
    started = client.post("/forecasts", json=_body(iid, as_of=ts[3]), headers=auth)
    assert started.status_code == 202, started.text
    task = _wait(client, auth, started.json()["task_id"])
    assert task["state"] == "completed", task
    run_id = task["result"]["run_id"]
    listed = client.get("/forecasts", headers=auth)
    assert listed.status_code == 200
    assert listed.json()[0]["id"] == run_id
    assert listed.json()[0]["instrument_id"] == iid
    assert listed.json()[0]["tf"] == "1m"
    assert listed.json()[0]["source"] == "binance"
    assert "values" not in listed.json()[0]
    detail = client.get(f"/forecasts/{run_id}", headers=auth)
    assert detail.status_code == 200, detail.text
    body = detail.json()
    assert body["evidence"]["kind"] == "statistical_estimate"
    assert body["outcomes"][0]["pending"] is False
    first_close = body["outcomes"][0]["close"]
    future_ts = body["ts_future"][0]
    page = pa.table(
        {
            "ts": pa.array([future_ts], pa.int64()).cast(pa.timestamp("ms", tz="UTC")),
            "open": [first_close + 3],
            "high": [first_close + 4],
            "low": [first_close + 2],
            "close": [first_close + 3],
            "volume": [1000.0],
            "session": ["na"],
        }
    )
    merge_bars(ctx.market_db, iid, "1m", "binance", page)
    revised = client.get(f"/forecasts/{run_id}", headers=auth).json()
    assert revised["values"] == body["values"]
    assert revised["outcomes"][0]["close"] == first_close + 3
    ctx.forecasts.create_evaluation("keep-me", {"model_id": "baseline:last"})
    cleared = client.post("/forecasts/clear", headers=auth)
    assert cleared.status_code == 200, cleared.text
    assert cleared.json()["deleted"] == 1
    assert client.get("/forecasts", headers=auth).json() == []
    assert ctx.forecasts.get_evaluation("keep-me") is not None
    audit = ctx.app_db.execute(
        "SELECT action FROM audit_log WHERE kind = 'forecasts' AND action = 'clear'"
    )
    assert audit


def test_evaluation_route(client: TestClient, auth: dict[str, str], ctx: EngineContext) -> None:
    iid, _ts = _seed(ctx)
    started = client.post("/evaluations", json=_body(iid, model_id="baseline:ma"), headers=auth)
    assert started.status_code == 202, started.text
    task = _wait(client, auth, started.json()["task_id"])
    assert task["state"] == "completed", task
    evaluation_id = task["result"]["evaluation_id"]
    detail = client.get(f"/evaluations/{evaluation_id}", headers=auth)
    assert detail.status_code == 200, detail.text
    body = detail.json()
    assert body["small_sample"] is True
    assert body["metrics"]["step"] == 2
    assert body["metrics"]["calibration"]["calibrated"] is False
    assert body["forecast_ids"]
    assert body["metrics"]["window"]["capped"] is False
    assert body["config"]["window"]["bars"] == 8
    unnamed = client.post("/evaluations", json=_body(iid, source=None), headers=auth)
    assert unnamed.status_code == 422
    missing = client.get("/evaluations/missing", headers=auth)
    assert missing.status_code == 404


def test_list_evaluations_is_newest_first(
    client: TestClient, auth: dict[str, str], ctx: EngineContext
) -> None:
    denied = client.get("/evaluations")
    assert denied.status_code == 401
    ctx.forecasts.create_evaluation("older", {"model_id": "baseline:last"})
    ctx.forecasts.create_evaluation("newer", {"model_id": "baseline:drift"})
    listed = client.get("/evaluations", headers=auth)
    assert listed.status_code == 200, listed.text
    body = listed.json()
    assert [row["id"] for row in body] == ["newer", "older"]
    assert body[0]["forecast_ids"] == []
    assert "values" not in body[0]
