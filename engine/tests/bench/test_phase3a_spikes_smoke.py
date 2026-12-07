"""Phase 3A spike scripts exist and refuse the real data folder."""

import importlib.util
import os
import sys
from pathlib import Path

import pytest

BENCH = Path(__file__).parents[2] / "bench" / "phase3a"
SCRIPTS = (
    "spike1_metadata",
    "spike1_cpu",
    "spike2_memory",
    "spike3_contract",
    "spike4_protocol",
    "spike5_alternative",
    "spike6_baselines",
)


def _load(name: str):
    if str(BENCH) not in sys.path:
        sys.path.insert(0, str(BENCH))
    path = BENCH / f"{name}.py"
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_spike_scripts_refuse_the_real_data_dir(monkeypatch: pytest.MonkeyPatch) -> None:
    common = _load("common")
    real = Path.home() / "Library" / "Application Support" / "Quantora"
    monkeypatch.setenv("QUANTORA_DATA_DIR", str(real))
    with pytest.raises(RuntimeError, match="real data"):
        common.refuse_real_data_dir()
    monkeypatch.delenv("QUANTORA_DATA_DIR", raising=False)
    with pytest.raises(RuntimeError, match="QUANTORA_DATA_DIR"):
        common.refuse_real_data_dir()


def test_spike_scripts_exist() -> None:
    for name in SCRIPTS:
        module = _load(name)
        assert callable(module.main)


def test_throwaway_root_is_outside_the_repo(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    common = _load("common")
    monkeypatch.setenv("QUANTORA_DATA_DIR", str(tmp_path))
    root = common.throwaway_root()
    repo = Path(__file__).resolve().parents[3]
    assert root.exists()
    assert repo not in root.parents
    assert "Application Support" not in str(root)
    assert os.environ["HF_HOME"].startswith(str(root))
