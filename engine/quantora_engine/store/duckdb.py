"""Market database (DuckDB): one connection, a cursor per worker thread, one writer lane."""

import logging
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import TypeVar

import duckdb
import pyarrow as pa

from quantora_engine.core.errors import EngineError, ShuttingDown, StoreUnavailable
from quantora_engine.store.migrate import copy_backup, run_migrations

T = TypeVar("T")

log = logging.getLogger(__name__)

DEFAULT_MIGRATIONS = Path(__file__).parent / "migrations" / "market"

# DuckDB must never reach the network on its own (e.g. to fetch an extension); the ones the
# engine uses (icu, json, parquet) are built in.
_CONFIG: dict[str, str | bool | int | float | list[str]] = {
    "autoinstall_known_extensions": False,
    "autoload_known_extensions": False,
}
CACHE_SCHEMA_VERSION = 2  # bump to discard every stored analysis chunk at the next open
CACHE_ALIAS = "ac"
_CACHE_POLL_S = 0.05
LIMITS_TIMEOUT_S = 2.0  # how long a profile change may hold new queries back
_INTERRUPT_EVERY_S = 0.05


# `payload` is stored uncompressed: with ZSTD a chunk fetch took ~46 ms on the bench cache; the
# per-chunk scan cost fell from ~71 ms to ~5.5 ms (~13x) and, on a synthetic table, the fetch
# alone from 4.8 ms to 0.19 ms (~25x) (Task 11 fix). The cap counts logical bytes; the file is
# larger on disk.
_CACHE_SCHEMA = """
CREATE TABLE ac.meta (schema_version INTEGER NOT NULL);
CREATE TABLE ac.chunks (
    instrument_id BIGINT NOT NULL,
    tf VARCHAR NOT NULL,
    source VARCHAR NOT NULL,
    adjust VARCHAR NOT NULL,
    sessions VARCHAR NOT NULL,
    spec_key VARCHAR NOT NULL,
    chunk_start BIGINT NOT NULL,
    chain_key UBIGINT NOT NULL,
    n_rows BIGINT NOT NULL,
    payload BLOB USING COMPRESSION uncompressed NOT NULL,
    state VARCHAR NOT NULL,
    bytes BIGINT NOT NULL,
    last_used BIGINT NOT NULL,
    PRIMARY KEY (instrument_id, tf, source, adjust, sessions, spec_key, chunk_start)
);
"""


def _open_error(path: Path, exc: duckdb.Error) -> EngineError:
    # DuckDB's text for a file another process holds; matched exactly so that a data folder
    # whose path merely contains "lock" isn't misread.
    if isinstance(exc, duckdb.IOException) and "could not set lock on file" in str(exc).lower():
        return StoreUnavailable(
            "Quantora's market data is already open in another copy of the engine.",
            hint="Quit any other running copy of Quantora, then open it again.",
            code="store.locked",
        )
    return StoreUnavailable(
        f"Quantora couldn't open its market data ({path.name}).",
        hint="Check that the disk is available and not full, then open Quantora again.",
    )


def _overnight_23_5(conn: duckdb.DuckDBPyConnection) -> pa.Table:
    # Empty and pre-launch libraries don't need to build the exchange calendar on startup.
    rows = conn.execute("""
        SELECT EXISTS (
            SELECT 1 FROM bars WHERE session = 'na' AND ts >= TIMESTAMPTZ '2026-12-07 02:00:00+00'
        )
    """).fetchall()
    if rows[0][0]:
        from quantora_engine.data.calendar import SessionCalendar

        starts, ends = SessionCalendar.get().overnight_intervals()
        return pa.table({"start_ts": starts, "end_ts": ends})
    empty = pa.array([], type=pa.int64())
    return pa.table({"start_ts": empty, "end_ts": empty})


class MarketDB:
    def __init__(self, path: Path, conn: duckdb.DuckDBPyConnection) -> None:
        self.path = path
        self.conn = conn
        self._write_lock = threading.Lock()
        # Guards the connection handle, the active-query counter and the open cursors.
        self._state = threading.Condition()
        self._active = 0
        self._limiting = False
        self._closing = False  # interrupt_all() or close() ran: no new cursors
        self._cursors: set[duckdb.DuckDBPyConnection] = set()
        self._local = threading.local()
        self._cache_lock = threading.Lock()  # the cache catalog's own single writer lane
        self.cache_attached = False
        self._temp_dir = path.parent

    @classmethod
    def open(cls, path: Path, tmp_dir: Path, migrations_dir: Path) -> "MarketDB":
        """Open (and migrate) the database. Raises `StoreUnavailable` (`store.locked` when
        another process holds the file) instead of a raw DuckDB error."""
        try:
            conn = duckdb.connect(str(path), config=_CONFIG)
        except duckdb.Error as exc:
            raise _open_error(path, exc) from exc
        try:
            conn.execute("SET TimeZone='UTC'")  # TIMESTAMPTZ round-trips as UTC
            db = cls(path, conn)
            run_migrations(migrations_dir, _DuckTarget(db))
            tmp_dir.mkdir(parents=True, exist_ok=True)
            db._temp_dir = tmp_dir
            conn.execute("SET temp_directory = ?", [str(tmp_dir)])
        except duckdb.Error as exc:
            conn.close()
            raise _open_error(path, exc) from exc
        except BaseException:
            conn.close()
            raise
        return db

    def attach_cache(self, path: Path, schema_version: int) -> None:
        """Attach the analysis cache file as catalog `ac`. A file of another schema version,
        or one DuckDB can't read, is deleted and recreated empty: the cache holds only
        values that can be recomputed. Call once, right after `open`."""
        if self.cache_attached:
            return  # a second call must never touch (or delete) the file in use
        path.parent.mkdir(parents=True, exist_ok=True)
        if not self._try_attach(path, schema_version):
            for f in (path, path.with_name(path.name + ".wal")):
                f.unlink(missing_ok=True)
            if not self._try_attach(path, schema_version):
                raise StoreUnavailable(
                    "Quantora couldn't open its analysis cache.",
                    hint="Check that the disk is available and not full, then open Quantora again.",
                )
        self.cache_attached = True

    def _try_attach(self, path: Path, schema_version: int) -> bool:
        """True when `ac` is attached and holds `schema_version` (created when the file is new)."""
        conn = self.conn
        try:
            conn.execute(f"ATTACH '{str(path).replace(chr(39), chr(39) * 2)}' AS {CACHE_ALIAS}")
        except duckdb.Error as exc:
            if "could not set lock on file" in str(exc).lower():
                raise _open_error(path, exc) from exc  # another process owns it: don't delete
            return False
        try:
            has_meta = conn.execute(
                "SELECT 1 FROM duckdb_tables() WHERE database_name = ? AND table_name = 'meta'",
                [CACHE_ALIAS],
            ).fetchone()
            if has_meta is None:
                empty = conn.execute(
                    "SELECT count(*) FROM duckdb_tables() WHERE database_name = ?", [CACHE_ALIAS]
                ).fetchall()[0][0]
                if empty:
                    raise duckdb.Error("unknown cache layout")
                conn.execute("BEGIN")
                try:
                    conn.execute(_CACHE_SCHEMA)
                    conn.execute("INSERT INTO ac.meta VALUES (?)", [schema_version])
                except BaseException:
                    conn.execute("ROLLBACK")
                    raise
                conn.execute("COMMIT")
                return True
            row = conn.execute(f"SELECT max(schema_version) FROM {CACHE_ALIAS}.meta").fetchone()
            if row is not None and row[0] == schema_version:
                return True
        except duckdb.Error:
            log.warning("The analysis cache is unreadable; it will be rebuilt.", exc_info=True)
        try:
            conn.execute(f"DETACH {CACHE_ALIAS}")
        except duckdb.Error as exc:
            # Still attached: deleting the file under it could corrupt it.
            raise StoreUnavailable(
                "Quantora couldn't reset its analysis cache.",
                hint="Quit and reopen Quantora.",
            ) from exc
        return False

    def cache_write(
        self, fn: Callable[[duckdb.DuckDBPyConnection], T], *, lock_timeout: float | None = None
    ) -> T:
        """Run `fn` in one transaction on the cache catalog, under the cache's own writer lane
        (never the market one). Waits for that lane in short steps so shutdown can't hang;
        with `lock_timeout` it gives up (`TimeoutError`) after that many seconds."""
        if getattr(self._local, "cache_writing", False):
            raise RuntimeError("cache_write() cannot be called from inside another cache_write().")
        deadline = None if lock_timeout is None else time.monotonic() + lock_timeout
        while not self._cache_lock.acquire(timeout=_CACHE_POLL_S):
            self._check_open()
            if deadline is not None and time.monotonic() >= deadline:
                raise TimeoutError("The analysis cache writer lane stayed busy.")
        try:
            with self.cursor() as cur:
                self._local.cache_writing = True
                try:
                    cur.execute("BEGIN")
                    try:
                        result = fn(cur)
                    except BaseException:
                        try:
                            cur.execute("ROLLBACK")
                        except Exception:
                            pass  # keep the original error
                        raise
                    cur.execute("COMMIT")
                    return result
                finally:
                    self._local.cache_writing = False
        finally:
            self._cache_lock.release()

    @contextmanager
    def _in_flight(self) -> Iterator[None]:
        """Count this thread as a query in flight. Re-entrant: nested entries on a thread
        that already holds a cursor skip the pending-limit gate (else they would deadlock)."""
        depth: int = getattr(self._local, "depth", 0)
        if depth == 0:
            with self._state:
                while self._limiting and not self._closing:
                    self._state.wait()
                self._check_open()
                self._active += 1
        else:
            self._check_open()
        self._local.depth = depth + 1
        try:
            yield
        finally:
            self._local.depth = depth
            if depth == 0:
                with self._state:
                    self._active -= 1
                    self._state.notify_all()

    def _check_open(self) -> None:
        if self._closing:
            raise ShuttingDown(
                "The engine is shutting down, so the market data can't be read now.",
                hint="Try again once Quantora has restarted.",
            )

    @contextmanager
    def cursor(self) -> Iterator[duckdb.DuckDBPyConnection]:
        """A new cursor for use inside one thread; counts as a query in flight while open.
        Raises `ShuttingDown` once the database is closing."""
        with self._in_flight():
            cur = self.conn.cursor()
            with self._state:
                self._cursors.add(cur)
            try:
                cur.execute("SET TimeZone='UTC'")  # new cursors don't inherit the session zone
                yield cur
            finally:
                with self._state:
                    self._cursors.discard(cur)
                cur.close()

    def write(self, fn: Callable[[duckdb.DuckDBPyConnection], T]) -> T:
        """Run `fn` in one transaction under the single writer lock."""
        if getattr(self._local, "writing", False):
            raise RuntimeError("write() cannot be called from inside another write().")
        with self._write_lock, self.cursor() as cur:
            self._local.writing = True
            try:
                cur.execute("BEGIN")
                try:
                    result = fn(cur)
                except BaseException:
                    try:
                        cur.execute("ROLLBACK")
                    except Exception:
                        pass  # keep the original error
                    raise
                cur.execute("COMMIT")
                return result
            finally:
                self._local.writing = False

    def apply_limits(self, memory_mb: int, threads: int, timeout: float = LIMITS_TIMEOUT_S) -> bool:
        """Set memory, threads and temp dir once no query is in flight.

        New queries wait while this does, so it waits at most `timeout` seconds for the
        running ones; if they are still running then, the old limits stay (logged) and it
        returns False.
        """
        if getattr(self._local, "depth", 0) > 0:
            raise RuntimeError("apply_limits() cannot be called while this thread holds a cursor.")
        deadline = time.monotonic() + timeout
        with self._state:
            while self._limiting:  # another apply_limits is running
                if not self._state.wait(max(0.0, deadline - time.monotonic())):
                    break
            if self._limiting or self._closing:
                log.warning("DuckDB limits not changed: the database is busy or closing.")
                return False
            self._limiting = True
            try:
                idle = self._state.wait_for(
                    lambda: self._active == 0, max(0.0, deadline - time.monotonic())
                )
                if not idle:
                    log.warning(
                        "DuckDB limits not changed (%d MB, %d threads): queries were still "
                        "running after %.1f s; the previous limits stay.",
                        memory_mb,
                        threads,
                        timeout,
                    )
                    return False
                self.conn.execute(f"SET memory_limit = '{int(memory_mb)}MB'")
                self.conn.execute(f"SET threads = {int(threads)}")
                self.conn.execute("SET temp_directory = ?", [str(self._temp_dir)])
                return True
            finally:
                self._limiting = False
                self._state.notify_all()

    def interrupt_running(self) -> int:
        """Interrupt every running query (its transaction rolls back); new cursors still
        work, e.g. for a cancelled task's cleanup. Returns how many cursors were open. Safe
        from any thread; never blocks on a query."""
        with self._state:
            for cur in self._cursors:
                cur.interrupt()
            return len(self._cursors)

    def interrupt_all(self) -> int:
        """`interrupt_running()`, and refuse new cursors from now on (shutdown)."""
        with self._state:
            self._closing = True
            self._state.notify_all()  # queries waiting on a limit change give up
            return self.interrupt_running()

    def checkpoint(self, timeout: float = 0.25) -> bool:
        """Write the WAL into the database file. Skipped (False, logged) when the writer
        lane stays busy for `timeout` seconds or the checkpoint fails: the WAL keeps the
        data safe and DuckDB replays it at the next open."""
        if not self._write_lock.acquire(timeout=timeout):
            log.warning("Skipped the DuckDB checkpoint: a write was still running.")
            return False
        try:
            with self._state:
                self.conn.execute("CHECKPOINT")
            return True
        except duckdb.Error:
            log.warning("Skipped the DuckDB checkpoint: it failed.", exc_info=True)
            return False
        finally:
            self._write_lock.release()

    def close(self, timeout: float = 0.5) -> None:
        """Refuse new cursors, interrupt running queries and close within about `timeout`
        seconds. A query that won't stop is logged and left to the process exit."""
        deadline = time.monotonic() + timeout
        with self._state:
            self._closing = True
            self._state.notify_all()
            while self._active:
                self.interrupt_running()  # again: a thread may have started its next query
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    break
                self._state.wait(min(_INTERRUPT_EVERY_S, remaining))
            busy = self._active
            try:
                self.conn.close()
            except duckdb.Error:
                log.warning("Closing DuckDB failed with %d quer(ies) still running.", busy)
                return
        if busy:
            log.warning("Closed DuckDB with %d quer(ies) still running.", busy)


class _DuckTarget:
    def __init__(self, db: MarketDB) -> None:
        self._db = db

    def get_version(self) -> int:
        conn = self._db.conn
        exists = conn.execute(
            "SELECT 1 FROM duckdb_tables() WHERE table_name = 'schema_version'"
        ).fetchone()
        if exists is None:
            return 0
        row = conn.execute("SELECT MAX(version) FROM schema_version").fetchone()
        return int(row[0] or 0) if row else 0

    def backup(self, version: int) -> Path:
        self._db.conn.execute("CHECKPOINT")
        return copy_backup(self._db.path, version)

    def apply(self, version: int, sql: str) -> None:
        conn = self._db.conn
        overnight = version == 4 and "_overnight_23_5" in sql
        if overnight:
            conn.register("_overnight_23_5", _overnight_23_5(conn))
        conn.execute("BEGIN")
        try:
            conn.execute(sql)  # DuckDB runs a multi-statement string in order
            conn.execute("DELETE FROM schema_version")
            conn.execute("INSERT INTO schema_version VALUES (?)", [version])
        except BaseException:
            conn.execute("ROLLBACK")
            raise
        else:
            conn.execute("COMMIT")
        finally:
            if overnight:
                conn.unregister("_overnight_23_5")
