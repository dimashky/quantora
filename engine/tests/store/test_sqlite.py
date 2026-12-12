import sqlite3
from datetime import UTC, datetime, timedelta
from importlib import resources
from pathlib import Path

import pytest

from quantora_engine.core.errors import EngineError, MigrationFailed
from quantora_engine.store.assistant import AssistantStore
from quantora_engine.store.migrate import run_migrations
from quantora_engine.store.sqlite import AppDB, AuditEntry

APP_MIGRATIONS = Path(str(resources.files("quantora_engine.store") / "migrations" / "app"))


def _version(db: AppDB) -> int:
    return int(db.execute("SELECT MAX(version) AS v FROM schema_version")[0]["v"])


@pytest.fixture
def migrations(tmp_path: Path) -> Path:
    target = tmp_path / "migrations"
    target.mkdir()
    (target / "001_init.sql").write_text((APP_MIGRATIONS / "001_init.sql").read_text())
    return target


def test_packaged_migrations_are_found() -> None:
    assert (APP_MIGRATIONS / "001_init.sql").is_file()


def test_migrates_fresh_db(tmp_path: Path) -> None:
    db = AppDB.open(tmp_path / "app.sqlite", APP_MIGRATIONS)
    assert _version(db) == 14
    mode = db.execute("PRAGMA journal_mode")[0][0]
    assert mode == "wal"
    assert not list(tmp_path.glob("*.bak"))
    db.close()


def test_manual_drawings_migration_preserves_assistant_drawings(
    tmp_path: Path, migrations: Path
) -> None:
    for source in sorted(APP_MIGRATIONS.glob("0*.sql"))[:11]:
        (migrations / source.name).write_text(source.read_text())
    path = tmp_path / "app.sqlite"
    db = AppDB.open(path, migrations)
    original = AssistantStore(db).add_drawing(
        instrument_id=1,
        tf="1h",
        shape="hline",
        points=[{"price": 20.0}],
        label="AI level",
        session_id=None,
        evidence_ids=[],
    )
    db.close()
    migrated = AppDB.open(path, APP_MIGRATIONS)
    try:
        assert _version(migrated) == 14
        assert (tmp_path / "app.sqlite.pre-v12.bak").exists()
        assert AssistantStore(migrated).drawings(1, "1h") == [original]
        assert migrated.execute("SELECT * FROM manual_drawings") == []
    finally:
        migrated.close()


def test_manual_drawing_color_migration_defaults_existing_drawings(
    tmp_path: Path, migrations: Path
) -> None:
    for source in sorted(APP_MIGRATIONS.glob("0*.sql"))[:12]:
        (migrations / source.name).write_text(source.read_text())
    path = tmp_path / "app.sqlite"
    db = AppDB.open(path, migrations)
    db.execute(
        "INSERT INTO manual_drawings (instrument_id, tf, id, shape, anchors_json)"
        " VALUES (1, '1h', 'old', 'level', ?)",
        ('[{"price":50}]',),
    )
    db.close()

    migrated = AppDB.open(path, APP_MIGRATIONS)
    try:
        assert (tmp_path / "app.sqlite.pre-v13.bak").exists()
        assert [
            dict(row)
            for row in migrated.execute("SELECT id, color, anchors_json FROM manual_drawings")
        ] == [{"id": "old", "color": "cyan", "anchors_json": '[{"price":50}]'}]
    finally:
        migrated.close()


def test_manual_drawing_label_migration_defaults_existing_drawings(
    tmp_path: Path, migrations: Path
) -> None:
    for source in sorted(APP_MIGRATIONS.glob("0*.sql"))[:13]:
        (migrations / source.name).write_text(source.read_text())
    path = tmp_path / "app.sqlite"
    db = AppDB.open(path, migrations)
    db.execute(
        "INSERT INTO manual_drawings (instrument_id, tf, id, shape, anchors_json, color)"
        " VALUES (1, '1h', 'old', 'level', ?, 'purple')",
        ('[{"price":50}]',),
    )
    db.close()

    migrated = AppDB.open(path, APP_MIGRATIONS)
    try:
        assert (tmp_path / "app.sqlite.pre-v14.bak").exists()
        assert [
            dict(row) for row in migrated.execute("SELECT id, color, label FROM manual_drawings")
        ] == [{"id": "old", "color": "purple", "label": ""}]
    finally:
        migrated.close()


def test_backup_before_migration(tmp_path: Path, migrations: Path) -> None:
    path = tmp_path / "app.sqlite"
    AppDB.open(path, migrations).close()
    (migrations / "002_x.sql").write_text("CREATE TABLE x (a INTEGER);")
    db = AppDB.open(path, migrations)
    assert (tmp_path / "app.sqlite.pre-v2.bak").exists()
    assert _version(db) == 2
    db.close()


def test_failed_migration_leaves_db(tmp_path: Path, migrations: Path) -> None:
    path = tmp_path / "app.sqlite"
    db = AppDB.open(path, migrations)
    db.set_setting("keep", 1)
    db.close()
    (migrations / "002_bad.sql").write_text("CREATE TABLE half (a INTEGER);\nTHIS IS NOT SQL;\n")
    with pytest.raises(MigrationFailed) as err:
        AppDB.open(path, migrations)
    assert err.value.code == "store.migration_failed"
    assert "syntax error" in err.value.message
    assert (tmp_path / "app.sqlite.pre-v2.bak").exists()
    # The app shows this path: the hint names the backup in full.
    assert err.value.hint == (
        f"Your data was left unchanged. A backup was saved at {tmp_path / 'app.sqlite.pre-v2.bak'}."
    )
    (migrations / "002_bad.sql").unlink()
    db = AppDB.open(path, migrations)
    assert _version(db) == 1
    assert db.get_setting("keep", 0) == 1
    assert not db.execute("SELECT name FROM sqlite_master WHERE name = 'half'")
    db.close()


def test_settings_roundtrip(tmp_path: Path) -> None:
    db = AppDB.open(tmp_path / "app.sqlite", APP_MIGRATIONS)
    value = {"a": [1, 2, {"b": None}], "c": "x"}
    db.set_setting("k", value)
    assert db.get_setting("k", {}) == value
    db.set_setting("k", 5)
    assert db.get_setting("k", 0) == 5
    assert db.get_setting("missing", "dflt") == "dflt"
    db.close()


def test_tx_rolls_back_on_error(tmp_path: Path) -> None:
    db = AppDB.open(tmp_path / "app.sqlite", APP_MIGRATIONS)
    with pytest.raises(RuntimeError), db.tx() as conn:
        conn.execute("INSERT INTO settings VALUES ('a', '1')")
        raise RuntimeError("boom")
    assert db.execute("SELECT * FROM settings") == []
    db.close()


def test_audit_prune(tmp_path: Path) -> None:
    db = AppDB.open(tmp_path / "app.sqlite", APP_MIGRATIONS)
    old = (datetime.now(UTC) - timedelta(days=181)).isoformat()
    db.execute("INSERT INTO audit_log (ts, kind, action) VALUES (?, 'k', 'old')", (old,))
    db.audit("k", "new", "t", {"n": 1})
    assert db.prune_audit(180) == 1
    rows = db.execute("SELECT action, target, detail FROM audit_log")
    assert [r["action"] for r in rows] == ["new"]
    assert rows[0]["detail"] == '{"n": 1}'
    db.close()


def test_multiple_statements_on_one_line(tmp_path: Path, migrations: Path) -> None:
    path = tmp_path / "app.sqlite"
    AppDB.open(path, migrations).close()
    (migrations / "002_two.sql").write_text(
        "CREATE TABLE a (x TEXT); INSERT INTO a VALUES ('a;b'); CREATE TABLE b (y);\n"
    )
    db = AppDB.open(path, migrations)
    assert _version(db) == 2
    assert db.execute("SELECT x FROM a")[0]["x"] == "a;b"
    assert db.execute("SELECT name FROM sqlite_master WHERE name = 'b'")
    db.close()


def test_backup_failure_is_migration_failed(migrations: Path) -> None:
    (migrations / "002_x.sql").write_text("SELECT 1;")

    class Target:
        applied = False

        def get_version(self) -> int:
            return 1

        def backup(self, version: int) -> Path:
            raise OSError("disk full")

        def apply(self, version: int, sql: str) -> None:
            self.applied = True

    target = Target()
    with pytest.raises(MigrationFailed) as err:
        run_migrations(migrations, target)
    assert err.value.code == "store.migration_failed"
    assert "disk full" in err.value.message
    assert not target.applied


def test_set_settings_with_audit_is_atomic(tmp_path: Path) -> None:
    db = AppDB.open(tmp_path / "app.sqlite", APP_MIGRATIONS)
    db.set_settings({"a": 1}, audit=AuditEntry("settings", "update", detail={"changes": {"a": 1}}))
    rows = db.execute("SELECT kind, action, detail FROM audit_log")
    assert [(r["kind"], r["action"], r["detail"]) for r in rows] == [
        ("settings", "update", '{"changes": {"a": 1}}')
    ]
    # An audit row that can't be written rolls the settings write back too.
    with pytest.raises(TypeError):
        db.set_settings({"a": 2}, audit=AuditEntry("settings", "update", detail={"x": object()}))
    assert db.get_setting("a", 0) == 1
    assert len(db.execute("SELECT * FROM audit_log")) == 1
    db.close()


def test_failed_commit_rolls_back_so_later_writes_work(tmp_path: Path) -> None:
    db = AppDB.open(tmp_path / "app.sqlite", APP_MIGRATIONS)
    db.execute("CREATE TABLE parent (id INTEGER PRIMARY KEY)")
    db.execute(
        "CREATE TABLE child (pid INTEGER REFERENCES parent (id) DEFERRABLE INITIALLY DEFERRED)"
    )
    with pytest.raises(sqlite3.IntegrityError), db.tx() as conn:
        conn.execute("INSERT INTO child VALUES (42)")  # only fails at COMMIT
    assert db.execute("SELECT * FROM child") == []
    db.audit("k", "after")  # the connection isn't wedged in the failed transaction
    assert [r["action"] for r in db.execute("SELECT action FROM audit_log")] == ["after"]
    db.close()


def test_open_unreadable_file_is_store_unavailable(tmp_path: Path) -> None:
    (tmp_path / "app.sqlite").write_bytes(b"this is not a database" * 1000)
    with pytest.raises(EngineError) as info:
        AppDB.open(tmp_path / "app.sqlite", APP_MIGRATIONS)
    assert info.value.code == "store.unavailable"
    assert info.value.hint
