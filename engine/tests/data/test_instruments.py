import json
import time

import pytest
from fastapi.testclient import TestClient

from quantora_engine.context import EngineContext
from quantora_engine.core.errors import EngineError, NotFound
from quantora_engine.data.symbols import SymbolRef


def ref(symbol: str, name: str | None = None, **kw: object) -> SymbolRef:
    fields: dict[str, object] = {
        "provider": "alpaca",
        "provider_symbol": symbol,
        "symbol": symbol,
        "name": name,
        "asset_class": "equity",
    }
    fields.update(kw)
    return SymbolRef.model_validate(fields)


@pytest.fixture
def seeded(ctx: EngineContext) -> EngineContext:
    ctx.symbols.replace(
        "alpaca",
        [ref("AAPU"), ref("AAPL", "Apple Inc."), ref("APLE", "Apple Hospitality REIT")],
    )
    return ctx


def test_search_ranking(seeded: EngineContext) -> None:
    hits = seeded.symbols.search("aapl")
    assert [h.symbol for h in hits] == ["AAPL"]  # AAPU doesn't contain "aapl"
    assert seeded.symbols.search("AAPL Apple") == []
    hits = seeded.symbols.search("AAP")
    assert [h.symbol for h in hits] == ["AAPL", "AAPU"]  # prefix, shorter/alphabetical
    hits = seeded.symbols.search("apple")
    assert [h.symbol for h in hits] == ["AAPL", "APLE"]  # name matches, alphabetical


def test_search_rank_order(ctx: EngineContext) -> None:
    ctx.symbols.replace(
        "alpaca",
        [
            ref("XAAPLX", "Contains"),
            ref("AAPLX", "Prefix"),
            ref("AAPL", "Exact"),
            ref("ZZZ", "Has aapl in its name"),
        ],
    )
    assert [h.symbol for h in ctx.symbols.search("aapl")] == ["AAPL", "AAPLX", "XAAPLX", "ZZZ"]


def test_search_wildcards_and_empty(seeded: EngineContext) -> None:
    assert seeded.symbols.search("_") == []
    assert seeded.symbols.search("%") == []
    assert seeded.symbols.search("") == []
    assert seeded.symbols.search("   ") == []
    assert len(seeded.symbols.search("aap", limit=0)) == 1  # clamped up to 1


def test_search_marks_added(seeded: EngineContext) -> None:
    hit = seeded.symbols.search("AAPL")[0]
    assert hit.instrument_id is None
    inst = seeded.instruments.add(seeded.symbols.get("alpaca", "AAPL") or ref("AAPL"))
    assert seeded.symbols.search("AAPL")[0].instrument_id == inst.id


def test_add_idempotent(ctx: EngineContext) -> None:
    first = ctx.instruments.add(ref("AAPL", "Apple Inc."))
    second = ctx.instruments.add(ref("AAPL", "Changed Name"))
    assert second.id == first.id
    assert second.name == "Apple Inc."
    assert len(ctx.instruments.list()) == 1
    assert first.added_at > 1_600_000_000_000
    with pytest.raises(NotFound):
        ctx.instruments.get(9999)


def _fill(ctx: EngineContext, instrument_id: int, other_id: int) -> None:
    def work(conn: object) -> None:
        for iid in (instrument_id, other_id):
            conn.execute(  # type: ignore[attr-defined]
                "INSERT INTO bars VALUES (?, '1D', 's', now(), 1, 1, 1, 1, 1, NULL, NULL, NULL, "
                "'regular', now())",
                [iid],
            )
            conn.execute(  # type: ignore[attr-defined]
                "INSERT INTO coverage (instrument_id, timeframe, source) VALUES (?, '1D', 's')",
                [iid],
            )
            conn.execute(  # type: ignore[attr-defined]
                "INSERT INTO data_issues (instrument_id, timeframe, source, kind) "
                "VALUES (?, '1D', 's', 'gap')",
                [iid],
            )
            conn.execute(  # type: ignore[attr-defined]
                "INSERT INTO corporate_actions "
                "VALUES (?, DATE '2024-01-02', 'split', 2, NULL, 's')",
                [iid],
            )

    ctx.market_db.write(work)


def _count(ctx: EngineContext, table: str, iid: int) -> int:
    with ctx.market_db.cursor() as cur:
        return int(
            cur.execute(f"SELECT count(*) FROM {table} WHERE instrument_id = ?", [iid]).fetchone()[
                0
            ]  # type: ignore[index]
        )


def test_delete_cascades(ctx: EngineContext) -> None:
    a = ctx.instruments.add(ref("AAPL"))
    b = ctx.instruments.add(ref("MSFT"))
    _fill(ctx, a.id, b.id)
    ctx.app_db.execute("INSERT INTO watchlists (id, name, sort) VALUES (1, 'w', 0)")
    ctx.app_db.execute("INSERT INTO watchlist_items VALUES (1, ?, 0), (1, ?, 1)", (a.id, b.id))

    assert ctx.instruments.delete(a.id) == 1
    for table in ("bars", "coverage", "data_issues", "corporate_actions"):
        assert _count(ctx, table, a.id) == 0
        assert _count(ctx, table, b.id) == 1
    assert [i.id for i in ctx.instruments.list()] == [b.id]
    items = ctx.app_db.execute("SELECT instrument_id FROM watchlist_items")
    assert [r["instrument_id"] for r in items] == [b.id]
    audit = ctx.app_db.execute("SELECT * FROM audit_log WHERE kind = 'instruments'")
    assert len(audit) == 1 and audit[0]["action"] == "delete"
    assert json.loads(audit[0]["detail"]) == {
        "id": a.id,
        "symbol": "AAPL",
        "provider": "alpaca",
        "bars_deleted": 1,
    }
    with pytest.raises(NotFound):
        ctx.instruments.delete(a.id)


def test_replace_marks_delisted_without_deleting(ctx: EngineContext) -> None:
    ctx.symbols.replace("alpaca", [ref("AAPL"), ref("OLD")])
    old = ctx.instruments.add(ref("OLD"))
    aapl = ctx.instruments.add(ref("AAPL"))
    assert ctx.symbols.replace("alpaca", [ref("AAPL", status="unknown"), ref("NEW")]) == 2
    assert ctx.instruments.get(old.id).status == "delisted"
    assert ctx.instruments.get(aapl.id).status == "unknown"
    assert [h.symbol for h in ctx.symbols.search("old")] == []


def test_replace_other_provider_untouched(ctx: EngineContext) -> None:
    ctx.symbols.replace("alpaca", [ref("AAPL")])
    inst = ctx.instruments.add(ref("AAPL"))
    ctx.symbols.replace("binance", [ref("BTCUSDT", provider="binance", asset_class="crypto")])
    assert ctx.instruments.get(inst.id).status == "active"
    assert ctx.symbols.get("alpaca", "AAPL") is not None


def test_replace_empty_refuses(ctx: EngineContext) -> None:
    ctx.symbols.replace("alpaca", [ref("AAPL")])
    inst = ctx.instruments.add(ref("AAPL"))
    with pytest.raises(EngineError) as exc:
        ctx.symbols.replace("alpaca", [])
    assert exc.value.code == "symbols.empty_universe"
    assert ctx.instruments.get(inst.id).status == "active"
    assert len(ctx.symbols.search("aapl")) == 1


def test_replace_bulk_is_fast(ctx: EngineContext) -> None:
    refs = [ref(f"S{i:05d}", f"Name {i}") for i in range(12_000)]
    start = time.perf_counter()
    assert ctx.symbols.replace("alpaca", refs) == 12_000
    assert time.perf_counter() - start < 5
    assert len(ctx.symbols.search("s", limit=500)) == 200  # limit clamped to 200


def test_api_flow(client: TestClient, seeded: EngineContext, auth: dict[str, str]) -> None:
    assert client.get("/instruments").status_code == 401
    assert client.get("/instruments", headers=auth).json() == []

    hits = client.get("/instruments/search", params={"q": "aapl"}, headers=auth).json()
    assert hits[0]["symbol"] == "AAPL" and hits[0]["instrument_id"] is None

    created = client.post(
        "/instruments", json={"provider": "alpaca", "provider_symbol": "AAPL"}, headers=auth
    )
    assert created.status_code == 201
    body = created.json()
    assert body["symbol"] == "AAPL" and isinstance(body["added_at"], int)
    again = client.post(
        "/instruments", json={"provider": "alpaca", "provider_symbol": "AAPL"}, headers=auth
    )
    assert again.json()["id"] == body["id"]
    hits = client.get("/instruments/search", params={"q": "aapl"}, headers=auth).json()
    assert hits[0]["instrument_id"] == body["id"]
    assert len(client.get("/instruments", headers=auth).json()) == 1


def test_api_unknown_symbol(client: TestClient, auth: dict[str, str]) -> None:
    r = client.post(
        "/instruments", json={"provider": "alpaca", "provider_symbol": "NOPE"}, headers=auth
    )
    assert r.status_code == 404
    assert r.json()["code"] == "instruments.unknown_symbol"
    assert r.json()["hint"]


def test_api_delete_needs_confirmation(
    client: TestClient, ctx: EngineContext, auth: dict[str, str]
) -> None:
    a = ctx.instruments.add(ref("AAPL"))
    b = ctx.instruments.add(ref("MSFT"))
    _fill(ctx, a.id, b.id)
    ctx.app_db.execute("INSERT INTO watchlists (id, name, sort) VALUES (1, 'w', 0)")
    ctx.app_db.execute("INSERT INTO watchlist_items VALUES (1, ?, 0)", (a.id,))

    r = client.delete(f"/instruments/{a.id}", headers=auth)
    assert r.status_code == 409
    assert r.json()["code"] == "instruments.confirm_required"
    assert "1" in r.json()["message"] and r.json()["hint"]
    assert len(ctx.instruments.list()) == 2

    r = client.delete(f"/instruments/{a.id}", params={"confirm": "true"}, headers=auth)
    assert r.status_code == 200
    assert r.json() == {"deleted": a.id, "bars_deleted": 1}
    assert ctx.app_db.execute("SELECT * FROM watchlist_items") == []
    assert len(ctx.app_db.execute("SELECT * FROM audit_log WHERE kind = 'instruments'")) == 1

    r = client.delete(f"/instruments/{a.id}", params={"confirm": "true"}, headers=auth)
    assert r.status_code == 404
