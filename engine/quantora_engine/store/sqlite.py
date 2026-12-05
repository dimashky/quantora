"""App database (SQLite): settings, watchlists, tasks and the audit log."""

import json
import sqlite3
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, TypeVar

from quantora_engine.core.errors import StoreUnavailable
from quantora_engine.store.migrate import copy_backup, run_migrations

T = TypeVar("T")

DEFAULT_MIGRATIONS = Path(__file__).parent / "migrations" / "app"


def _split_statements(sql: str) -> Iterator[str]:
    """Split on statement boundaries (not lines); sqlite decides when a `;` ends one."""
    start = 0
    for i, ch in enumerate(sql):
        if ch == ";" and sqlite3.complete_statement(sql[start : i + 1]):
            yield sql[start : i + 1]
            start = i + 1
    if sql[start:].strip():
        yield sql[start:]


def _open_error(path: Path, exc: sqlite3.Error) -> StoreUnavailable:
    if "database is locked" in str(exc).lower():
        return StoreUnavailable(
            "Quantora's settings database is in use by another program.",
            hint="Quit any other running copy of Quantora, then open it again.",
            code="store.locked",
        )
    return StoreUnavailable(
        f"Quantora couldn't open its settings database ({path.name}).",
        hint="Check that the disk is available and not full, then open Quantora again.",
    )


@dataclass(frozen=True)
class AuditEntry:
    kind: str
    action: str
    target: str = ""
    detail: dict[str, Any] | None = None


def _insert_audit(conn: sqlite3.Connection, entry: AuditEntry) -> None:
    detail = json.dumps(entry.detail) if entry.detail is not None else None
    conn.execute(
        "INSERT INTO audit_log (ts, kind, action, target, detail) VALUES (?, ?, ?, ?, ?)",
        (datetime.now(UTC).isoformat(), entry.kind, entry.action, entry.target, detail),
    )


class AppDB:
    def __init__(self, path: Path, conn: sqlite3.Connection) -> None:
        self.path = path
        self.conn = conn
        self._lock = threading.RLock()

    @classmethod
    def open(cls, path: Path, migrations_dir: Path) -> "AppDB":
        """Open (and migrate) the database. Raises `StoreUnavailable` (`store.locked` when
        another process holds it) instead of a raw sqlite3 error."""
        try:
            # isolation_level=None: we issue BEGIN/COMMIT ourselves so DDL is transactional.
            conn = sqlite3.connect(path, check_same_thread=False, isolation_level=None)
        except sqlite3.Error as exc:
            raise _open_error(path, exc) from exc
        try:
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA journal_mode=WAL")
            conn.execute("PRAGMA foreign_keys=ON")
            db = cls(path, conn)
            run_migrations(migrations_dir, _SqliteTarget(db))
        except sqlite3.Error as exc:
            conn.close()
            raise _open_error(path, exc) from exc
        except BaseException:
            conn.close()
            raise
        return db

    def close(self) -> None:
        with self._lock:
            self.conn.close()

    def execute(self, sql: str, params: tuple[Any, ...] | dict[str, Any] = ()) -> list[sqlite3.Row]:
        with self._lock:
            return self.conn.execute(sql, params).fetchall()

    @contextmanager
    def tx(self) -> Iterator[sqlite3.Connection]:
        """Run a block atomically; commits on success, rolls back on error."""
        with self._lock:
            self.conn.execute("BEGIN IMMEDIATE")
            try:
                yield self.conn
            except BaseException:
                self.conn.execute("ROLLBACK")
                raise
            try:
                self.conn.execute("COMMIT")
            except BaseException:
                # A failed COMMIT (e.g. a deferred constraint) leaves the transaction open;
                # end it so later writes don't fail with "transaction within a transaction".
                if self.conn.in_transaction:
                    self.conn.execute("ROLLBACK")
                raise

    def get_setting(self, key: str, default: T) -> T:
        rows = self.execute("SELECT value FROM settings WHERE key = ?", (key,))
        if not rows:
            return default
        return json.loads(rows[0]["value"])  # type: ignore[no-any-return]

    def set_setting(self, key: str, value: object) -> None:
        self.set_settings({key: value})

    def set_settings(self, values: dict[str, object], audit: "AuditEntry | None" = None) -> None:
        """Write several settings atomically, plus an optional audit row in the same tx."""
        with self.tx() as conn:
            conn.executemany(
                "INSERT INTO settings (key, value) VALUES (?, ?) "
                "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                [(key, json.dumps(value)) for key, value in values.items()],
            )
            if audit is not None:
                _insert_audit(conn, audit)

    def audit(
        self, kind: str, action: str, target: str = "", detail: dict[str, Any] | None = None
    ) -> None:
        with self.tx() as conn:
            _insert_audit(conn, AuditEntry(kind, action, target, detail))

    def prune_audit(self, days: int) -> int:
        cutoff = (datetime.now(UTC) - timedelta(days=days)).isoformat()
        with self.tx() as conn:
            return conn.execute("DELETE FROM audit_log WHERE ts < ?", (cutoff,)).rowcount


class _SqliteTarget:
    def __init__(self, db: AppDB) -> None:
        self._db = db

    def get_version(self) -> int:
        exists = self._db.execute(
            "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'schema_version'"
        )
        if not exists:
            return 0
        rows = self._db.execute("SELECT MAX(version) AS v FROM schema_version")
        return int(rows[0]["v"] or 0)

    def backup(self, version: int) -> Path:
        with self._db._lock:
            self._db.conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
            return copy_backup(self._db.path, version)

    def apply(self, version: int, sql: str) -> None:
        with self._db.tx() as conn:
            for statement in _split_statements(sql):
                conn.execute(statement)
            conn.execute("DELETE FROM schema_version")
            conn.execute("INSERT INTO schema_version (version) VALUES (?)", (version,))
