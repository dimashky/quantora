import dataclasses
import io
import json
import threading
import time
from typing import Any

import pyarrow as pa
import pyarrow.ipc as ipc
import pytest
from fastapi.testclient import TestClient

from quantora_engine.analysis import chunks
from quantora_engine.analysis.evidence import from_schema_metadata
from quantora_engine.analysis.registry import REGISTRY
from quantora_engine.analysis.service import AnalysisService, CacheEvicted, Plan, PlanOutdated
from quantora_engine.api.routes import analysis as route
from quantora_engine.api.routes.bars import ARROW_MEDIA_TYPE
from quantora_engine.context import EngineContext
from quantora_engine.resources.profiles import PROFILES
from tests.api.seed import HOUR, T0, add_instrument, seed_bars

FAR = T0 + 10_000 * HOUR
SPECS = [{"id": "sma", "params": {"n": 3}}, {"id": "ema", "params": {"n": 3}}]


@pytest.fixture(autouse=True)
def _small_chunks(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(chunks, "CHUNK_BARS", 16)


@pytest.fixture
def aapl(ctx: EngineContext) -> int:
    iid = add_instrument(ctx, "AAPL")
    seed_bars(ctx, iid, "1h", "alpaca", 100, step=HOUR)
    return iid


def body(iid: int, **over: Any) -> dict[str, Any]:
    return {
        "instrument_id": iid,
        "tf": "1h",
        "start": T0,
        "end": FAR,
        "specs": SPECS,
        **over,
    }


def post(client: TestClient, auth: dict[str, str], payload: dict[str, Any]) -> Any:
    return client.post("/analysis/series", json=payload, headers=auth)


def table(r: Any) -> pa.Table:
    assert r.status_code == 200, r.text
    assert r.headers["content-type"] == ARROW_MEDIA_TYPE
    return ipc.open_stream(io.BytesIO(r.content)).read_all()


def wait_task(client: TestClient, auth: dict[str, str], task_id: str) -> dict[str, Any]:
    for _ in range(300):
        t = client.get(f"/tasks/{task_id}", headers=auth).json()
        if t["state"] in ("completed", "failed", "cancelled", "interrupted"):
            return t  # type: ignore[no-any-return]
        time.sleep(0.05)
    raise AssertionError("task did not finish")


def test_indicators_lists_all_with_bounds(client: TestClient, auth: dict[str, str]) -> None:
    r = client.get("/analysis/indicators", headers=auth)
    assert r.status_code == 200
    items = r.json()
    assert len(items) == len(REGISTRY) == 26
    assert {i["id"] for i in items} == set(REGISTRY)
    sma = next(i for i in items if i["id"] == "sma")
    assert sma["params"][0] == {
        "name": "n", "kind": "int", "default": 50, "min": 2, "max": 1000
    }  # fmt: skip


def test_indicators_endpoint_returns_cluster(client: TestClient, auth: dict[str, str]) -> None:
    items = client.get("/analysis/indicators", headers=auth).json()
    assert {i["id"]: i["cluster"] for i in items} == {i: d.cluster for i, d in REGISTRY.items()}
    assert next(i for i in items if i["id"] == "rsi")["cluster"] == "oscillator"


def test_series_returns_arrow_with_evidence_and_headers(
    client: TestClient, auth: dict[str, str], aapl: int
) -> None:
    r = post(client, auth, body(aapl))
    t = table(r)
    assert t.schema.names[0] == "ts" and t.schema.names[-1] == "flags"
    assert any(n.startswith("sma_3") for n in t.schema.names)
    assert t.num_rows == 100
    ev = from_schema_metadata(t.schema.metadata)
    assert ev.kind == "calculated" and ev.source == "alpaca"
    assert r.headers["x-evidence-kind"] == "calculated"
    assert r.headers["x-source"] == "alpaca"
    assert r.headers["x-volume-scope"] == "consolidated"
    assert r.headers["x-adjust"] == "split"
    assert r.headers["x-provisional"] == "false"


def test_series_requires_token_and_host(
    client: TestClient, auth: dict[str, str], aapl: int
) -> None:
    r = client.post("/analysis/series", json=body(aapl))
    assert r.status_code == 401
    r = client.post("/analysis/series", json=body(aapl), headers={**auth, "Host": "evil.com"})
    assert r.status_code == 403


def test_series_bad_params_error_shape(client: TestClient, auth: dict[str, str], aapl: int) -> None:
    r = post(client, auth, body(aapl, specs=[{"id": "sma", "params": {"n": 1}}]))
    assert r.status_code == 422
    j = r.json()
    assert set(j) == {"code", "message", "hint"}
    assert j["code"] == "analysis.bad_params"
    r = post(client, auth, body(aapl, specs=[{"id": "nope"}]))
    assert r.status_code == 422 and r.json()["code"] == "analysis.bad_params"


def test_series_unknown_instrument_and_no_dataset_404(
    client: TestClient, auth: dict[str, str], ctx: EngineContext, aapl: int
) -> None:
    assert post(client, auth, body(9999)).status_code == 404
    r = post(client, auth, body(aapl, tf="5m"))
    assert r.status_code == 404 and r.json()["code"] == "bars.no_data"
    r = post(client, auth, body(aapl, source="binance"))
    assert r.status_code == 404 and r.json()["code"] == "bars.no_data"


def test_series_window_too_large_422(
    client: TestClient, auth: dict[str, str], monkeypatch: pytest.MonkeyPatch, aapl: int
) -> None:
    monkeypatch.setattr("quantora_engine.analysis.service.MAX_WINDOW_BARS", 50)
    r = post(client, auth, body(aapl))
    assert r.status_code == 422
    assert r.json()["code"] == "analysis.window_too_large"


def test_series_202_when_over_ceiling_then_result_after_task(
    client: TestClient, auth: dict[str, str], monkeypatch: pytest.MonkeyPatch, aapl: int
) -> None:
    monkeypatch.setattr(route, "interactive_ceiling_rows", lambda _p: 0)
    r = post(client, auth, body(aapl))
    assert r.status_code == 202
    task_id = r.json()["task_id"]
    assert wait_task(client, auth, task_id)["state"] == "completed"
    after = post(client, auth, body(aapl))
    assert after.status_code == 200
    monkeypatch.setattr(route, "interactive_ceiling_rows", lambda _p: 10**9)
    client.post("/analysis/cache/clear", headers=auth)
    inline = post(client, auth, body(aapl))
    assert inline.status_code == 200
    assert after.content == inline.content


def _evict_middle_sma_chunk(ctx: EngineContext) -> None:
    def drop(conn: Any) -> None:
        conn.execute(
            "DELETE FROM ac.chunks WHERE spec_key LIKE 'sma%' AND chunk_start = "
            "(SELECT chunk_start FROM ac.chunks WHERE spec_key LIKE 'sma%' "
            "ORDER BY chunk_start OFFSET 2 LIMIT 1)"
        )

    ctx.market_db.cache_write(drop)


def test_series_one_evicted_rolling_chunk_is_served_inline(
    client: TestClient, auth: dict[str, str], ctx: EngineContext,
    monkeypatch: pytest.MonkeyPatch, aapl: int,
) -> None:  # fmt: skip
    first = post(client, auth, body(aapl))
    assert first.status_code == 200
    _evict_middle_sma_chunk(ctx)
    # The plan says every chunk after the hole is stale (a rolling spec's upper bound), but
    # one chunk of work is all it takes: the request must not become a task.
    monkeypatch.setattr(route, "interactive_ceiling_rows", lambda _p: 3 * chunks.CHUNK_BARS)
    again = post(client, auth, body(aapl))
    assert again.status_code == 200
    assert again.content == first.content
    assert ctx.queue.active("compute_analysis") == []


def test_series_large_cold_request_still_202_after_bounded_inline_work(
    client: TestClient, auth: dict[str, str], monkeypatch: pytest.MonkeyPatch, aapl: int
) -> None:
    monkeypatch.setattr(route, "interactive_ceiling_rows", lambda _p: 2 * chunks.CHUNK_BARS)
    r = post(client, auth, body(aapl))  # 7 chunks cold, 2 allowed inline
    assert r.status_code == 202
    assert wait_task(client, auth, r.json()["task_id"])["state"] == "completed"
    assert post(client, auth, body(aapl)).status_code == 200


def test_over_ceiling_repeat_returns_active_task_without_inline_work(
    client: TestClient, auth: dict[str, str], ctx: EngineContext,
    monkeypatch: pytest.MonkeyPatch, aapl: int,
) -> None:  # fmt: skip
    inline_budget = 2
    monkeypatch.setattr(route, "interactive_ceiling_rows", lambda _p: inline_budget * 16)
    gate = threading.Event()
    inline_calls: list[int] = []
    real = AnalysisService.execute

    def spy(self: AnalysisService, plan: Plan, *, max_chunks: int, **kw: Any) -> int:
        if max_chunks > inline_budget:  # the background task: hold it so it stays active
            gate.wait(10)
        else:
            inline_calls.append(max_chunks)
        return real(self, plan, max_chunks=max_chunks, **kw)

    monkeypatch.setattr(AnalysisService, "execute", spy)
    try:
        first = post(client, auth, body(aapl))
        assert first.status_code == 202
        assert inline_calls == [inline_budget]
        again = post(client, auth, body(aapl))
        assert again.status_code == 202
        assert again.json()["task_id"] == first.json()["task_id"]
        assert inline_calls == [inline_budget]  # the repeat did no inline work
    finally:
        gate.set()
    assert wait_task(client, auth, first.json()["task_id"])["state"] == "completed"


def test_series_provisional_while_history_floor_set(
    client: TestClient, auth: dict[str, str], ctx: EngineContext, aapl: int
) -> None:
    ctx.coverage.set_history_floor(aapl, "1h", "alpaca", T0 - 100 * HOUR)
    r = post(client, auth, body(aapl))
    t = table(r)
    assert r.headers["x-provisional"] == "true"
    assert from_schema_metadata(t.schema.metadata).provisional.active is True


def test_series_provisional_while_sync_active(
    client: TestClient, auth: dict[str, str], ctx: EngineContext, aapl: int, monkeypatch: Any
) -> None:
    class Rec:
        params = {"instrument_id": aapl, "tf": "1h"}

    monkeypatch.setattr(ctx.queue, "active", lambda _t: [Rec()])
    r = post(client, auth, body(aapl))
    assert table(r) and r.headers["x-provisional"] == "true"


def test_series_works_offline(
    client: TestClient, auth: dict[str, str], ctx: EngineContext, aapl: int
) -> None:
    assert ctx.settings_cache.network_mode == "offline"
    assert table(post(client, auth, body(aapl))).num_rows == 100


def test_series_planoutdated_retries(
    client: TestClient, auth: dict[str, str], monkeypatch: pytest.MonkeyPatch, aapl: int
) -> None:
    real = AnalysisService.execute
    calls = {"n": 0}

    def flaky(self: AnalysisService, plan: Plan, **kw: Any) -> int:
        calls["n"] += 1
        if calls["n"] == 1:
            raise PlanOutdated("a sync landed")
        return real(self, plan, **kw)

    monkeypatch.setattr(AnalysisService, "execute", flaky)
    assert table(post(client, auth, body(aapl))).num_rows == 100
    assert calls["n"] == 2


def test_series_planoutdated_gives_up_with_409(
    client: TestClient, auth: dict[str, str], monkeypatch: pytest.MonkeyPatch, aapl: int
) -> None:
    def always(self: AnalysisService, plan: Plan, **kw: Any) -> int:
        raise PlanOutdated("again")

    monkeypatch.setattr(AnalysisService, "execute", always)
    r = post(client, auth, body(aapl))
    assert r.status_code == 409 and r.json()["code"] == "analysis.data_changed"


def test_series_cache_eviction_gives_up_without_claiming_data_changed(
    client: TestClient, auth: dict[str, str], monkeypatch: pytest.MonkeyPatch, aapl: int
) -> None:
    def always(self: AnalysisService, plan: Plan, **kw: Any) -> int:
        raise CacheEvicted("gone from the cache")

    monkeypatch.setattr(AnalysisService, "execute", always)
    r = post(client, auth, body(aapl))
    j = r.json()
    assert r.status_code == 409 and j["code"] == "analysis.data_changed"
    assert "cache is too small" in j["message"] and "The data did not change" in j["message"]


def test_series_over_budget_is_immediate_422(
    client: TestClient, auth: dict[str, str], ctx: EngineContext,
    monkeypatch: pytest.MonkeyPatch, aapl: int,
) -> None:  # fmt: skip
    monkeypatch.setattr(route, "interactive_ceiling_rows", lambda _p: 0)
    ctx.rm.set_profile(dataclasses.replace(PROFILES["economy"], engine_budget_mb=1))
    r = post(client, auth, body(aapl))
    assert r.status_code == 422
    assert r.json()["code"] == "resources.over_budget"
    assert ctx.queue.active("compute_analysis") == []


def test_cache_clear_audited(client: TestClient, auth: dict[str, str], aapl: int) -> None:
    assert post(client, auth, body(aapl)).status_code == 200
    r = client.post("/analysis/cache/clear", headers=auth)
    assert r.status_code == 200
    assert r.json()["cleared_bytes"] > 0
    assert client.post("/analysis/cache/clear", headers=auth).json() == {"cleared_bytes": 0}
    entries = client.get("/audit", params={"kind": "settings"}, headers=auth).json()
    items = entries["items"] if isinstance(entries, dict) else entries
    hits = [e for e in items if e["action"] == "analysis_cache_clear"]
    assert len(hits) == 2
    assert all(e["detail"] is None for e in hits)


def test_cors_exposes_provisional(client: TestClient, auth: dict[str, str], aapl: int) -> None:
    r = client.post(
        "/analysis/series",
        json=body(aapl),
        headers={**auth, "Origin": "tauri://localhost"},
    )
    assert "X-Provisional" in r.headers["access-control-expose-headers"]


def test_api_lists_all_26_indicators_with_clusters(
    client: TestClient, auth: dict[str, str]
) -> None:
    items = client.get("/analysis/indicators", headers=auth).json()
    assert len(items) == 26
    want = {
        "trend_following": {"sma", "ema", "macd", "adx", "supertrend", "ichimoku", "swing"},
        "oscillator": {"rsi", "stoch", "willr", "roc", "cci", "stochrsi"},
        "volatility_band": {"bbands", "atr", "hv", "keltner"},
        "volume_flow": {
            "obv",
            "vwap",
            "relvol",
            "cmf",
            "mfi",
            "ad",
            "relvol_tod",
            "pv_flow",
            "breakout",
        },
    }
    got: dict[str, set[str]] = {}
    for i in items:
        got.setdefault(i["cluster"], set()).add(i["id"])
    assert got == want
    st = next(i for i in items if i["id"] == "supertrend")
    assert [(o["name"], o["kind"]) for o in st["outputs"]] == [
        ("value", "float"), ("direction", "float")
    ]  # fmt: skip
    assert "disp" not in {p["name"] for i in items if i["id"] == "ichimoku" for p in i["params"]}


def test_series_serves_new_indicators_over_http(
    client: TestClient, auth: dict[str, str], aapl: int
) -> None:
    new = ["stoch", "willr", "roc", "cci", "cmf", "mfi", "hv"]
    t = table(post(client, auth, body(aapl, specs=[{"id": i} for i in new])))
    assert t.num_rows == 100
    assert {n.split(".")[0].split("_")[0] for n in t.schema.names[1:-1]} == set(new)
    rest = ["adx", "supertrend", "keltner", "ad", "stochrsi", "ichimoku"]
    t = table(post(client, auth, body(aapl, specs=[{"id": i} for i in rest])))
    assert t.num_rows == 100
    assert {n.split(".")[0].split("_")[0] for n in t.schema.names[1:-1]} == set(rest)


def test_series_supertrend_direction_and_ad_restart_types_over_http(
    client: TestClient, auth: dict[str, str], ctx: EngineContext
) -> None:
    from quantora_engine.data.bars import merge_bars

    iid = add_instrument(ctx, "WAVE")
    closes = [100.0 + (i if i < 30 else 60 - i) for i in range(80)]  # up, then a long fall
    ts = [T0 + i * HOUR for i in range(80)]
    page = pa.table(
        {
            "ts": pa.array(ts, pa.int64()).cast(pa.timestamp("ms", tz="UTC")),
            "open": closes,
            "high": [c + 1 for c in closes],
            "low": [c - 1 for c in closes],
            "close": closes,
            "volume": [1000.0] * 80,
            "session": ["regular"] * 80,
        }
    )
    merge_bars(ctx.market_db, iid, "1h", "alpaca", page)
    ctx.coverage.upsert_from_bars(
        iid, "1h", "alpaca", volume_scope="consolidated", turnover_kind="none"
    )
    t = table(post(client, auth, body(iid, specs=[{"id": "supertrend"}, {"id": "ad"}])))
    direction = t.column("supertrend_10_3p0.direction").to_numpy(zero_copy_only=False)
    assert t.schema.field("supertrend_10_3p0.direction").type == pa.float64()
    assert -1.0 in direction and 1.0 in direction  # a float column keeps the sign
    assert t.schema.field("ad.restart").type == pa.uint8()


# --- /analysis/stats ------------------------------------------------------------------------


def stats_body(iid: int, **over: Any) -> dict[str, Any]:
    return {"instrument_id": iid, "tf": "1h", "start": T0, "end": FAR, "n": 5, **over}


def post_stats(client: TestClient, auth: dict[str, str], payload: dict[str, Any]) -> Any:
    return client.post("/analysis/stats", json=payload, headers=auth)


def test_post_stats_returns_shape_and_evidence(
    client: TestClient, auth: dict[str, str], aapl: int
) -> None:
    r = post_stats(client, auth, stats_body(aapl))
    assert r.status_code == 200, r.text
    d = r.json()
    assert d["returns"]["count"] == 99
    assert len(d["returns"]["histogram"]["edges"]) == 21
    assert set(d["returns"]["quantiles"]) == {"0.01", "0.05", "0.25", "0.5", "0.75", "0.95", "0.99"}
    assert d["volume_by_time"] is not None
    # each close equals the previous bar's high: equality is not a breakout
    assert d["breakouts"]["count_up"] == 0 and d["breakouts"]["count_down"] == 0
    ev = d["evidence"]
    assert ev["kind"] == "calculated" and ev["source"] == "alpaca"
    assert ev["volume_scope"] == "consolidated" and ev["adjust"] == "split"
    assert any("order-book" in n for n in ev["notes"])
    assert any("consolidated" in n for n in ev["notes"])


def test_post_stats_requires_token_and_host(
    client: TestClient, auth: dict[str, str], aapl: int
) -> None:
    assert client.post("/analysis/stats", json=stats_body(aapl)).status_code == 401
    r = client.post("/analysis/stats", json=stats_body(aapl), headers={**auth, "Host": "evil.com"})
    assert r.status_code == 403


def test_post_stats_error_shape_unknown_instrument(
    client: TestClient, auth: dict[str, str], aapl: int
) -> None:
    r = post_stats(client, auth, stats_body(99_999))
    assert r.status_code == 404
    assert set(r.json()) >= {"code", "message", "hint"}
    r = post_stats(client, auth, stats_body(aapl, source="binance"))
    assert r.status_code == 404 and r.json()["code"] == "bars.no_data"


def test_post_stats_over_window_cap_is_plain_error(
    client: TestClient, auth: dict[str, str], monkeypatch: pytest.MonkeyPatch, aapl: int
) -> None:
    monkeypatch.setattr("quantora_engine.analysis.service.MAX_WINDOW_BARS", 50)
    r = post_stats(client, auth, stats_body(aapl))
    assert r.status_code == 422
    assert r.json()["code"] == "analysis.window_too_large"
    assert set(r.json()) >= {"code", "message", "hint"}


def test_post_stats_bad_lookback_is_422(
    client: TestClient, auth: dict[str, str], aapl: int
) -> None:
    assert post_stats(client, auth, stats_body(aapl, n=1)).status_code == 422
    assert post_stats(client, auth, stats_body(aapl, n=1001)).status_code == 422


def _no_constants(name: str) -> Any:
    raise AssertionError(f"non-strict JSON constant {name}")


def test_post_stats_json_has_no_nan(
    client: TestClient, auth: dict[str, str], ctx: EngineContext
) -> None:
    # Constant prices: skew, kurtosis and the histogram are undefined and must be null.
    iid = add_instrument(ctx, "FLAT")
    seed_bars(ctx, iid, "1h", "alpaca", 40, step=HOUR, base=50.0)
    ctx.market_db.write(
        lambda con: con.execute(
            "UPDATE bars SET open = 50, high = 50, low = 50, close = 50 WHERE instrument_id = ?",
            [iid],
        )
    )
    r = post_stats(client, auth, stats_body(iid))
    assert r.status_code == 200, r.text
    d = json.loads(r.text, parse_constant=_no_constants)
    assert d["returns"]["skew"] is None and d["returns"]["excess_kurtosis"] is None
    assert d["returns"]["histogram"] is None
    # one bar: no returns at all
    one = add_instrument(ctx, "ONE")
    seed_bars(ctx, one, "1h", "alpaca", 1, step=HOUR)
    d = json.loads(post_stats(client, auth, stats_body(one)).text, parse_constant=_no_constants)
    assert d["returns"]["count"] == 0 and d["returns"]["mean"] is None


def test_stats_does_not_leak_lease(
    client: TestClient, auth: dict[str, str], ctx: EngineContext, aapl: int
) -> None:
    assert post_stats(client, auth, stats_body(aapl)).status_code == 200
    bad = stats_body(aapl, start=T0 + 10 * HOUR, end=T0)
    assert post_stats(client, auth, bad).status_code != 200
    snap = ctx.rm.snapshot()
    assert snap["used_mb"] == 0 and snap["active"] == []


def test_series_relvol_tod_rejected_on_crypto_1m_with_hint(
    client: TestClient, auth: dict[str, str], ctx: EngineContext
) -> None:
    iid = add_instrument(ctx, "BTCUSDT", asset_class="crypto")
    seed_bars(ctx, iid, "1m", "binance", 30, step=60_000)
    r = post(client, auth, body(iid, tf="1m", source="binance", specs=[{"id": "relvol_tod"}]))
    assert r.status_code == 422
    assert r.json()["code"] == "analysis.bad_params"
    assert "5m or higher on 24/7 markets" in r.json()["hint"]


# --- /analysis/levels -----------------------------------------------------------------------


def seed_zigzag(
    ctx: EngineContext, iid: int, n: int, *, flat: bool = False, tf: str = "1h", step: int = HOUR
) -> None:
    """Hourly bars whose closes swing between 100 and 110 every 4 bars (peaks and troughs
    repeat at the same prices, so pivots cluster into levels)."""
    import pyarrow as pa

    from quantora_engine.data.bars import merge_bars

    phase = [100.0, 102.5, 105.0, 107.5, 110.0, 107.5, 105.0, 102.5]
    closes = [50.0 if flat else phase[i % 8] for i in range(n)]
    page = pa.table(
        {
            "ts": pa.array([T0 + i * step for i in range(n)], pa.int64()).cast(
                pa.timestamp("ms", tz="UTC")
            ),
            "open": closes,
            "high": [c + 0.5 for c in closes],
            "low": [c - 0.5 for c in closes],
            "close": closes,
            "volume": [1000.0] * n,
            "session": ["regular"] * n,
        }
    )
    merge_bars(ctx.market_db, iid, tf, "alpaca", page)
    ctx.coverage.upsert_from_bars(iid, tf, "alpaca", volume_scope="consolidated",
                                  turnover_kind="none")  # fmt: skip


def levels_body(iid: int, **over: Any) -> dict[str, Any]:
    return {"instrument_id": iid, "tf": "1h", "start": T0, "end": FAR, "k": 2, **over}


def post_levels(client: TestClient, auth: dict[str, str], payload: dict[str, Any]) -> Any:
    return client.post("/analysis/levels", json=payload, headers=auth)


def test_post_levels_returns_levels_and_evidence(
    client: TestClient, auth: dict[str, str], ctx: EngineContext
) -> None:
    iid = add_instrument(ctx, "ZIG")
    seed_zigzag(ctx, iid, 80)
    r = post_levels(client, auth, levels_body(iid))
    assert r.status_code == 200, r.text
    d = r.json()
    assert d["definitions_version"] == "2d.1"
    assert {round(x["price"], 1) for x in d["levels"]} == {110.5, 99.5}
    assert d["pivots"]["highs"] >= 5 and d["pivots"]["lows"] >= 5
    assert set(d["levels"][0]) == {
        "price", "band_low", "band_high", "touches", "first_ts", "last_ts",
        "side", "tests", "held", "broke",
    }  # fmt: skip
    ev = d["evidence"]
    assert ev["kind"] == "calculated" and ev["source"] == "alpaca"
    assert any("not predictions" in n for n in ev["notes"])
    assert any("confirmed" in n for n in ev["notes"])


def test_post_levels_requires_token_and_host(
    client: TestClient, auth: dict[str, str], aapl: int
) -> None:
    assert client.post("/analysis/levels", json=levels_body(aapl)).status_code == 401
    r = client.post(
        "/analysis/levels", json=levels_body(aapl), headers={**auth, "Host": "evil.com"}
    )
    assert r.status_code == 403


def test_post_levels_error_shape_unknown_instrument(
    client: TestClient, auth: dict[str, str], aapl: int
) -> None:
    r = post_levels(client, auth, levels_body(99_999))
    assert r.status_code == 404
    assert set(r.json()) >= {"code", "message", "hint"}
    r = post_levels(client, auth, levels_body(aapl, source="binance"))
    assert r.status_code == 404 and r.json()["code"] == "bars.no_data"


def test_post_levels_over_window_cap_is_plain_error(
    client: TestClient, auth: dict[str, str], monkeypatch: pytest.MonkeyPatch, aapl: int
) -> None:
    monkeypatch.setattr("quantora_engine.analysis.service.MAX_WINDOW_BARS", 50)
    r = post_levels(client, auth, levels_body(aapl))
    assert r.status_code == 422
    assert r.json()["code"] == "analysis.window_too_large"
    assert set(r.json()) >= {"code", "message", "hint"}


def test_post_levels_bad_parameters_are_422(
    client: TestClient, auth: dict[str, str], aapl: int
) -> None:
    for over in ({"k": 1}, {"k": 51}, {"tolerance_atr": 0}, {"min_touches": 1}):
        assert post_levels(client, auth, levels_body(aapl, **over)).status_code == 422


def test_post_levels_json_has_no_nan(
    client: TestClient, auth: dict[str, str], ctx: EngineContext, aapl: int
) -> None:
    flat = add_instrument(ctx, "FLATL")
    seed_zigzag(ctx, flat, 60, flat=True)  # ATR is positive (wicks) but there are no pivots
    d = json.loads(post_levels(client, auth, levels_body(flat)).text, parse_constant=_no_constants)
    assert d["levels"] == [] and d["pivots"] == {"highs": 0, "lows": 0}
    # a rising series: pivots absent, still strict JSON with evidence
    d = json.loads(post_levels(client, auth, levels_body(aapl)).text, parse_constant=_no_constants)
    assert d["levels"] == [] and d["evidence"]["kind"] == "calculated"
    # fewer bars than 2k+1
    one = add_instrument(ctx, "ONEL")
    seed_bars(ctx, one, "1h", "alpaca", 3, step=HOUR)
    r = post_levels(client, auth, levels_body(one, k=5))
    d = json.loads(r.text, parse_constant=_no_constants)
    assert r.status_code == 200 and d["levels"] == []


def test_levels_does_not_leak_lease(
    client: TestClient, auth: dict[str, str], ctx: EngineContext, aapl: int
) -> None:
    assert post_levels(client, auth, levels_body(aapl)).status_code == 200
    bad = levels_body(aapl, start=T0 + 10 * HOUR, end=T0)
    assert post_levels(client, auth, bad).status_code != 200
    snap = ctx.rm.snapshot()
    assert snap["used_mb"] == 0 and snap["active"] == []


# --- /analysis/patterns ---------------------------------------------------------------------


def patterns_body(iid: int, **over: Any) -> dict[str, Any]:
    return {"instrument_id": iid, "tf": "1h", "start": T0, "end": FAR, "k": 2, **over}


def post_patterns(client: TestClient, auth: dict[str, str], payload: dict[str, Any]) -> Any:
    return client.post("/analysis/patterns", json=payload, headers=auth)


def test_post_patterns_returns_detections_history_and_evidence(
    client: TestClient, auth: dict[str, str], ctx: EngineContext
) -> None:
    iid = add_instrument(ctx, "PAT")
    seed_zigzag(ctx, iid, 120)
    r = post_patterns(client, auth, patterns_body(iid, kinds=["range", "double_top"]))
    assert r.status_code == 200, r.text
    d = json.loads(r.text, parse_constant=_no_constants)
    assert d["definitions_version"] == "2d.3"
    assert set(d) == {"detections", "history", "rules", "definitions_version", "evidence"}
    assert [h["kind"] for h in d["history"]] == ["double_top", "range"]
    assert set(d["rules"]) == {"double_top", "range"}
    assert set(d["history"][0]) == {
        "kind", "count", "classified", "followed", "opposed", "neither", "pending",
        "broke_other_way", "median_favourable_atr", "median_adverse_atr", "small_sample",
    }  # fmt: skip
    assert d["detections"], "the seeded zigzag is a range"
    first = d["detections"][0]
    assert set(first) == {
        "id", "kind", "start_ts", "end_ts", "confirmed_ts", "status", "direction", "points",
        "neckline", "outcome", "favourable_atr", "adverse_atr", "detail", "broke_other_way",
    }  # fmt: skip
    ev = d["evidence"]
    assert ev["kind"] == "calculated" and ev["source"] == "alpaca"
    assert any("not predictions" in n for n in ev["notes"])
    assert not any(" will " in n for n in ev["notes"])


def test_post_patterns_requires_token_and_host(
    client: TestClient, auth: dict[str, str], aapl: int
) -> None:
    assert client.post("/analysis/patterns", json=patterns_body(aapl)).status_code == 401
    r = client.post(
        "/analysis/patterns", json=patterns_body(aapl), headers={**auth, "Host": "evil.com"}
    )
    assert r.status_code == 403


def test_post_patterns_error_shape_unknown_instrument(
    client: TestClient, auth: dict[str, str], aapl: int
) -> None:
    r = post_patterns(client, auth, patterns_body(99_999))
    assert r.status_code == 404
    assert set(r.json()) >= {"code", "message", "hint"}
    r = post_patterns(client, auth, patterns_body(aapl, source="binance"))
    assert r.status_code == 404 and r.json()["code"] == "bars.no_data"


def test_post_patterns_over_window_cap_is_plain_error(
    client: TestClient, auth: dict[str, str], monkeypatch: pytest.MonkeyPatch, aapl: int
) -> None:
    monkeypatch.setattr("quantora_engine.analysis.service.MAX_WINDOW_BARS", 50)
    r = post_patterns(client, auth, patterns_body(aapl))
    assert r.status_code == 422
    assert r.json()["code"] == "analysis.window_too_large"
    assert set(r.json()) >= {"code", "message", "hint"}


def test_post_patterns_bad_parameters_are_422(
    client: TestClient, auth: dict[str, str], aapl: int
) -> None:
    for over in ({"k": 1}, {"horizon": 0}, {"kinds": ["triangle"]}, {"extra": 1}):
        assert post_patterns(client, auth, patterns_body(aapl, **over)).status_code == 422


def test_post_patterns_does_not_leak_lease(
    client: TestClient, auth: dict[str, str], ctx: EngineContext, aapl: int
) -> None:
    assert post_patterns(client, auth, patterns_body(aapl)).status_code == 200
    bad = patterns_body(aapl, start=T0 + 10 * HOUR, end=T0)
    assert post_patterns(client, auth, bad).status_code != 200
    snap = ctx.rm.snapshot()
    assert snap["used_mb"] == 0 and snap["active"] == []


# --- /analysis/mtf --------------------------------------------------------------------------


@pytest.fixture
def multi(ctx: EngineContext) -> int:
    from tests.api.seed import DAY

    iid = add_instrument(ctx, "MULTI")
    seed_bars(ctx, iid, "1D", "alpaca", 120, step=DAY)
    seed_bars(ctx, iid, "1h", "alpaca", 80, step=HOUR)
    seed_bars(ctx, iid, "5m", "alpaca", 30, step=300_000)  # too few bars for a trend
    return iid


def mtf_body(iid: int, **over: Any) -> dict[str, Any]:
    return {"instrument_id": iid, **over}


def post_mtf(client: TestClient, auth: dict[str, str], payload: dict[str, Any]) -> Any:
    return client.post("/analysis/mtf", json=payload, headers=auth)


def test_post_mtf_returns_each_timeframe_and_agreement(
    client: TestClient, auth: dict[str, str], multi: int
) -> None:
    r = post_mtf(client, auth, mtf_body(multi))
    assert r.status_code == 200, r.text
    d = r.json()
    assert [t["tf"] for t in d["timeframes"]] == ["1D", "1h", "5m"]
    by = {t["tf"]: t for t in d["timeframes"]}
    assert by["1D"]["trend"] == "up" and by["1D"]["bars_used"] == 120
    assert by["1h"]["trend"] == "up" and by["5m"]["trend"] is None
    assert by["5m"]["bars_used"] == 30 and by["1D"]["source"] == "alpaca"
    assert by["1D"]["rel_volume"] == 1.0
    assert d["omitted"] == []
    assert d["agreement"][0] == "1D and 1h trends agree: up"
    assert any("5m" in s and "too few" in s for s in d["agreement"])
    assert d["definitions_version"] == "2d.1"
    ev = d["evidence"]
    assert ev["kind"] == "calculated" and ev["adjust"] == "split"
    assert any("not predictions" in n for n in ev["notes"])


def test_mtf_omits_timeframes_without_dataset(
    client: TestClient, auth: dict[str, str], multi: int
) -> None:
    d = post_mtf(client, auth, mtf_body(multi, timeframes=["1D", "1W", "1D"])).json()
    assert [t["tf"] for t in d["timeframes"]] == ["1D"]
    assert d["omitted"] == [{"tf": "1W", "reason": "no data"}]
    assert d["agreement"] == ["Only 1D has enough data to state a trend: up"]


def test_mtf_single_timeframe_instrument_via_api(
    client: TestClient, auth: dict[str, str], aapl: int
) -> None:
    d = post_mtf(client, auth, mtf_body(aapl)).json()
    assert [t["tf"] for t in d["timeframes"]] == ["1h"]
    assert d["agreement"] == ["Only 1h has enough data to state a trend: up"]


def test_post_mtf_requires_token_and_host(
    client: TestClient, auth: dict[str, str], aapl: int
) -> None:
    assert client.post("/analysis/mtf", json=mtf_body(aapl)).status_code == 401
    r = client.post("/analysis/mtf", json=mtf_body(aapl), headers={**auth, "Host": "evil.com"})
    assert r.status_code == 403


def test_post_mtf_error_shape_unknown_instrument(
    client: TestClient, auth: dict[str, str], aapl: int
) -> None:
    r = post_mtf(client, auth, mtf_body(99_999))
    assert r.status_code == 404
    assert set(r.json()) >= {"code", "message", "hint"}
    r = post_mtf(client, auth, mtf_body(aapl, source="binance"))
    assert r.status_code == 404 and r.json()["code"] == "bars.no_data"
    assert post_mtf(client, auth, mtf_body(aapl, timeframes=["2h"])).status_code == 422


def test_post_mtf_json_has_no_nan(
    client: TestClient, auth: dict[str, str], ctx: EngineContext
) -> None:
    iid = add_instrument(ctx, "FLATM")
    seed_bars(ctx, iid, "1h", "alpaca", 120, step=HOUR, base=50.0)
    ctx.market_db.write(
        lambda con: con.execute(
            "UPDATE bars SET open = 50, high = 50, low = 50, close = 50 WHERE instrument_id = ?",
            [iid],
        )
    )
    r = post_mtf(client, auth, mtf_body(iid))
    assert r.status_code == 200, r.text
    d = json.loads(r.text, parse_constant=_no_constants)
    t = d["timeframes"][0]
    assert t["trend"] == "flat" and t["range_position"] is None
    short = add_instrument(ctx, "SHORTM")
    seed_bars(ctx, short, "1h", "alpaca", 3, step=HOUR)
    d = json.loads(post_mtf(client, auth, mtf_body(short)).text, parse_constant=_no_constants)
    assert d["timeframes"][0]["trend"] is None and d["timeframes"][0]["rsi"] is None


def test_mtf_never_returns_a_composite_direction(
    client: TestClient, auth: dict[str, str], multi: int
) -> None:
    d = post_mtf(client, auth, mtf_body(multi)).json()

    def keys(o: Any) -> set[str]:
        if isinstance(o, dict):
            return set(o) | {k for v in o.values() for k in keys(v)}
        if isinstance(o, list):
            return {k for v in o for k in keys(v)}
        return set()

    assert not {k for k in keys(d) if k in {"score", "direction", "bias", "signal"}}
    assert set(d) == {"timeframes", "omitted", "agreement", "definitions_version", "evidence"}
    assert not any("will" in s.lower().split() for s in d["agreement"])


def test_mtf_does_not_leak_lease(
    client: TestClient, auth: dict[str, str], ctx: EngineContext, multi: int
) -> None:
    assert post_mtf(client, auth, mtf_body(multi)).status_code == 200
    assert post_mtf(client, auth, mtf_body(99_999)).status_code == 404
    snap = ctx.rm.snapshot()
    assert snap["used_mb"] == 0 and snap["active"] == []


# --- levels and MTF together ----------------------------------------------------------------


def test_levels_and_mtf_on_seeded_dataset(
    client: TestClient, auth: dict[str, str], ctx: EngineContext
) -> None:
    from tests.api.seed import DAY

    iid = add_instrument(ctx, "BOTH")
    seed_zigzag(ctx, iid, 120, tf="1h", step=HOUR)
    seed_zigzag(ctx, iid, 120, tf="1D", step=DAY)

    def strict(r: Any) -> Any:
        assert r.status_code == 200, r.text
        return json.loads(r.text, parse_constant=_no_constants)

    lv = strict(post_levels(client, auth, levels_body(iid)))
    assert {round(x["price"], 1) for x in lv["levels"]} == {110.5, 99.5}
    assert lv["pivots"]["highs"] > 0 and lv["pivots"]["lows"] > 0
    assert lv["definitions_version"] == "2d.1"
    assert lv["evidence"]["kind"] == "calculated" and lv["evidence"]["notes"]
    assert lv["evidence"]["timeframe"] == "1h" and lv["evidence"]["source"] == "alpaca"

    mt = strict(post_mtf(client, auth, mtf_body(iid)))
    assert [t["tf"] for t in mt["timeframes"]] == ["1D", "1h"]
    assert mt["omitted"] == [] and mt["definitions_version"] == "2d.1"
    assert all(t["bars_used"] == 120 and t["source"] == "alpaca" for t in mt["timeframes"])
    assert mt["agreement"] and not any("will" in s.lower() for s in mt["agreement"])
    ev = mt["evidence"]
    assert ev["kind"] == "calculated" and ev["timeframe"] == "1D,1h"
    assert any("not predictions" in n for n in ev["notes"])

    snap = ctx.rm.snapshot()
    assert snap["used_mb"] == 0 and snap["active"] == []


def test_mtf_reports_timeframe_without_primary_dataset(
    client: TestClient, auth: dict[str, str], ctx: EngineContext, multi: int
) -> None:
    ctx.market_db.write(
        lambda con: con.execute(
            "UPDATE coverage SET is_primary = false WHERE instrument_id = ? AND timeframe = '1D'",
            [multi],
        )
    )
    d = post_mtf(client, auth, mtf_body(multi)).json()
    assert [t["tf"] for t in d["timeframes"]] == ["1h", "5m"]
    assert d["omitted"] == [{"tf": "1D", "reason": "no primary dataset"}]
    named = post_mtf(client, auth, mtf_body(multi, source="alpaca")).json()
    assert [t["tf"] for t in named["timeframes"]] == ["1D", "1h", "5m"] and not named["omitted"]


def test_mtf_every_dataset_empty_is_a_valid_empty_answer(
    client: TestClient, auth: dict[str, str], ctx: EngineContext, multi: int
) -> None:
    # coverage still claims bars, but the bars are gone
    ctx.market_db.write(
        lambda con: con.execute("DELETE FROM bars WHERE instrument_id = ?", [multi])
    )
    r = post_mtf(client, auth, mtf_body(multi))
    assert r.status_code == 200, r.text
    d = json.loads(r.text, parse_constant=_no_constants)
    assert d["timeframes"] == [] and len(d["omitted"]) == 3
    assert d["evidence"]["timeframe"] == "" and d["evidence"]["range_start"] is None
    assert d["agreement"] == ["No timeframe has enough data to state a trend"]


def test_mtf_omitted_list_is_ordered_longest_first(
    client: TestClient, auth: dict[str, str], ctx: EngineContext, multi: int
) -> None:
    ctx.market_db.write(
        lambda con: con.execute(
            "UPDATE coverage SET is_primary = false WHERE instrument_id = ?", [multi]
        )
    )
    other = add_instrument(ctx, "ORDER")
    seed_bars(ctx, other, "1h", "alpaca", 80, step=HOUR)
    ctx.market_db.write(
        lambda con: con.execute(
            "UPDATE coverage SET is_primary = false WHERE instrument_id = ? AND timeframe != '1h'",
            [other],
        )
    )
    d = post_mtf(client, auth, mtf_body(other)).json()
    assert [t["tf"] for t in d["timeframes"]] == ["1h"] and d["omitted"] == []
    # three non-primary timeframes and no primary at all: every one is listed, longest first
    seed_bars(ctx, other, "1D", "alpaca", 80, step=86_400_000)
    seed_bars(ctx, other, "5m", "alpaca", 80, step=300_000)
    ctx.market_db.write(
        lambda con: con.execute(
            "UPDATE coverage SET is_primary = false WHERE instrument_id = ? AND timeframe != '1h'",
            [other],
        )
    )
    d = post_mtf(client, auth, mtf_body(other)).json()
    assert [o["tf"] for o in d["omitted"]] == ["1D", "5m"]


# --- /analysis/correlation and /analysis/regimes --------------------------------------------


def corr_body(ids: list[int], **over: Any) -> dict[str, Any]:
    return {"instrument_ids": ids, "tf": "1h", "start": T0, "end": FAR, "window": 20, **over}


def post_corr(client: TestClient, auth: dict[str, str], payload: dict[str, Any]) -> Any:
    return client.post("/analysis/correlation", json=payload, headers=auth)


def regimes_body(iid: int, **over: Any) -> dict[str, Any]:
    return {"instrument_id": iid, "tf": "1h", "start": T0, "end": FAR, **over}


def post_regimes(client: TestClient, auth: dict[str, str], payload: dict[str, Any]) -> Any:
    return client.post("/analysis/regimes", json=payload, headers=auth)


@pytest.fixture
def pair(ctx: EngineContext, aapl: int) -> tuple[int, int]:
    other = add_instrument(ctx, "MSFT")
    seed_bars(ctx, other, "1h", "alpaca", 100, step=HOUR, base=300.0)
    return aapl, other


def test_post_correlation_returns_shape_and_evidence(
    client: TestClient, auth: dict[str, str], pair: tuple[int, int]
) -> None:
    r = post_corr(client, auth, corr_body(list(pair)))
    assert r.status_code == 200, r.text
    d = r.json()
    assert set(d) == {
        "matrix", "spearman", "n", "aligned_bars", "per_instrument", "pair", "notes",
        "definitions_version", "evidence",
    }  # fmt: skip
    assert d["definitions_version"] == "2e" and d["n"] == 99 and d["aligned_bars"] == 100
    assert len(d["matrix"]) == 2 and d["matrix"][0][0] == 1.0
    assert d["matrix"][0][1] == d["matrix"][1][0] and d["matrix"][0][1] > 0.99
    assert [p["bars"] for p in d["per_instrument"]] == [100, 100]
    assert [p["dropped"] for p in d["per_instrument"]] == [0, 0]
    p = d["pair"]
    assert p["base_id"] == pair[0] and p["benchmark_id"] == pair[1]  # default: the second id
    assert set(p) == {
        "base_id", "benchmark_id", "window", "beta", "alpha_per_bar", "r2", "corr",
        "residual_stdev", "recent", "prior", "full", "change", "rolling",
    }  # fmt: skip
    assert set(p["recent"]) == {"corr", "n", "lo", "hi"} and p["recent"]["n"] == 20
    assert len(p["rolling"]) == 80 and set(p["rolling"][0]) == {"ts", "corr"}
    assert [e["instrument_id"] for e in d["evidence"]] == list(pair)
    assert all(e["kind"] == "calculated" and e["source"] == "alpaca" for e in d["evidence"])
    assert all(e["adjust"] == "split" and e["sessions"] == "all" for e in d["evidence"])
    assert any("not causation" in n for n in d["notes"])
    # a chosen benchmark and source
    third = pair[0]
    r = post_corr(client, auth, corr_body([pair[1], third], benchmark_id=third))
    assert r.status_code == 200 and r.json()["pair"]["benchmark_id"] == third
    r = post_corr(client, auth, corr_body(list(pair), sources={str(pair[0]): "alpaca"}))
    assert r.status_code == 200


def test_post_correlation_requires_token_and_host(
    client: TestClient, auth: dict[str, str], pair: tuple[int, int]
) -> None:
    assert client.post("/analysis/correlation", json=corr_body(list(pair))).status_code == 401
    r = client.post(
        "/analysis/correlation", json=corr_body(list(pair)), headers={**auth, "Host": "evil.com"}
    )
    assert r.status_code == 403


def test_post_correlation_error_shape_unknown_instrument(
    client: TestClient, auth: dict[str, str], pair: tuple[int, int]
) -> None:
    r = post_corr(client, auth, corr_body([pair[0], 99_999]))
    assert r.status_code == 404
    assert set(r.json()) >= {"code", "message", "hint"}


def test_post_correlation_rejects_more_than_12_and_fewer_than_2(
    client: TestClient, auth: dict[str, str], pair: tuple[int, int]
) -> None:
    assert post_corr(client, auth, corr_body(list(range(1, 14)))).status_code == 422
    r = post_corr(client, auth, corr_body([pair[0]]))
    assert r.status_code == 422 and set(r.json()) >= {"code", "message", "hint"}
    assert post_corr(client, auth, corr_body([])).status_code == 422
    # other bad values: window bounds, repeats, a benchmark that is not in the list
    assert post_corr(client, auth, corr_body(list(pair), window=9)).status_code == 422
    assert post_corr(client, auth, corr_body(list(pair), window=501)).status_code == 422
    r = post_corr(client, auth, corr_body([pair[0], pair[0]]))
    assert r.status_code == 422 and r.json()["code"] == "analysis.bad_params"
    r = post_corr(client, auth, corr_body(list(pair), benchmark_id=99_999))
    assert r.status_code == 422 and r.json()["code"] == "analysis.bad_params"
    r = post_corr(client, auth, corr_body(list(pair), benchmark_id=pair[0]))  # the base itself
    assert r.status_code == 422 and r.json()["code"] == "analysis.bad_params"


def test_post_correlation_missing_dataset_is_plain_error(
    client: TestClient, auth: dict[str, str], ctx: EngineContext, pair: tuple[int, int]
) -> None:
    bare = add_instrument(ctx, "NOBARS")
    r = post_corr(client, auth, corr_body([pair[0], bare]))
    assert r.status_code == 404 and r.json()["code"] == "bars.no_data"
    assert "NOBARS" in r.json()["message"] and r.json()["hint"]
    r = post_corr(client, auth, corr_body(list(pair), sources={str(pair[1]): "binance"}))
    assert r.status_code == 404 and r.json()["code"] == "bars.no_data"
    r = post_corr(client, auth, corr_body(list(pair), tf="1D"))
    assert r.status_code == 404 and r.json()["code"] == "bars.no_data"


def test_post_correlation_over_window_cap_is_plain_error(
    client: TestClient,
    auth: dict[str, str],
    monkeypatch: pytest.MonkeyPatch,
    pair: tuple[int, int],
) -> None:
    monkeypatch.setattr("quantora_engine.analysis.service.MAX_WINDOW_BARS", 50)
    r = post_corr(client, auth, corr_body(list(pair)))
    assert r.status_code == 422 and r.json()["code"] == "analysis.window_too_large"
    assert "AAPL" in r.json()["message"] and "1h" in r.json()["message"]  # names who hit the cap


def test_post_correlation_json_strict(
    client: TestClient, auth: dict[str, str], ctx: EngineContext, pair: tuple[int, int]
) -> None:
    flat = add_instrument(ctx, "FLATC")
    seed_zigzag(ctx, flat, 100, flat=True)  # every return is 0: no correlation, no beta
    r = post_corr(client, auth, corr_body([pair[0], flat]))
    d = json.loads(r.text, parse_constant=_no_constants)
    assert r.status_code == 200
    assert d["matrix"][0][1] is None and d["matrix"][1][1] is None
    assert d["pair"]["beta"] is None and d["pair"]["corr"] is None
    assert all(p["corr"] is None for p in d["pair"]["rolling"])
    # fewer than 30 aligned returns: a result with nulls and a note, not an error
    short = add_instrument(ctx, "SHORTC")
    seed_bars(ctx, short, "1h", "alpaca", 10, step=HOUR, base=50.0)
    r = post_corr(client, auth, corr_body([pair[0], short]))
    d = json.loads(r.text, parse_constant=_no_constants)
    assert r.status_code == 200 and d["n"] == 9 and d["aligned_bars"] == 10
    assert d["matrix"] == [[None, None], [None, None]] and d["pair"]["rolling"] == []
    assert any("30" in n for n in d["notes"])
    assert [p["dropped"] for p in d["per_instrument"]] == [90, 0]


def test_post_regimes_returns_shape_and_evidence(
    client: TestClient, auth: dict[str, str], aapl: int
) -> None:
    r = post_regimes(client, auth, regimes_body(aapl))
    assert r.status_code == 200, r.text
    d = r.json()
    assert set(d) == {
        "current", "segments", "summary", "min_history", "bars", "notes", "definitions_version",
        "evidence",
    }  # fmt: skip
    assert d["definitions_version"] == "2e" and d["min_history"] == 60 and d["bars"] == 100
    assert set(d["current"]) == {"trend", "volatility", "momentum", "drawdown"}
    assert d["current"]["trend"]["label"] == "up"
    assert set(d["segments"]) == {"trend", "volatility", "momentum", "drawdown"}
    assert d["segments"]["trend"][-1]["bars"] == 100 - 59
    assert {r["dimension"] for r in d["summary"]} == set(d["segments"])
    assert d["evidence"]["kind"] == "calculated" and d["evidence"]["source"] == "alpaca"
    assert any("what follows" in n for n in d["notes"])
    assert not any("score" in k or "composite" in k for k in d)


def test_post_regimes_requires_token_and_host(
    client: TestClient, auth: dict[str, str], aapl: int
) -> None:
    assert client.post("/analysis/regimes", json=regimes_body(aapl)).status_code == 401
    r = client.post(
        "/analysis/regimes", json=regimes_body(aapl), headers={**auth, "Host": "evil.com"}
    )
    assert r.status_code == 403
    r = post_regimes(client, auth, regimes_body(99_999))
    assert r.status_code == 404 and set(r.json()) >= {"code", "message", "hint"}
    r = post_regimes(client, auth, regimes_body(aapl, source="binance"))
    assert r.status_code == 404 and r.json()["code"] == "bars.no_data"


def test_post_regimes_json_strict(
    client: TestClient, auth: dict[str, str], ctx: EngineContext, aapl: int
) -> None:
    flat = add_instrument(ctx, "FLATR")
    seed_zigzag(ctx, flat, 120, flat=True)  # constant ATR and ROC: every percentile is 0.5
    r = post_regimes(client, auth, regimes_body(flat))
    d = json.loads(r.text, parse_constant=_no_constants)
    assert r.status_code == 200
    assert d["current"]["volatility"]["label"] == "normal"
    assert d["current"]["momentum"]["label"] == "none"
    assert d["current"]["trend"]["label"] == "sideways"
    # fewer than 60 bars: labels and numbers are null, with a note
    one = add_instrument(ctx, "ONER")
    seed_bars(ctx, one, "1h", "alpaca", 3, step=HOUR)
    r = post_regimes(client, auth, regimes_body(one))
    d = json.loads(r.text, parse_constant=_no_constants)
    assert r.status_code == 200 and d["current"]["trend"]["label"] is None
    assert d["summary"] == [] and all(v == [] for v in d["segments"].values())
    assert any("60" in n for n in d["notes"])


def test_post_regimes_over_window_cap_is_plain_error(
    client: TestClient, auth: dict[str, str], monkeypatch: pytest.MonkeyPatch, aapl: int
) -> None:
    monkeypatch.setattr("quantora_engine.analysis.service.MAX_WINDOW_BARS", 50)
    r = post_regimes(client, auth, regimes_body(aapl))
    assert r.status_code == 422
    assert r.json()["code"] == "analysis.window_too_large"
    assert set(r.json()) >= {"code", "message", "hint"}


def test_correlation_and_regimes_do_not_leak_lease(
    client: TestClient, auth: dict[str, str], ctx: EngineContext, pair: tuple[int, int]
) -> None:
    assert post_corr(client, auth, corr_body(list(pair))).status_code == 200
    assert post_regimes(client, auth, regimes_body(pair[0])).status_code == 200
    bad_corr = corr_body(list(pair), start=T0 + 10 * HOUR, end=T0)
    assert post_corr(client, auth, bad_corr).status_code != 200
    missing = corr_body([pair[0], 99_999])
    assert post_corr(client, auth, missing).status_code != 200
    bad = regimes_body(pair[0], start=T0 + 10 * HOUR, end=T0)
    assert post_regimes(client, auth, bad).status_code != 200
    snap = ctx.rm.snapshot()
    assert snap["used_mb"] == 0 and snap["active"] == []
