import threading
from importlib import resources
from pathlib import Path

import duckdb
import pytest

from quantora_engine.core.errors import ShuttingDown, StoreUnavailable
from quantora_engine.store.duckdb import CACHE_SCHEMA_VERSION, MarketDB

MARKET_MIGRATIONS = Path(str(resources.files("quantora_engine.store") / "migrations" / "market"))


def _open(tmp_path: Path) -> MarketDB:
    return MarketDB.open(tmp_path / "market.duckdb", tmp_path / "tmp", MARKET_MIGRATIONS)


def _cache_file(tmp_path: Path) -> Path:
    return tmp_path / "cache" / "analysis.duckdb"


def _version(db: MarketDB) -> int:
    with db.cursor() as cur:
        return int(cur.execute("SELECT max(schema_version) FROM ac.meta").fetchall()[0][0])


def _put_row(db: MarketDB) -> None:
    db.cache_write(lambda c: c.execute("INSERT INTO ac.chunks (instrument_id, tf, source, adjust, "
        "sessions, spec_key, chunk_start, chain_key, n_rows, payload, state, bytes, last_used) "
        "VALUES (1,'1h','s','raw','all','k',0,1,1,'\\x00'::BLOB,'{}',1,1)"))  # fmt: skip


def _rows(db: MarketDB) -> int:
    with db.cursor() as cur:
        return int(cur.execute("SELECT count(*) FROM ac.chunks").fetchall()[0][0])


def test_attach_creates_file_and_catalog(tmp_path: Path) -> None:
    db = _open(tmp_path)
    db.attach_cache(_cache_file(tmp_path), CACHE_SCHEMA_VERSION)
    assert _cache_file(tmp_path).exists()
    assert _version(db) == CACHE_SCHEMA_VERSION
    assert _rows(db) == 0
    db.close()


def test_version_mismatch_recreates_empty(tmp_path: Path) -> None:
    db = _open(tmp_path)
    db.attach_cache(_cache_file(tmp_path), 1)
    _put_row(db)
    assert _rows(db) == 1
    db.close()
    db = _open(tmp_path)
    db.attach_cache(_cache_file(tmp_path), 2)
    assert _version(db) == 2
    assert _rows(db) == 0
    db.close()
    db = _open(tmp_path)  # same version: kept
    db.attach_cache(_cache_file(tmp_path), 2)
    _put_row(db)
    db.close()
    db = _open(tmp_path)
    db.attach_cache(_cache_file(tmp_path), 2)
    assert _rows(db) == 1
    db.close()


def test_corrupt_file_is_replaced_not_fatal(tmp_path: Path) -> None:
    f = _cache_file(tmp_path)
    f.parent.mkdir(parents=True)
    f.write_bytes(b"this is not a duckdb file" * 100)
    db = _open(tmp_path)
    db.attach_cache(f, CACHE_SCHEMA_VERSION)
    assert _version(db) == CACHE_SCHEMA_VERSION
    assert _rows(db) == 0
    db.close()


def test_cache_write_does_not_block_on_market_write_lock(tmp_path: Path) -> None:
    db = _open(tmp_path)
    db.attach_cache(_cache_file(tmp_path), CACHE_SCHEMA_VERSION)
    holding, release = threading.Event(), threading.Event()

    def hold(_cur: duckdb.DuckDBPyConnection) -> None:
        holding.set()
        release.wait(10)

    t = threading.Thread(target=lambda: db.write(hold))
    t.start()
    assert holding.wait(5)
    done = threading.Event()

    def cache() -> None:
        _put_row(db)
        done.set()

    c = threading.Thread(target=cache)
    c.start()
    finished = done.wait(5)
    release.set()
    t.join()
    c.join()
    assert finished
    assert _rows(db) == 1
    db.close()


def test_cache_write_rolls_back_and_refuses_after_close(tmp_path: Path) -> None:
    db = _open(tmp_path)
    db.attach_cache(_cache_file(tmp_path), CACHE_SCHEMA_VERSION)

    def boom(cur: duckdb.DuckDBPyConnection) -> None:
        cur.execute("DELETE FROM ac.chunks")
        _ = 1 / 0

    with pytest.raises(ZeroDivisionError):
        db.cache_write(boom)
    db.interrupt_all()
    with pytest.raises(ShuttingDown):
        _put_row(db)
    db.close()


def _limit(db: MarketDB) -> str:
    with db.cursor() as cur:
        return str(cur.execute("SELECT current_setting('memory_limit')").fetchall()[0][0])


def test_limits_apply_to_attached_catalog(tmp_path: Path) -> None:
    db = _open(tmp_path)
    db.attach_cache(_cache_file(tmp_path), CACHE_SCHEMA_VERSION)
    _put_row(db)
    assert db.apply_limits(256, 2) is True  # between queries, with the cache attached
    assert _limit(db).startswith("244.")  # 256 MB seen from a fresh cursor (instance-wide)
    # Write and read a payload through the attached catalog under the new limit.
    db.cache_write(
        lambda c: c.execute(
            "UPDATE ac.chunks SET payload = (SELECT string_agg('x', '') FROM range(1000000))::BLOB,"
            " last_used = 2"
        )
    )
    with db.cursor() as cur:
        row = cur.execute("SELECT last_used, octet_length(payload) FROM ac.chunks").fetchall()[0]
    assert row == (2, 1_000_000)
    # The limit changes again while the catalog stays attached and holds data.
    assert db.apply_limits(512, 2) is True
    assert _limit(db).startswith("488.")
    assert _rows(db) == 1
    db.close()


def test_second_attach_is_a_noop(tmp_path: Path) -> None:
    db = _open(tmp_path)
    db.attach_cache(_cache_file(tmp_path), 1)
    _put_row(db)
    db.attach_cache(_cache_file(tmp_path), 2)  # would recreate if it were not guarded
    assert _version(db) == 1
    assert _rows(db) == 1
    db.close()


def test_detach_failure_keeps_the_file(tmp_path: Path) -> None:
    db = _open(tmp_path)
    db.attach_cache(_cache_file(tmp_path), 1)
    db.close()
    db = _open(tmp_path)
    real = db.conn

    class Proxy:
        def execute(self, sql: str, *a: object) -> object:
            if sql.startswith("DETACH"):
                raise duckdb.Error("cannot detach")
            return real.execute(sql, *a)

    db.conn = Proxy()  # type: ignore[assignment]
    with pytest.raises(StoreUnavailable):
        db.attach_cache(_cache_file(tmp_path), 2)  # mismatch -> reset -> detach fails
    assert _cache_file(tmp_path).exists()
    db.conn = real
    db.close()
