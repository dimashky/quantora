from pathlib import Path

import pytest

from quantora_engine.core.errors import (
    BlockedByNetworkMode,
    EngineError,
    MigrationFailed,
    NotFound,
    OverBudget,
    ProviderError,
)
from quantora_engine.core.paths import DataPaths


def test_data_dir_env_override(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("QUANTORA_DATA_DIR", str(tmp_path))
    p = DataPaths.from_env()
    assert p.root == tmp_path
    assert p.market_db == tmp_path / "market.duckdb"
    assert p.app_db == tmp_path / "app.sqlite"
    assert p.tmp == tmp_path / "tmp"
    assert p.logs == tmp_path / "logs"
    assert p.cache == tmp_path / "cache"


def test_default_dir(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("QUANTORA_DATA_DIR", raising=False)
    p = DataPaths.from_env()
    assert p.root == Path.home() / "Library" / "Application Support" / "Quantora"


def test_ensure_creates_folders(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("QUANTORA_DATA_DIR", str(tmp_path / "data"))
    p = DataPaths.from_env()
    p.ensure()
    for d in (p.root, p.tmp, p.logs, p.cache):
        assert d.is_dir()


def test_error_codes_and_status() -> None:
    assert NotFound("x").status == 404
    assert BlockedByNetworkMode("x").code == "network.blocked"
    assert BlockedByNetworkMode("x").status == 409
    assert OverBudget("x").code == "resources.over_budget"
    assert OverBudget("x").status == 422
    assert MigrationFailed("x").code == "store.migration_failed"
    assert MigrationFailed("x").status == 500
    e = ProviderError("provider.missing_credentials", "Add your key.", "Open Settings.")
    assert e.status == 502
    assert e.to_dict() == {
        "code": "provider.missing_credentials",
        "message": "Add your key.",
        "hint": "Open Settings.",
    }
    assert EngineError("a.b", "m").to_dict()["hint"] is None
    assert EngineError("a.b", "m").status == 400
