from importlib import resources
from pathlib import Path

import duckdb
import numpy as np
import pyarrow as pa
import pytest

from quantora_engine.analysis.cache import AnalysisCache, ChunkKey, StoredChunk
from quantora_engine.store.duckdb import CACHE_SCHEMA_VERSION, MarketDB

MARKET_MIGRATIONS = Path(str(resources.files("quantora_engine.store") / "migrations" / "market"))


@pytest.fixture
def db(tmp_path: Path):  # type: ignore[no-untyped-def]
    d = MarketDB.open(tmp_path / "market.duckdb", tmp_path / "tmp", MARKET_MIGRATIONS)
    d.attach_cache(tmp_path / "cache" / "analysis.duckdb", CACHE_SCHEMA_VERSION)
    yield d
    d.close()


def key(start: int = 0, iid: int = 1, spec: str = "sma:20") -> ChunkKey:
    return ChunkKey(iid, "1h", "alpaca", "raw", "regular", spec, start)


def chunk(n: int = 100, chain: int = 7, seed: int = 0) -> StoredChunk:
    rng = np.random.default_rng(seed)
    vals = pa.table({"v": rng.standard_normal(n), "w": rng.standard_normal(n)})
    return StoredChunk(chain, n, vals, {"k": [1.5, float("nan")], "n": 3})


def test_put_get_roundtrip_bit_exact(db: MarketDB) -> None:
    cache = AnalysisCache(db, lambda: 512)
    c = chunk(1000)
    c.chain_key = 2**64 - 1
    cache.put(key(), c)
    got = cache.get(key())
    assert got is not None
    assert got.chain_key == 2**64 - 1 and got.n_rows == 1000
    assert got.values.equals(c.values)
    assert got.values.column("v").to_numpy().tobytes() == c.values.column("v").to_numpy().tobytes()
    assert got.state["k"][0] == 1.5 and got.state["k"][1] != got.state["k"][1]
    assert got.state["n"] == 3
    assert cache.get(key(1)) is None


def test_get_keys_returns_only_stored(db: MarketDB) -> None:
    cache = AnalysisCache(db, lambda: 512)
    cache.put(key(0), chunk(chain=10))
    cache.put(key(4096), chunk(chain=11))
    cache.put(key(8192, spec="other"), chunk(chain=12))
    cache.put(key(8192, iid=2), chunk(chain=13))
    assert cache.get_keys(key(0), [0, 4096, 8192, 12288]) == {0: 10, 4096: 11}
    assert cache.get_keys(key(0), []) == {}


def test_eviction_lru_under_cap(db: MarketDB) -> None:
    cache = AnalysisCache(db, lambda: 1)  # 1 MB; a chunk of 20k rows is about 320 KB
    for i in range(6):
        cache.put(key(i), chunk(20_000, seed=i))
        assert cache.size_bytes() <= 1_048_576
    present = set(cache.get_keys(key(0), list(range(6))))
    assert 0 not in present and 5 in present  # oldest gone, newest kept
    assert present == set(range(min(present), 6))  # least recently used go first


def test_read_recency_survives_next_put_eviction(db: MarketDB) -> None:
    cache = AnalysisCache(db, lambda: 1)
    cache.put(key(0), chunk(25_000, seed=1))
    cache.put(key(1), chunk(25_000, seed=2))
    assert cache.get(key(0)) is not None  # remembered, flushed by the next put
    cache.put(key(2), chunk(25_000, seed=3))
    assert set(cache.get_keys(key(0), [0, 1, 2])) == {0, 2}
    assert cache.size_bytes() <= 1_048_576


def test_get_hit_performs_no_cache_write(db: MarketDB) -> None:
    cache = AnalysisCache(db, lambda: 512)
    cache.put(key(0), chunk())
    calls: list[int] = []
    original = db.cache_write
    db.cache_write = lambda fn: (calls.append(1), original(fn))[1]  # type: ignore[method-assign]
    assert cache.get(key(0)) is not None
    assert cache.get(key(0)) is not None
    assert calls == []
    cache.flush_touches()
    assert len(calls) == 1  # one transaction for the whole batch


def test_failing_flush_does_not_fail_put_or_get(db: MarketDB) -> None:
    cache = AnalysisCache(db, lambda: 512)
    cache.put(key(0), chunk())
    original = db.cache_write
    state = {"fail": True}

    def flaky(fn):  # type: ignore[no-untyped-def]
        if state["fail"]:
            state["fail"] = False
            raise duckdb.IOException("disk full")
        return original(fn)

    db.cache_write = flaky  # type: ignore[method-assign]
    assert cache.get(key(0)) is not None
    cache.put(key(1), chunk())  # the flush fails first, then the put goes through
    assert set(cache.get_keys(key(0), [0, 1])) == {0, 1}
    cache.flush_touches()  # nothing left: the failed batch was dropped


def test_clear_and_drop_instrument(db: MarketDB) -> None:
    cache = AnalysisCache(db, lambda: 512)
    cache.put(key(0, iid=1), chunk())
    cache.put(key(1, iid=1), chunk())
    cache.put(key(0, iid=2), chunk())
    assert cache.drop_instrument(1) == 2
    assert cache.get(key(0, iid=2)) is not None
    assert cache.clear() == 1
    assert cache.size_bytes() == 0


def test_get_links_returns_key_and_state_md5(db: MarketDB) -> None:
    import hashlib

    from quantora_engine.analysis.kernels.state import encode_state

    cache = AnalysisCache(db, lambda: 512)
    c = chunk(chain=21)
    cache.put(key(0), c)
    md5 = hashlib.md5(encode_state(c.state).encode()).hexdigest()
    assert cache.get_links(key(0), [0, 4096]) == {0: (21, md5)}
    assert cache.get_links(key(0), []) == {}


def test_payload_is_stored_uncompressed(db: MarketDB) -> None:
    """Point fetches of a ZSTD-compressed BLOB took ~46 ms against ~0.3 ms uncompressed, so the
    payload column must stay uncompressed (guards the cache DDL; `CACHE_SCHEMA_VERSION` 2)."""
    cache = AnalysisCache(db, lambda: 512)
    for i in range(300):  # compressible values, as indicator output is (warm-up NaNs, repeats)
        vals = pa.table({"v": np.round(np.cumsum(np.ones(4096)), 1), "w": np.zeros(4096)})
        cache.put(key(i * 4096), StoredChunk(i, 4096, vals, {}))
    with db.cursor() as cur:
        cur.execute("CHECKPOINT ac")
        rows = cur.execute(
            "SELECT DISTINCT compression FROM pragma_storage_info('ac.chunks') "
            "WHERE column_name = 'payload' AND segment_type = 'BLOB'"
        ).fetchall()
    assert CACHE_SCHEMA_VERSION >= 2
    assert rows and {str(r[0]).lower() for r in rows} == {"uncompressed"}
