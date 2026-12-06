import io
from typing import Any

import pyarrow.ipc as ipc
import pytest
from fastapi.testclient import TestClient

from quantora_engine.analysis import chunks
from quantora_engine.context import EngineContext

from .seed import HOUR, T0, add_instrument, seed_bars


def test_instrument_detail(client: TestClient, auth: dict[str, str], ctx: EngineContext) -> None:
    iid = add_instrument(ctx, "AAPL")
    r = client.get(f"/instruments/{iid}", headers=auth)
    assert r.status_code == 200
    assert r.json()["id"] == iid and r.json()["symbol"] == "AAPL"


def test_instrument_detail_404(client: TestClient, auth: dict[str, str]) -> None:
    r = client.get("/instruments/999", headers=auth)
    assert r.status_code == 404
    assert r.json()["code"] == "instruments.not_found"


def test_corporate_actions_listed(
    client: TestClient, auth: dict[str, str], ctx: EngineContext
) -> None:
    iid = add_instrument(ctx, "AAPL")
    other = add_instrument(ctx, "MSFT")

    def work(conn):  # type: ignore[no-untyped-def]
        conn.executemany(
            "INSERT INTO corporate_actions (instrument_id, ex_date, kind, ratio, cash, source) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            [
                [iid, "2022-08-25", "split", 3.0, None, "alpaca"],
                [iid, "2020-08-31", "split", 4.0, None, "alpaca"],
                [iid, "2021-02-05", "dividend", None, 0.205, "alpaca"],
                [other, "2021-01-01", "split", 2.0, None, "alpaca"],
            ],
        )

    ctx.market_db.write(work)
    r = client.get(f"/instruments/{iid}/corporate-actions", headers=auth)
    assert r.status_code == 200
    assert r.json() == [
        {"ex_date": "2020-08-31", "kind": "split", "ratio": 4.0, "cash": None, "source": "alpaca"},
        {
            "ex_date": "2021-02-05",
            "kind": "dividend",
            "ratio": None,
            "cash": 0.205,
            "source": "alpaca",
        },
        {"ex_date": "2022-08-25", "kind": "split", "ratio": 3.0, "cash": None, "source": "alpaca"},
    ]
    assert client.get("/instruments/999/corporate-actions", headers=auth).status_code == 404


def _chunk_ids(ctx: EngineContext) -> set[int]:
    with ctx.market_db.cursor() as cur:
        rows = cur.execute("SELECT DISTINCT instrument_id FROM ac.chunks").fetchall()
    return {int(r[0]) for r in rows}


def test_delete_instrument_clears_analysis_cache(
    client: TestClient,
    auth: dict[str, str],
    ctx: EngineContext,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(chunks, "CHUNK_BARS", 16)
    far = T0 + 10_000 * HOUR

    def series(iid: int) -> Any:
        r = client.post(
            "/analysis/series",
            json={
                "instrument_id": iid,
                "tf": "1h",
                "start": T0,
                "end": far,
                "specs": [{"id": "sma", "params": {"n": 3}}],
            },
            headers=auth,
        )
        assert r.status_code == 200, r.text
        return ipc.open_stream(io.BytesIO(r.content)).read_all()

    a = add_instrument(ctx, "AAPL")
    b = add_instrument(ctx, "MSFT")
    seed_bars(ctx, a, "1h", "alpaca", 100, step=HOUR, base=100.0)
    seed_bars(ctx, b, "1h", "alpaca", 100, step=HOUR, base=100.0)
    series(a)
    series(b)
    assert _chunk_ids(ctx) == {a, b}

    r = client.delete(f"/instruments/{a}?confirm=true", headers=auth)
    assert r.status_code == 200
    assert _chunk_ids(ctx) == {b}  # the other instrument's chunks survive

    # Same symbol added again (the id may be reused) with different prices: fresh results.
    a2 = add_instrument(ctx, "AAPL")
    seed_bars(ctx, a2, "1h", "alpaca", 100, step=HOUR, base=500.0)
    t = series(a2)
    sma = t.column(next(n for n in t.schema.names if n.startswith("sma_3"))).to_pylist()
    assert sma[-1] == pytest.approx(500.0 + 98.0)  # mean of closes 597..599
    assert _chunk_ids(ctx) == {a2, b}


def test_delete_instrument_survives_cache_drop_failure(
    client: TestClient,
    auth: dict[str, str],
    ctx: EngineContext,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    iid = add_instrument(ctx, "AAPL")

    def boom(_id: int) -> int:
        raise RuntimeError("cache broke")

    monkeypatch.setattr(ctx.analysis_cache, "drop_instrument", boom)
    r = client.delete(f"/instruments/{iid}?confirm=true", headers=auth)
    assert r.status_code == 200
    assert client.get(f"/instruments/{iid}", headers=auth).status_code == 404
