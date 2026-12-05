import asyncio
import gzip
import json
import os
import threading
import time
from pathlib import Path
from typing import Any

import duckdb
import pyarrow.parquet as pq
import pytest
from fastapi.testclient import TestClient

from quantora_engine.context import EngineContext
from quantora_engine.core.errors import EngineError
from quantora_engine.data import importer
from quantora_engine.data.bars import BAR_SCHEMA, read_bars
from quantora_engine.data.exporter import export_bars, provenance_path
from quantora_engine.data.importer import ImportSpec, check_spec, preview_import
from quantora_engine.hardware.footprint import phys_footprint
from tests.api.seed import add_instrument, seed_bars

FIXTURES = Path(__file__).parent.parent / "fixtures"
OK = FIXTURES / "import_ok.csv"
BERLIN = FIXTURES / "import_berlin_semicolon.csv"
BAD = FIXTURES / "import_bad.csv"
FULL = {"ts": "Date", "open": "Open", "high": "High", "low": "Low", "close": "Close"}
FULL_VOL = {**FULL, "volume": "Volume"}
LOWER = {"ts": "time", "open": "open", "high": "high", "low": "low", "close": "close",
         "volume": "volume"}  # fmt: skip


def spec_json(
    path: Path, instrument_id: int, tf: str, mapping: dict[str, str], **extra: Any
) -> Any:
    return {
        "path": str(path),
        "mapping": mapping,
        "instrument_id": instrument_id,
        "tf": tf,
        **extra,
    }


def wait_state(
    client: TestClient, ctx: EngineContext, task_id: str, *states: str
) -> dict[str, Any]:
    assert client.portal is not None
    for _ in range(3000):
        rec = ctx.queue.get(task_id)
        if rec.state in states:
            return rec.model_dump(mode="json")
        client.portal.call(asyncio.sleep, 0.01)
    raise AssertionError(f"task stayed {ctx.queue.get(task_id).state}, wanted {states}")


def start_import(client: TestClient, ctx: EngineContext, auth: dict[str, str], spec: Any) -> str:
    r = client.post("/import", json=spec, headers=auth)
    assert r.status_code == 200, r.text
    return str(r.json()["id"])


def import_file(
    client: TestClient, ctx: EngineContext, auth: dict[str, str], spec: Any
) -> dict[str, Any]:
    task_id = start_import(client, ctx, auth, spec)
    awaiting = wait_state(client, ctx, task_id, "awaiting_confirmation", "failed")
    assert awaiting["state"] == "awaiting_confirmation", awaiting["error"]
    assert client.post(f"/tasks/{task_id}/commit", headers=auth).status_code == 200
    return wait_state(client, ctx, task_id, "completed", "failed")


def source_of(path: Path) -> str:
    return f"import:{path.name}"


def staging_tables(ctx: EngineContext) -> list[str]:
    with ctx.market_db.cursor() as cur:
        rows = cur.execute(
            "SELECT table_name FROM duckdb_tables() WHERE table_name LIKE 'stg%'"
        ).fetchall()
    return [str(r[0]) for r in rows]


def test_preview_mapping(ctx: EngineContext) -> None:
    p = preview_import(ctx.market_db, OK)
    assert p.columns == ["Date", "Open", "High", "Low", "Close", "Volume"]
    assert p.suggested_mapping == {
        "ts": "Date", "open": "Open", "high": "High", "low": "Low", "close": "Close",
        "volume": "Volume",
    }  # fmt: skip
    assert len(p.rows) == 4 and p.size_bytes == OK.stat().st_size
    assert p.rows[0]["Close"] == 101.0
    assert len(p.dtypes) == 6


def test_preview_route_and_errors(client: TestClient, auth: dict[str, str], tmp_path: Path) -> None:
    r = client.post("/import/preview", json={"path": str(BERLIN)}, headers=auth)
    assert r.status_code == 200
    assert r.json()["columns"][0] == "time"
    assert r.json()["suggested_mapping"]["ts"] == "time"
    r = client.post("/import/preview", json={"path": str(tmp_path / "nope.csv")}, headers=auth)
    assert (r.status_code, r.json()["code"]) == (404, "import.file_not_found")
    odd = tmp_path / "bars.xlsx"
    odd.write_bytes(b"x")
    r = client.post("/import/preview", json={"path": str(odd)}, headers=auth)
    assert (r.status_code, r.json()["code"]) == (422, "import.unsupported_format")


def test_berlin_tz(client: TestClient, ctx: EngineContext, auth: dict[str, str]) -> None:
    inst = add_instrument(ctx, "BTC", "crypto")
    rec = import_file(client, ctx, auth, spec_json(BERLIN, inst, "1m", LOWER, tz="Europe/Berlin"))
    assert rec["state"] == "completed"
    bars = read_bars(ctx.market_db, inst, "1m", source_of(BERLIN))
    assert bars.num_rows == 3
    first = bars.column("ts")[0].as_py()
    assert first.isoformat() == "2024-03-01T14:30:00+00:00"
    assert set(bars.column("session").to_pylist()) == {"na"}
    cov = ctx.coverage.get(inst)[0]
    assert (cov.source, cov.volume_scope, cov.turnover_kind) == (
        source_of(BERLIN),
        "unknown",
        "none",
    )
    assert cov.is_primary and cov.bar_count == 3
    assert staging_tables(ctx) == []
    # the result is on the task even if the WS event was missed
    got = client.get("/tasks", headers=auth).json()["items"][0]
    assert got["result"]["rows"] == 3 and got["result"]["committed"]["inserted"] == 3
    audit = ctx.app_db.execute("SELECT kind, action, target FROM audit_log WHERE kind = 'import'")
    assert [tuple(r) for r in audit] == [("import", "commit", source_of(BERLIN))]


def test_equity_daily_lands_on_ny_midnight(
    client: TestClient, ctx: EngineContext, auth: dict[str, str]
) -> None:
    inst = add_instrument(ctx, "AAPL", "equity")
    rec = import_file(client, ctx, auth, spec_json(OK, inst, "1D", FULL_VOL, tz="America/New_York"))
    assert rec["state"] == "completed"
    bars = read_bars(ctx.market_db, inst, "1D", source_of(OK))
    assert bars.column("ts")[0].as_py().isoformat() == "2024-03-01T05:00:00+00:00"
    assert set(bars.column("session").to_pylist()) == {"na"}


def test_equity_intraday_is_session_tagged(
    client: TestClient, ctx: EngineContext, auth: dict[str, str], tmp_path: Path
) -> None:
    f = tmp_path / "aapl_5m.csv"
    f.write_text(
        "t,o,h,l,c,v\n"
        "2024-03-01 09:30:00,10,11,9,10.5,100\n"  # regular
        "2024-03-01 08:00:00,10,11,9,10.5,100\n"  # pre
        "2024-03-01 17:00:00,10,11,9,10.5,100\n"  # post
    )
    inst = add_instrument(ctx, "AAPL", "equity")
    mapping = {"ts": "t", "open": "o", "high": "h", "low": "l", "close": "c", "volume": "v"}
    import_file(client, ctx, auth, spec_json(f, inst, "5m", mapping, tz="America/New_York"))
    bars = read_bars(ctx.market_db, inst, "5m", source_of(f))
    assert bars.column("session").to_pylist() == ["pre", "regular", "post"]


def test_epoch_units_ignore_tz(
    client: TestClient, ctx: EngineContext, auth: dict[str, str], tmp_path: Path
) -> None:
    f = tmp_path / "epoch.csv"
    f.write_text("t,o,h,l,c\n1709306400000,1,2,0.5,1.5\n1709306460000,1.5,2,1,1.2\n")
    inst = add_instrument(ctx, "ETH", "crypto")
    mapping = {"ts": "t", "open": "o", "high": "h", "low": "l", "close": "c"}
    rec = import_file(
        client, ctx, auth, spec_json(f, inst, "1m", mapping, tz="Asia/Tokyo", ts_unit="ms")
    )
    assert rec["result"]["warnings"] == ["volume_not_mapped"]
    assert rec["result"]["issues_by_kind"] == {}  # no volume column: nothing to say about it
    bars = read_bars(ctx.market_db, inst, "1m", source_of(f))
    assert bars.column("ts")[0].as_py().isoformat() == "2024-03-01T15:20:00+00:00"
    assert bars.column("volume").to_pylist() == [0.0, 0.0]


def test_report_counts_rejected_rows_and_issues(
    client: TestClient, ctx: EngineContext, auth: dict[str, str]
) -> None:
    inst = add_instrument(ctx, "XRP", "crypto")
    task_id = start_import(
        client, ctx, auth, spec_json(BAD, inst, "1m", {**LOWER, "ts": "timestamp"})
    )
    rec = wait_state(client, ctx, task_id, "awaiting_confirmation", "failed")
    assert rec["state"] == "awaiting_confirmation"
    rep = rec["result"]
    assert (rep["rows_total"], rep["rows"], rep["rows_rejected"]) == (8, 4, 4)
    assert rep["issues_by_kind"]["ohlc_invalid"] == 1
    assert rep["issues_by_kind"]["missing_volume"] == 1
    assert "rows_rejected" in rep["warnings"]
    assert rep["source"] == source_of(BAD)
    assert sorted(staging_tables(ctx)) == [rep["staging_table"], rep["staging_table"] + "_iss"]
    assert read_bars(ctx.market_db, inst, "1m", source_of(BAD)).num_rows == 0  # nothing yet
    assert client.post(f"/tasks/{task_id}/commit", headers=auth).status_code == 200
    wait_state(client, ctx, task_id, "completed")
    with ctx.market_db.cursor() as cur:
        kinds = sorted(
            r[0]
            for r in cur.execute(
                "SELECT kind FROM data_issues WHERE source = ?", [source_of(BAD)]
            ).fetchall()
        )
    assert kinds == sorted(k for k, n in rep["issues_by_kind"].items() for _ in range(n))
    assert {"gap", "missing_volume", "ohlc_invalid"} <= set(kinds)  # rejected minutes are gaps
    stored = read_bars(ctx.market_db, inst, "1m", source_of(BAD))
    assert stored.num_rows == 4 and 0.0 in stored.column("volume").to_pylist()
    assert staging_tables(ctx) == []


def test_unmapped_ts(client: TestClient, auth: dict[str, str], ctx: EngineContext) -> None:
    inst = add_instrument(ctx, "BTC", "crypto")
    mapping = {k: v for k, v in LOWER.items() if k != "ts"}
    with pytest.raises(EngineError) as err:
        check_spec(ImportSpec.model_validate(spec_json(BERLIN, inst, "1m", mapping)))
    assert err.value.code == "import.unmapped_column"
    r = client.post("/import", json=spec_json(BERLIN, inst, "1m", mapping), headers=auth)
    assert (r.status_code, r.json()["code"]) == (422, "import.unmapped_column")
    assert client.get("/tasks", headers=auth).json()["items"] == []


@pytest.mark.parametrize(
    ("extra", "mapping", "code", "status"),
    [
        ({"tf": "7m"}, LOWER, "import.bad_timeframe", 422),
        ({"tz": "Mars/Base"}, LOWER, "import.bad_timezone", 422),
        ({"instrument_id": 999}, LOWER, "instruments.not_found", 404),
        ({}, {**LOWER, "close": "nope"}, "import.unknown_column", 422),
        ({}, {**LOWER, "ts": 'x"; DROP TABLE bars; --'}, "import.unknown_column", 422),
        ({"path": "/nonexistent/f.csv"}, LOWER, "import.file_not_found", 404),
        ({"path": "/nonexistent/f.json"}, LOWER, "import.unsupported_format", 422),
    ],
)
def test_bad_specs(
    client: TestClient, auth: dict[str, str], ctx: EngineContext,
    extra: dict[str, Any], mapping: dict[str, str], code: str, status: int,
) -> None:  # fmt: skip
    inst = add_instrument(ctx, "BTC", "crypto")
    body = {**spec_json(BERLIN, inst, "1m", mapping), **extra}
    r = client.post("/import", json=body, headers=auth)
    assert (r.status_code, r.json()["code"]) == (status, code)


def test_too_large_needs_confirmation(
    client: TestClient, auth: dict[str, str], ctx: EngineContext, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(importer, "LARGE_FILE_BYTES", 10)
    inst = add_instrument(ctx, "BTC", "crypto")
    r = client.post("/import", json=spec_json(BERLIN, inst, "1m", LOWER), headers=auth)
    assert (r.status_code, r.json()["code"]) == (422, "import.too_large_unconfirmed")
    assert client.get("/tasks", headers=auth).json()["items"] == []
    body = spec_json(BERLIN, inst, "1m", LOWER, confirm_large=True)
    assert import_file(client, ctx, auth, body)["state"] == "completed"


def test_gzip_and_parquet(
    client: TestClient, ctx: EngineContext, auth: dict[str, str], tmp_path: Path
) -> None:
    inst = add_instrument(ctx, "BTC", "crypto")
    gz = tmp_path / "b.csv.gz"
    gz.write_bytes(gzip.compress(BERLIN.read_bytes()))
    assert import_file(client, ctx, auth, spec_json(gz, inst, "1m", LOWER))["state"] == "completed"
    assert read_bars(ctx.market_db, inst, "1m", "import:b.csv.gz").num_rows == 3

    pq_path = tmp_path / "b.parquet"
    duckdb.sql(
        "COPY (SELECT TIMESTAMP '2024-03-01 15:30:00' + i * INTERVAL 1 MINUTE AS time, "
        "100.0 + i AS open, 102.0 + i AS high, 99.0 AS low, 101.0 AS close, 5.0 AS volume "
        f"FROM range(5) t(i)) TO '{pq_path}' (FORMAT parquet)"
    )
    spec = spec_json(pq_path, inst, "1m", LOWER, tz="Europe/Berlin")
    assert import_file(client, ctx, auth, spec)["state"] == "completed"
    bars = read_bars(ctx.market_db, inst, "1m", "import:b.parquet")
    assert bars.num_rows == 5
    assert bars.column("ts")[0].as_py().isoformat() == "2024-03-01T14:30:00+00:00"


def test_import_isolated_from_provider(
    client: TestClient, ctx: EngineContext, auth: dict[str, str]
) -> None:
    inst = add_instrument(ctx, "AAPL", "equity")
    ts = seed_bars(ctx, inst, "1D", "alpaca:iex", 4, step=86_400_000, t0=1_709_272_800_000)
    before = read_bars(ctx.market_db, inst, "1D", "alpaca:iex")
    cov_before = ctx.coverage.get(inst)
    rec = import_file(client, ctx, auth, spec_json(OK, inst, "1D", FULL_VOL, tz="America/New_York"))
    assert rec["state"] == "completed"
    assert ts  # seeded
    assert read_bars(ctx.market_db, inst, "1D", "alpaca:iex").equals(before)
    cov = {c.source: c for c in ctx.coverage.get(inst)}
    assert cov["alpaca:iex"] == cov_before[0]
    assert cov["alpaca:iex"].is_primary and not cov[source_of(OK)].is_primary


def test_equity_bars_outside_every_session_are_na(
    client: TestClient, ctx: EngineContext, auth: dict[str, str], tmp_path: Path
) -> None:
    """The same label as provider bars (regular|pre|post|na), never 'closed'."""
    f = tmp_path / "aapl_30m.csv"
    f.write_text(
        "t,o,h,l,c,v\n"
        "2024-03-01 02:00:00,10,11,9,10.5,100\n"  # before the pre-market opens
        "2024-03-02 10:00:00,10,11,9,10.5,100\n"  # a Saturday
        "2024-03-01 10:00:00,10,11,9,10.5,100\n"  # regular
    )
    inst = add_instrument(ctx, "AAPL", "equity")
    mapping = {"ts": "t", "open": "o", "high": "h", "low": "l", "close": "c", "volume": "v"}
    import_file(client, ctx, auth, spec_json(f, inst, "30m", mapping, tz="America/New_York"))
    bars = read_bars(ctx.market_db, inst, "30m", source_of(f))
    assert bars.column("session").to_pylist() == ["na", "regular", "na"]


def test_commit_fails_cleanly_when_the_instrument_vanished(
    client: TestClient, ctx: EngineContext, auth: dict[str, str]
) -> None:
    inst = add_instrument(ctx, "BTC", "crypto")
    task_id = start_import(client, ctx, auth, spec_json(BERLIN, inst, "1m", LOWER))
    wait_state(client, ctx, task_id, "awaiting_confirmation")
    ctx.instruments.delete(inst)  # behind the queue's back
    assert client.post(f"/tasks/{task_id}/commit", headers=auth).status_code == 200
    rec = wait_state(client, ctx, task_id, "completed", "failed")
    assert rec["state"] == "failed" and rec["error"]["code"] == "instruments.not_found"
    assert read_bars(ctx.market_db, inst, "1m", source_of(BERLIN)).num_rows == 0
    assert ctx.coverage.get(inst) == []


def test_delete_cancels_an_import_awaiting_confirmation(
    client: TestClient, ctx: EngineContext, auth: dict[str, str]
) -> None:
    inst = add_instrument(ctx, "BTC", "crypto")
    task_id = start_import(client, ctx, auth, spec_json(BERLIN, inst, "1m", LOWER))
    wait_state(client, ctx, task_id, "awaiting_confirmation")
    r = client.delete(f"/instruments/{inst}?confirm=true", headers=auth)
    assert r.status_code == 200, r.text
    assert ctx.queue.get(task_id).state == "cancelled"
    r = client.post(f"/tasks/{task_id}/commit", headers=auth)
    assert (r.status_code, r.json()["code"]) == (409, "task.not_awaiting_confirmation")


def test_commit_rules_and_cancel_cleans_staging(
    client: TestClient, ctx: EngineContext, auth: dict[str, str]
) -> None:
    inst = add_instrument(ctx, "BTC", "crypto")
    task_id = start_import(client, ctx, auth, spec_json(BERLIN, inst, "1m", LOWER))
    wait_state(client, ctx, task_id, "awaiting_confirmation")
    assert ctx.rm.snapshot()["used_mb"] == 0  # the lease is not held while waiting
    assert len(staging_tables(ctx)) == 2
    assert client.post(f"/tasks/{task_id}/pause", headers=auth).status_code == 409
    assert client.post(f"/tasks/{task_id}/cancel", headers=auth).status_code == 200
    wait_state(client, ctx, task_id, "cancelled")
    for _ in range(100):
        if not staging_tables(ctx):
            break
        time.sleep(0.01)
    assert staging_tables(ctx) == []
    assert read_bars(ctx.market_db, inst, "1m", source_of(BERLIN)).num_rows == 0
    r = client.post(f"/tasks/{task_id}/commit", headers=auth)
    assert (r.status_code, r.json()["code"]) == (409, "task.not_awaiting_confirmation")
    r = client.post("/tasks/nope/commit", headers=auth)
    assert r.status_code == 404


def test_failure_drops_staging(
    client: TestClient, ctx: EngineContext, auth: dict[str, str], tmp_path: Path
) -> None:
    f = tmp_path / "junk.csv"
    f.write_text("t,o,h,l,c\nx,y,z,w,v\n")
    inst = add_instrument(ctx, "BTC", "crypto")
    mapping = {"ts": "t", "open": "o", "high": "h", "low": "l", "close": "c"}
    task_id = start_import(client, ctx, auth, spec_json(f, inst, "1m", mapping))
    rec = wait_state(client, ctx, task_id, "failed")
    assert rec["error"]["code"] == "import.no_valid_rows"
    assert staging_tables(ctx) == []


def test_orphan_staging_dropped_at_start(ctx: EngineContext) -> None:
    def work(conn: duckdb.DuckDBPyConnection) -> None:
        conn.execute("CREATE TABLE stg_deadbeef AS SELECT 1 AS x")
        conn.execute("CREATE TABLE stg_deadbeef_iss AS SELECT 1 AS x")
        conn.execute("CREATE TABLE stgx AS SELECT 1 AS x")  # not ours (no underscore)

    ctx.market_db.write(work)
    assert importer.drop_orphan_staging(ctx.market_db) == 2
    assert staging_tables(ctx) == ["stgx"]


def test_publishes_data_updated(
    client: TestClient, ctx: EngineContext, auth: dict[str, str]
) -> None:
    inst = add_instrument(ctx, "BTC", "crypto")
    assert client.portal is not None
    q = client.portal.call(ctx.bus.subscribe)
    import_file(client, ctx, auth, spec_json(BERLIN, inst, "1m", LOWER, tz="Europe/Berlin"))
    events = []
    while not q.empty():
        events.append(q.get_nowait())
    updated = [e for e in events if e is not None and e["type"] == "data.updated"]
    assert len(updated) == 1
    assert updated[0]["data"] == {
        "instrument_id": inst, "tf": "1m", "source": source_of(BERLIN),
        "start_ts": 1_709_303_400_000, "end_ts": 1_709_303_400_000 + 120_000,
    }  # fmt: skip


def test_reimport_is_idempotent(
    client: TestClient, ctx: EngineContext, auth: dict[str, str]
) -> None:
    inst = add_instrument(ctx, "BTC", "crypto")
    body = spec_json(BERLIN, inst, "1m", LOWER, tz="Europe/Berlin")
    import_file(client, ctx, auth, body)
    rec = import_file(client, ctx, auth, body)
    assert rec["result"]["committed"] == {"inserted": 0, "updated": 0, "unchanged": 3}
    assert read_bars(ctx.market_db, inst, "1m", source_of(BERLIN)).num_rows == 3


def test_export_roundtrip_parquet(
    client: TestClient, ctx: EngineContext, auth: dict[str, str], tmp_path: Path
) -> None:
    inst = add_instrument(ctx, "AAPL", "equity")
    seed_bars(ctx, inst, "1h", "alpaca:iex", 6)
    ctx.coverage.upsert_from_bars(inst, "1h", "alpaca:iex", volume_scope="consolidated",
                                  turnover_kind="none")  # fmt: skip
    dest = tmp_path / "out" / "aapl.parquet"
    dest.parent.mkdir()
    dest.write_bytes(b"old")  # overwriting is allowed
    r = client.post(
        "/export",
        json={"instrument_id": inst, "tf": "1h", "fmt": "parquet", "dest": str(dest)},
        headers=auth,
    )
    assert r.status_code == 200, r.text
    rec = wait_state(client, ctx, r.json()["id"], "completed", "failed")
    assert rec["state"] == "completed", rec["error"]
    assert rec["result"] == {"path": str(dest), "rows": 6, "source": "alpaca:iex"}
    assert (
        pq.read_table(dest)
        .cast(BAR_SCHEMA)
        .equals(read_bars(ctx.market_db, inst, "1h", "alpaca:iex"))
    )
    prov = json.loads(provenance_path(dest).read_text())
    assert prov["source"] == "alpaca:iex" and prov["rows"] == 6
    assert prov["instrument"]["symbol"] == "AAPL" and prov["coverage"]["bar_count"] == 6
    assert prov["engine_version"] and prov["exported_at"] and prov["prices"] == "raw"
    assert sorted(p.name for p in dest.parent.iterdir()) == [
        "aapl.parquet", "aapl.parquet.provenance.json",
    ]  # fmt: skip
    audit = ctx.app_db.execute("SELECT detail FROM audit_log WHERE kind = 'export'")
    assert len(audit) == 1


def test_export_csv_window_and_reimport(
    client: TestClient, ctx: EngineContext, auth: dict[str, str], tmp_path: Path
) -> None:
    inst = add_instrument(ctx, "BTC", "crypto")
    ts = seed_bars(ctx, inst, "1m", "binance", 10, step=60_000, session="na")
    dest = tmp_path / "btc.csv"
    out = export_bars(ctx.market_db, inst, "1m", "binance", ts[2], ts[4], "csv", dest)
    assert out == dest
    lines = dest.read_text().splitlines()
    assert lines[0].split(",")[:2] == ["ts", "open"] and len(lines) == 4  # 3 bars, inclusive
    assert lines[1].split(",")[0].endswith("Z")
    # an exported CSV imports straight back
    mapping = {"ts": "ts", "open": "open", "high": "high", "low": "low", "close": "close",
               "volume": "volume"}  # fmt: skip
    assert (
        import_file(client, ctx, auth, spec_json(dest, inst, "1m", mapping))["state"] == "completed"
    )
    back = read_bars(ctx.market_db, inst, "1m", "import:btc.csv")
    want = read_bars(ctx.market_db, inst, "1m", "binance", start=ts[2], end=ts[4])
    assert back.select(["ts", "open", "close"]).equals(want.select(["ts", "open", "close"]))


def test_export_errors(
    ctx: EngineContext, client: TestClient, auth: dict[str, str], tmp_path: Path
) -> None:
    inst = add_instrument(ctx, "BTC", "crypto")
    r = client.post(
        "/export", json={"instrument_id": inst, "tf": "1m", "dest": "rel.csv"}, headers=auth
    )
    assert (r.status_code, r.json()["code"]) == (422, "export.bad_destination")
    out = tmp_path / "out"
    out.mkdir()
    dest = out / "x.csv"
    r = client.post(
        "/export", json={"instrument_id": inst, "tf": "1m", "dest": str(dest)}, headers=auth
    )
    rec = wait_state(client, ctx, r.json()["id"], "failed")
    assert rec["error"]["code"] == "export.no_data"
    assert list(out.iterdir()) == []  # no half-written files


@pytest.mark.slow
async def test_import_memory_economy(ctx: EngineContext, tmp_path: Path) -> None:
    await ctx.apply_profile("economy")
    big = tmp_path / "big.csv"
    duckdb.sql(
        "COPY (SELECT strftime(TIMESTAMP '2020-01-01 00:00:00' + i * INTERVAL 1 MINUTE, "
        "'%Y-%m-%d %H:%M:%S') AS time, 100 + (i % 50) * 0.1 AS open, 101 + (i % 50) * 0.1 AS high, "
        "99 + (i % 50) * 0.1 AS low, 100.5 + (i % 50) * 0.1 AS close, 10 + i % 7 AS volume "
        f"FROM range(1000000) t(i)) TO '{big}' (FORMAT csv, HEADER)"
    )
    inst = add_instrument(ctx, "BTC", "crypto")
    pid = os.getpid()
    base = phys_footprint(pid) or 0
    peak = base
    stop = threading.Event()

    def sample() -> None:
        nonlocal peak
        while not stop.is_set():
            peak = max(peak, phys_footprint(pid) or 0)
            stop.wait(0.05)

    sampler = threading.Thread(target=sample, daemon=True)
    sampler.start()
    try:
        spec = spec_json(big, inst, "1m", LOWER)
        size = importer.prepare_import(ctx.market_db, ImportSpec.model_validate(spec))
        task_id = ctx.queue.submit(
            "import_file", spec, "background", importer.import_estimate(size)
        )

        async def until(*states: str) -> None:
            for _ in range(60_000):
                if ctx.queue.get(task_id).state in states:
                    return
                await asyncio.sleep(0.01)
            raise AssertionError(ctx.queue.get(task_id).state)

        await until("awaiting_confirmation", "failed")
        assert ctx.queue.get(task_id).state == "awaiting_confirmation", ctx.queue.get(task_id).error
        ctx.queue.confirm(task_id)
        await until("completed", "failed")
        assert ctx.queue.get(task_id).state == "completed"
    finally:
        stop.set()
        sampler.join()
    rows = read_bars(ctx.market_db, inst, "1m", "import:big.csv", limit=10)
    assert rows.num_rows == 10
    assert ctx.coverage.get(inst)[0].bar_count == 1_000_000
    growth_mb = (peak - base) / 2**20
    assert growth_mb < 2560, f"peak footprint grew by {growth_mb:.0f} MB"


def test_drop_staging_runs_off_the_event_loop(
    client: TestClient, ctx: EngineContext, auth: dict[str, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    assert client.portal is not None
    loop_thread = client.portal.call(threading.get_ident)
    seen: list[int] = []
    real = importer.drop_staging

    def spy(db: Any, stg: str) -> None:
        seen.append(threading.get_ident())
        real(db, stg)

    monkeypatch.setattr(importer, "drop_staging", spy)
    inst = add_instrument(ctx, "BTC", "crypto")
    import_file(client, ctx, auth, spec_json(BERLIN, inst, "1m", LOWER))
    assert seen and loop_thread not in seen


def test_duplicate_ts_across_page_boundary_is_flagged(
    client: TestClient, ctx: EngineContext, auth: dict[str, str], tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:  # fmt: skip
    from quantora_engine.resources.manager import Lease

    monkeypatch.setattr(Lease, "batch_rows", property(lambda self: 2))
    f = tmp_path / "dup.csv"
    f.write_text(
        "t,o,h,l,c,v\n"
        "2024-03-01 10:00:00,1,2,1,1.5,5\n"
        "2024-03-01 10:01:00,1,2,1,1.5,5\n"
        "2024-03-01 10:01:00,1,2,1,1.6,5\n"  # same time, lands first in page 2
        "2024-03-01 10:02:00,1,2,1,1.5,5\n"
    )
    inst = add_instrument(ctx, "BTC", "crypto")
    mapping = {"ts": "t", "open": "o", "high": "h", "low": "l", "close": "c", "volume": "v"}
    rec = import_file(client, ctx, auth, spec_json(f, inst, "1m", mapping))
    assert rec["result"]["issues_by_kind"] == {"duplicate_in_source": 1}
    with ctx.market_db.cursor() as cur:
        n = cur.execute(
            "SELECT count(*) FROM data_issues WHERE kind = 'duplicate_in_source'"
        ).fetchone()
    assert n == (1,)
    bars = read_bars(ctx.market_db, inst, "1m", source_of(f))
    assert bars.column("close").to_pylist() == [1.5, 1.6, 1.5]  # last copy wins, flagged


def test_unmapped_volume_is_recorded_in_data(
    client: TestClient, ctx: EngineContext, auth: dict[str, str], tmp_path: Path
) -> None:
    f = tmp_path / "novol.csv"
    f.write_text("t,o,h,l,c\n2024-03-01 10:00:00,1,2,1,1.5\n2024-03-01 10:01:00,1,2,1,1.5\n")
    inst = add_instrument(ctx, "BTC", "crypto")
    mapping = {"ts": "t", "open": "o", "high": "h", "low": "l", "close": "c"}
    import_file(client, ctx, auth, spec_json(f, inst, "1m", mapping))
    with ctx.market_db.cursor() as cur:
        rows = cur.execute(
            "SELECT kind, epoch_ms(ts_start), epoch_ms(ts_end), detail FROM data_issues "
            "WHERE source = ?",
            [source_of(f)],
        ).fetchall()
    assert [(r[0], r[2] - r[1]) for r in rows] == [("missing_volume", 60_000)]
    assert "no volume" in rows[0][3]
    assert ctx.coverage.get(inst)[0].notes == "volume_not_in_file"


def test_lease_reacquired_with_original_estimate_after_confirm(
    client: TestClient, ctx: EngineContext, auth: dict[str, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    held: list[int] = []
    real = importer.commit_import

    async def spy(*args: Any, **kwargs: Any) -> Any:
        held.append(ctx.rm.snapshot()["used_mb"])
        return await real(*args, **kwargs)

    monkeypatch.setattr(importer, "commit_import", spy)
    inst = add_instrument(ctx, "BTC", "crypto")
    task_id = start_import(client, ctx, auth, spec_json(BERLIN, inst, "1m", LOWER))
    wait_state(client, ctx, task_id, "awaiting_confirmation")
    assert ctx.rm.snapshot()["used_mb"] == 0
    client.post(f"/tasks/{task_id}/commit", headers=auth)
    wait_state(client, ctx, task_id, "completed")
    assert held == [importer.import_estimate(BERLIN.stat().st_size).memory_mb]
