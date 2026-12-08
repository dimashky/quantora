"""Migration 005 adds model tables on top of a populated version-4 database."""

import shutil
from pathlib import Path

from quantora_engine.store.migrate import backup_path
from quantora_engine.store.sqlite import DEFAULT_MIGRATIONS, AppDB


def test_migration_005_on_populated_004(tmp_path: Path) -> None:
    partial = tmp_path / "migrations"
    partial.mkdir()
    for path in sorted(DEFAULT_MIGRATIONS.glob("*.sql")):
        version = path.name.split("_", 1)[0]
        if version.isdigit() and int(version) >= 5:
            continue
        shutil.copy(path, partial / path.name)
    db_path = tmp_path / "app.sqlite"
    db = AppDB.open(db_path, partial)
    db.execute("INSERT INTO settings (key, value) VALUES ('kept', '1')")
    db.close()
    shutil.copy(DEFAULT_MIGRATIONS / "005_models.sql", partial / "005_models.sql")
    db = AppDB.open(db_path, partial)
    rows = db.execute("SELECT name FROM sqlite_master WHERE type = 'table'")
    tables = {row["name"] for row in rows}
    assert {"model_installs", "model_backend_stats"} <= tables
    assert db.execute("SELECT value FROM settings WHERE key = 'kept'")[0]["value"] == "1"
    assert backup_path(db_path, 5).is_file()
    db.close()
