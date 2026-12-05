"""Database-agnostic migration runner shared by the SQLite and DuckDB stores.

Migrations are ordered `NNN_name.sql` files. The runner asks a `MigrationTarget` for the
current version, backs the database up before each migration, and applies each migration
in a single transaction. If one fails, the database keeps its previous version.
"""

import re
import shutil
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from quantora_engine.core.errors import MigrationFailed

_NAME = re.compile(r"^(\d{3})_[A-Za-z0-9_]+\.sql$")


class MigrationTarget(Protocol):
    def get_version(self) -> int:
        """Current schema version; 0 for a database with no schema yet."""

    def backup(self, version: int) -> Path:
        """Save a copy of the database before migration `version` is applied; return its path."""

    def apply(self, version: int, sql: str) -> None:
        """Run `sql` and record `version`, atomically (one transaction)."""


@dataclass(frozen=True)
class Migration:
    version: int
    path: Path

    def sql(self) -> str:
        return self.path.read_text(encoding="utf-8")


def discover(migrations_dir: Path) -> list[Migration]:
    found: list[Migration] = []
    for path in sorted(migrations_dir.glob("*.sql")):
        match = _NAME.match(path.name)
        if match is None:
            raise MigrationFailed(
                f"Migration file {path.name} is not named like 001_name.sql.",
                hint="Rename the file so it starts with a three-digit version number.",
            )
        found.append(Migration(int(match.group(1)), path))
    versions = [m.version for m in found]
    if versions != list(range(1, len(versions) + 1)):
        raise MigrationFailed(
            "Migration files are missing or numbered out of order.",
            hint="Version numbers must run 001, 002, 003 with no gaps or repeats.",
        )
    return found


def backup_path(db_file: Path, version: int) -> Path:
    return db_file.with_name(f"{db_file.name}.pre-v{version}.bak")


def copy_backup(db_file: Path, version: int) -> Path:
    target = backup_path(db_file, version)
    shutil.copy2(db_file, target)
    return target


def run_migrations(
    migrations_dir: Path,
    target: MigrationTarget,
) -> int:
    """Apply every pending migration in order and return the resulting version."""
    migrations = discover(migrations_dir)
    current = target.get_version()
    if current > len(migrations):
        raise MigrationFailed(
            f"This data was written by a newer version of Quantora (schema v{current}).",
            hint="Update Quantora, or restore a backup made by this version.",
        )
    fresh = current == 0  # a brand-new database has nothing worth backing up
    for migration in migrations[current:]:
        backup: Path | None = None
        if not fresh:
            try:
                backup = target.backup(migration.version)
            except Exception as exc:
                raise MigrationFailed(
                    f"Could not back up the database before updating it: {exc}",
                    hint="Free up some disk space and try again. Your data was left unchanged.",
                ) from exc
        try:
            target.apply(migration.version, migration.sql())
        except Exception as exc:
            raise MigrationFailed(
                f"Updating the database to version {migration.version} failed: {exc}",
                hint=_unchanged_hint(backup),
            ) from exc
        current = migration.version
    return current


def _unchanged_hint(backup: Path | None) -> str:
    """The app shows the backup path from this hint (`... saved at <path>.`): keep the form."""
    if backup is None:
        return "Your data was left unchanged."
    return f"Your data was left unchanged. A backup was saved at {backup}."
