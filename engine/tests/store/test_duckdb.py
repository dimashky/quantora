import subprocess
import sys
import threading
import time
from datetime import UTC, datetime
from importlib import resources
from pathlib import Path

import duckdb
import pytest

from quantora_engine.core.errors import EngineError, MigrationFailed, ShuttingDown
from quantora_engine.store.duckdb import MarketDB

MARKET_MIGRATIONS = Path(str(resources.files("quantora_engine.store") / "migrations" / "market"))
TABLES = {
    "instruments",
    "bars",
    "corporate_actions",
    "coverage",
    "data_issues",
    "symbol_universe",
    "schema_version",
}


def _open(tmp_path: Path, migrations: Path = MARKET_MIGRATIONS) -> MarketDB:
    return MarketDB.open(tmp_path / "market.duckdb", tmp_path / "tmp", migrations)


def _version(db: MarketDB) -> int:
    with db.cursor() as cur:
        row = cur.execute("SELECT MAX(version) FROM schema_version").fetchone()
    assert row is not None
    return int(row[0])


@pytest.fixture
def migrations(tmp_path: Path) -> Path:
    target = tmp_path / "migrations"
    target.mkdir()
    (target / "001_init.sql").write_text((MARKET_MIGRATIONS / "001_init.sql").read_text())
    return target


def test_schema_created(tmp_path: Path) -> None:
    db = _open(tmp_path)
    with db.cursor() as cur:
        names = {r[0] for r in cur.execute("SELECT table_name FROM duckdb_tables()").fetchall()}
    assert TABLES <= names
    assert _version(db) == 4
    assert not list(tmp_path.glob("*.bak"))
    db.close()


def test_previous_overnight_equity_bars_are_reclassified(tmp_path: Path, migrations: Path) -> None:
    for version in ("002_coverage_error_detail.sql", "003_coverage_history_floor.sql"):
        (migrations / version).write_text((MARKET_MIGRATIONS / version).read_text())
    db = _open(tmp_path, migrations)
    with db.cursor() as cur:
        cur.execute("""
            INSERT INTO instruments (symbol, asset_class, provider, provider_symbol)
            VALUES ('AAPL', 'equity', 'alpaca', 'AAPL'), ('BTC', 'crypto', 'binance', 'BTC')
        """)
        cur.execute("""
            INSERT INTO bars
            SELECT i, '1m', 'fixture', TIMESTAMPTZ '2026-12-07 02:00:00+00',
                   1, 2, 0.5, 1.5, 10, NULL, NULL, NULL, 'na', now()
            FROM (VALUES (1), (2)) AS ids(i)
        """)
        cur.execute("""
            INSERT INTO bars VALUES
            (1, '1m', 'fixture', TIMESTAMPTZ '2026-12-25 03:00:00+00',
             1, 2, 0.5, 1.5, 10, NULL, NULL, NULL, 'na', now())
        """)
    db.close()
    sql = "004_overnight_bar_tags.sql"
    (migrations / sql).write_text((MARKET_MIGRATIONS / sql).read_text())
    db = _open(tmp_path, migrations)
    with db.cursor() as cur:
        rows = cur.execute("SELECT session FROM bars ORDER BY instrument_id, ts").fetchall()
        assert rows == [("overnight",), ("na",), ("na",)]
    db.close()


def test_schema_behaviour(tmp_path: Path) -> None:
    db = _open(tmp_path)

    def work(cur: duckdb.DuckDBPyConnection) -> None:
        cur.execute(
            "INSERT INTO instruments (symbol, asset_class, provider, provider_symbol) "
            "VALUES ('AAPL', 'equity', 'alpaca', 'AAPL')"
        )
        cur.execute("INSERT INTO coverage (instrument_id, timeframe, source) VALUES (1, '1D', 's')")
        ts = datetime(2024, 1, 2, 14, 30, tzinfo=UTC)
        cur.execute(
            "INSERT INTO bars VALUES (1, '1D', 's', ?, 1, 2, 0.5, 1.5, 10, NULL, NULL, NULL, "
            "'regular', ?)",
            [ts, ts],
        )
        cur.execute(
            "INSERT INTO data_issues (instrument_id, timeframe, source, kind) VALUES "
            "(1, '1D', 's', 'gap')"
        )

    db.write(work)
    with db.cursor() as cur:
        assert cur.execute("SELECT id FROM instruments").fetchone() == (1,)
        assert cur.execute("SELECT id FROM data_issues").fetchone() == (1,)
        row = cur.execute("SELECT ts FROM bars").fetchone()
        assert row is not None and row[0] == datetime(2024, 1, 2, 14, 30, tzinfo=UTC)
        assert row[0].utcoffset().total_seconds() == 0
        with pytest.raises(duckdb.ConstraintException):
            cur.execute(
                "INSERT INTO coverage (instrument_id, timeframe, source) VALUES (1, '1D', 's')"
            )
    db.close()


def test_apply_limits(tmp_path: Path) -> None:
    db = _open(tmp_path)
    db.apply_limits(1024, 2)
    with db.cursor() as cur:
        mem = cur.execute("SELECT current_setting('memory_limit')").fetchone()
        threads = cur.execute("SELECT current_setting('threads')").fetchone()
    assert mem == ("976.5 MiB",)
    assert threads == (2,)
    db.close()


def test_writer_lane_serializes(tmp_path: Path) -> None:
    db = _open(tmp_path)
    with db.cursor() as cur:
        cur.execute("CREATE TABLE t (n INTEGER)")
    errors: list[BaseException] = []

    def worker(k: int) -> None:
        try:
            for i in range(1000):
                db.write(lambda cur, i=i: cur.execute("INSERT INTO t VALUES (?)", [k * 1000 + i]))
        except BaseException as exc:
            errors.append(exc)

    threads = [threading.Thread(target=worker, args=(k,)) for k in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert errors == []
    with db.cursor() as cur:
        assert cur.execute("SELECT count(*) FROM t").fetchone() == (4000,)
    db.close()


def test_write_rolls_back_on_error(tmp_path: Path) -> None:
    db = _open(tmp_path)
    with db.cursor() as cur:
        cur.execute("CREATE TABLE t (n INTEGER)")

    def boom(cur: duckdb.DuckDBPyConnection) -> None:
        cur.execute("INSERT INTO t VALUES (1)")
        raise RuntimeError("boom")

    with pytest.raises(RuntimeError):
        db.write(boom)
    with db.cursor() as cur:
        assert cur.execute("SELECT count(*) FROM t").fetchone() == (0,)
    db.write(lambda cur: cur.execute("INSERT INTO t VALUES (2)"))
    db.close()


def test_limits_wait_for_running_query(tmp_path: Path) -> None:
    db = _open(tmp_path)
    holding = threading.Event()
    release = threading.Event()
    done = threading.Event()

    def hold() -> None:
        with db.cursor() as cur:
            cur.execute("SELECT 1")
            holding.set()
            release.wait(5)

    holder = threading.Thread(target=hold)
    holder.start()
    assert holding.wait(5)

    def limit() -> None:
        db.apply_limits(1024, 2)
        done.set()

    limiter = threading.Thread(target=limit)
    limiter.start()
    assert not done.wait(0.3)
    release.set()
    assert done.wait(5)
    holder.join()
    limiter.join()
    db.close()


def test_backup_on_migration(tmp_path: Path, migrations: Path) -> None:
    _open(tmp_path, migrations).close()
    (migrations / "002_x.sql").write_text("CREATE TABLE x (a INTEGER);")
    db = _open(tmp_path, migrations)
    assert (tmp_path / "market.duckdb.pre-v2.bak").exists()
    assert _version(db) == 2
    db.close()


def test_failed_migration_leaves_db(tmp_path: Path, migrations: Path) -> None:
    _open(tmp_path, migrations).close()
    # Parses fine, fails at runtime after the first statement has run.
    (migrations / "002_bad.sql").write_text(
        "CREATE TABLE half (a INTEGER);\nINSERT INTO no_such_table VALUES (1);\n"
    )
    with pytest.raises(MigrationFailed) as err:
        _open(tmp_path, migrations)
    assert err.value.code == "store.migration_failed"
    assert (tmp_path / "market.duckdb.pre-v2.bak").exists()
    assert err.value.hint is not None
    assert f"A backup was saved at {tmp_path / 'market.duckdb.pre-v2.bak'}." in err.value.hint
    (migrations / "002_bad.sql").unlink()
    db = _open(tmp_path, migrations)
    assert _version(db) == 1
    with db.cursor() as cur:
        assert cur.execute(
            "SELECT count(*) FROM duckdb_tables() WHERE table_name = 'half'"
        ).fetchone() == (0,)
    db.close()


def test_nested_cursor_while_limit_pending(tmp_path: Path) -> None:
    db = _open(tmp_path)
    holding = threading.Event()
    go = threading.Event()
    nested_ok = threading.Event()

    def hold() -> None:
        with db.cursor():
            holding.set()
            go.wait(5)
            with db.cursor() as inner:  # must not wait on the pending limit
                inner.execute("SELECT 1")
                nested_ok.set()

    holder = threading.Thread(target=hold)
    holder.start()
    assert holding.wait(5)
    limiter = threading.Thread(target=lambda: db.apply_limits(1024, 2))
    limiter.start()
    time.sleep(0.2)  # let apply_limits set its pending flag
    go.set()
    assert nested_ok.wait(5)
    holder.join(5)
    limiter.join(5)
    assert not holder.is_alive() and not limiter.is_alive()
    db.close()


def test_apply_limits_inside_cursor_raises(tmp_path: Path) -> None:
    db = _open(tmp_path)
    with db.cursor(), pytest.raises(RuntimeError, match="holds a cursor"):
        db.apply_limits(1024, 2)
    db.close()


def test_nested_write_raises(tmp_path: Path) -> None:
    db = _open(tmp_path)
    with pytest.raises(RuntimeError, match="inside another write"):
        db.write(lambda cur: db.write(lambda inner: None))
    db.write(lambda cur: cur.execute("SELECT 1"))  # lane still usable
    db.close()


def test_counter_released_after_exception(tmp_path: Path) -> None:
    db = _open(tmp_path)
    with pytest.raises(ValueError), db.cursor():
        raise ValueError("boom")
    done = threading.Event()
    t = threading.Thread(target=lambda: (db.apply_limits(1024, 2), done.set()))
    t.start()
    assert done.wait(5)
    t.join()
    db.close()


def test_unique_keys(tmp_path: Path) -> None:
    db = _open(tmp_path)
    ins = (
        "INSERT INTO instruments (symbol, asset_class, provider, provider_symbol) "
        "VALUES ('A', 'equity', 'alpaca', 'A')"
    )
    act = "INSERT INTO corporate_actions VALUES (1, DATE '2020-08-31', 'split', 4, NULL, 's')"
    with db.cursor() as cur:
        cur.execute(ins)
        cur.execute(act)
        with pytest.raises(duckdb.ConstraintException):
            cur.execute(ins)
        with pytest.raises(duckdb.ConstraintException):
            cur.execute(act)
    db.close()


# -- shutdown: interrupting thread-bound queries, bounded close/checkpoint/limits ---------

SLOW_SQL = "SELECT count(*) FROM range(100000000000) a"  # minutes unless interrupted


def _run_slow_query(db: MarketDB, started: threading.Event, errors: list[BaseException]) -> None:
    try:
        with db.cursor() as cur:
            started.set()
            cur.execute(SLOW_SQL)
    except BaseException as exc:
        errors.append(exc)


def test_interrupt_all_stops_running_queries_and_refuses_new_cursors(tmp_path: Path) -> None:
    db = _open(tmp_path)
    started = threading.Event()
    errors: list[BaseException] = []
    worker = threading.Thread(target=_run_slow_query, args=(db, started, errors))
    worker.start()
    assert started.wait(5)
    time.sleep(0.2)  # inside the query
    begun = time.monotonic()
    db.interrupt_all()
    worker.join(5)
    assert not worker.is_alive()
    assert time.monotonic() - begun < 2.0
    assert len(errors) == 1 and isinstance(errors[0], duckdb.InterruptException)
    with pytest.raises(ShuttingDown), db.cursor():
        pass
    db.close()


def test_close_is_bounded_while_a_query_runs(tmp_path: Path) -> None:
    db = _open(tmp_path)
    started = threading.Event()
    errors: list[BaseException] = []
    worker = threading.Thread(target=_run_slow_query, args=(db, started, errors), daemon=True)
    worker.start()
    assert started.wait(5)
    time.sleep(0.2)
    begun = time.monotonic()
    closer = threading.Thread(target=db.close, kwargs={"timeout": 0.5}, daemon=True)
    closer.start()
    closer.join(3)
    assert not closer.is_alive(), "close() waited for the running query"
    assert time.monotonic() - begun < 1.5
    worker.join(5)
    assert not worker.is_alive()


def test_checkpoint_skips_when_the_writer_is_busy(tmp_path: Path) -> None:
    db = _open(tmp_path)
    writing, release = threading.Event(), threading.Event()

    def slow_write(cur: duckdb.DuckDBPyConnection) -> None:
        writing.set()
        release.wait(10)

    writer = threading.Thread(target=db.write, args=(slow_write,), daemon=True)
    writer.start()
    assert writing.wait(5)
    result: list[bool] = []
    checker = threading.Thread(
        target=lambda: result.append(db.checkpoint(timeout=0.2)), daemon=True
    )
    begun = time.monotonic()
    checker.start()
    checker.join(3)
    try:
        assert not checker.is_alive(), "checkpoint() waited for the writer"
        assert time.monotonic() - begun < 1.0
        assert result == [False]
    finally:
        release.set()
        writer.join(5)
    assert db.checkpoint() is True
    db.close()


def test_apply_limits_times_out_and_keeps_the_old_limits(tmp_path: Path) -> None:
    db = _open(tmp_path)
    db.apply_limits(2048, 4)
    holding, release = threading.Event(), threading.Event()

    def hold() -> None:
        with db.cursor() as cur:
            cur.execute("SELECT 1")
            holding.set()
            release.wait(10)

    holder = threading.Thread(target=hold, daemon=True)
    holder.start()
    assert holding.wait(5)
    result: list[bool] = []
    limiter = threading.Thread(
        target=lambda: result.append(db.apply_limits(1024, 2, timeout=0.3)), daemon=True
    )
    begun = time.monotonic()
    limiter.start()
    limiter.join(3)
    try:
        assert not limiter.is_alive(), "apply_limits() waited for the running query"
        assert time.monotonic() - begun < 1.5
        assert result == [False]
        with db.cursor() as cur:  # reads are not stalled afterwards
            threads = cur.execute("SELECT current_setting('threads')").fetchone()
        assert threads == (4,)  # the old limits are kept
    finally:
        release.set()
        holder.join(5)
    assert db.apply_limits(1024, 2) is True
    db.close()


def test_never_installs_or_autoloads_extensions(tmp_path: Path) -> None:
    db = _open(tmp_path)
    with db.cursor() as cur:
        row = cur.execute(
            "SELECT current_setting('autoinstall_known_extensions'), "
            "current_setting('autoload_known_extensions')"
        ).fetchone()
    assert row == (False, False)
    db.close()


def test_open_locked_by_another_process_is_store_locked(tmp_path: Path) -> None:
    path = tmp_path / "market.duckdb"
    _open(tmp_path).close()
    holder = subprocess.Popen(
        [sys.executable, "-c",
         f"import duckdb, sys, time\nc = duckdb.connect({str(path)!r})\n"
         "print('locked', flush=True)\ntime.sleep(60)"],
        stdout=subprocess.PIPE, text=True,
    )  # fmt: skip
    try:
        assert holder.stdout is not None and holder.stdout.readline() == "locked\n"
        with pytest.raises(EngineError) as info:
            _open(tmp_path)
        assert info.value.code == "store.locked"
        assert "another" in info.value.message
        assert info.value.hint
    finally:
        holder.kill()
        holder.wait(5)
        if holder.stdout is not None:
            holder.stdout.close()


def test_open_unreadable_file_is_store_unavailable(tmp_path: Path) -> None:
    (tmp_path / "market.duckdb").write_bytes(b"this is not a database" * 1000)
    with pytest.raises(EngineError) as info:
        _open(tmp_path)
    assert info.value.code == "store.unavailable"
    assert info.value.hint
