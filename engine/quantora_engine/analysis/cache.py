"""The analysis cache: indicator chunks in the attached `ac` catalog (a separate file).

Values are stored as Arrow IPC bytes and the carried kernel state as JSON text. Nothing here
is precious: a chunk that is missing or evicted is recomputed."""

import io
import time
from collections.abc import Callable
from dataclasses import dataclass

import duckdb
import pyarrow as pa
import pyarrow.ipc as ipc

from quantora_engine.analysis.kernels.state import State, decode_state, encode_state
from quantora_engine.store.duckdb import CACHE_SCHEMA_VERSION, MarketDB

__all__ = ["CACHE_SCHEMA_VERSION", "AnalysisCache", "ChunkKey", "StoredChunk"]

_MB = 1_048_576
_EVICT_TO = 0.9  # an eviction pass frees down to this share of the cap


@dataclass(frozen=True)
class ChunkKey:
    instrument_id: int
    tf: str
    source: str
    adjust: str
    sessions: str
    spec_key: str
    chunk_start: int


@dataclass
class StoredChunk:
    chain_key: int  # unsigned 64-bit
    n_rows: int
    values: pa.Table
    state: State


_KEY_WHERE = (
    "instrument_id = ? AND tf = ? AND source = ? AND adjust = ? AND sessions = ? AND spec_key = ?"
)


def _base(k: ChunkKey) -> list[object]:
    return [k.instrument_id, k.tf, k.source, k.adjust, k.sessions, k.spec_key]


def _to_ipc(table: pa.Table) -> bytes:
    sink = io.BytesIO()
    with ipc.new_stream(sink, table.schema) as writer:
        writer.write_table(table)
    return sink.getvalue()


def _from_ipc(raw: bytes) -> pa.Table:
    return ipc.open_stream(io.BytesIO(raw)).read_all()


class AnalysisCache:
    def __init__(self, db: MarketDB, cap_mb: Callable[[], int]) -> None:
        self._db = db
        self._cap_mb = cap_mb
        self._last = 0

    def _tick(self) -> int:
        """A strictly increasing recency stamp (ns clock; never repeats within the process)."""
        self._last = max(time.time_ns(), self._last + 1)
        return self._last

    def get_keys(self, base: ChunkKey, starts: list[int]) -> dict[int, int]:
        """chunk_start -> stored chain_key for the starts present. Reads no payloads."""
        if not starts:
            return {}
        with self._db.cursor() as cur:
            rows = cur.execute(
                f"SELECT chunk_start, chain_key FROM ac.chunks WHERE {_KEY_WHERE} "
                "AND list_contains(?, chunk_start)",
                [*_base(base), list(starts)],
            ).fetchall()
        return {int(r[0]): int(r[1]) for r in rows}

    def get(self, key: ChunkKey) -> StoredChunk | None:
        where = f"{_KEY_WHERE} AND chunk_start = ?"
        args = [*_base(key), key.chunk_start]
        with self._db.cursor() as cur:
            row = cur.execute(
                f"SELECT chain_key, n_rows, payload, state FROM ac.chunks WHERE {where}", args
            ).fetchone()
        if row is None:
            return None
        stamp = self._tick()
        self._db.cache_write(
            lambda c: c.execute(f"UPDATE ac.chunks SET last_used = ? WHERE {where}", [stamp, *args])
        )
        return StoredChunk(int(row[0]), int(row[1]), _from_ipc(bytes(row[2])), decode_state(row[3]))

    def put(self, key: ChunkKey, chunk: StoredChunk) -> None:
        payload = _to_ipc(chunk.values)
        state = encode_state(chunk.state)
        size = len(payload) + len(state)
        stamp = self._tick()
        cap = max(0, int(self._cap_mb())) * _MB

        def work(cur: duckdb.DuckDBPyConnection) -> None:
            cur.execute(
                "INSERT OR REPLACE INTO ac.chunks VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                [
                    *_base(key), key.chunk_start, chunk.chain_key, chunk.n_rows,
                    payload, state, size, stamp,
                ],
            )  # fmt: skip
            total = int(
                cur.execute("SELECT coalesce(sum(bytes), 0) FROM ac.chunks").fetchall()[0][0]
            )
            if total <= cap:
                return
            target = int(cap * _EVICT_TO)
            victims = cur.execute(
                "SELECT instrument_id, tf, source, adjust, sessions, spec_key, chunk_start, bytes "
                "FROM ac.chunks ORDER BY last_used"
            ).fetchall()
            doomed: list[list[object]] = []
            for v in victims:
                if total <= target:
                    break
                doomed.append(list(v[:7]))
                total -= int(v[7])
            if doomed:
                cur.executemany(
                    f"DELETE FROM ac.chunks WHERE {_KEY_WHERE} AND chunk_start = ?", doomed
                )

        self._db.cache_write(work)

    def clear(self) -> int:
        def work(cur: duckdb.DuckDBPyConnection) -> int:
            n = int(cur.execute("SELECT count(*) FROM ac.chunks").fetchall()[0][0])
            cur.execute("DELETE FROM ac.chunks")
            return n

        return self._db.cache_write(work)

    def drop_instrument(self, instrument_id: int) -> int:
        def work(cur: duckdb.DuckDBPyConnection) -> int:
            n = int(
                cur.execute(
                    "SELECT count(*) FROM ac.chunks WHERE instrument_id = ?", [instrument_id]
                ).fetchall()[0][0]
            )
            cur.execute("DELETE FROM ac.chunks WHERE instrument_id = ?", [instrument_id])
            return n

        return self._db.cache_write(work)

    def size_bytes(self) -> int:
        with self._db.cursor() as cur:
            return int(
                cur.execute("SELECT coalesce(sum(bytes), 0) FROM ac.chunks").fetchall()[0][0]
            )
