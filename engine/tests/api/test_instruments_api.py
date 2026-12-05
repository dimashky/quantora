from fastapi.testclient import TestClient

from quantora_engine.context import EngineContext

from .seed import add_instrument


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
