"""Pure helpers for the Phase 3B spikes."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest

BENCH = Path(__file__).resolve().parents[2] / "bench" / "phase3b"
_REAL = Path.home() / "Library" / "Application Support" / "Quantora"


def _load():
    if str(BENCH) not in sys.path:
        sys.path.insert(0, str(BENCH))
    path = BENCH / "common.py"
    spec = importlib.util.spec_from_file_location("phase3b_common", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_synthetic_ohlcv_is_deterministic_for_a_seed() -> None:
    common = _load()
    first = common.synthetic_ohlcv(32, 7)
    second = common.synthetic_ohlcv(32, 7)
    other = common.synthetic_ohlcv(32, 8)
    assert first.equals(second)
    assert not first.equals(other)
    assert list(first.columns) == ["open", "high", "low", "close", "volume"]
    assert "amount" not in first.columns


def test_flat_ohlcv_has_identical_ohlc() -> None:
    common = _load()
    flat = common.synthetic_ohlcv(16, 7, flat=True)
    assert (flat["open"] == flat["high"]).all()
    assert (flat["high"] == flat["low"]).all()
    assert (flat["low"] == flat["close"]).all()
    assert flat["open"].nunique() == 1
    assert (flat["volume"] > 0).all()


def test_refuse_real_data_dir(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    common = _load()
    monkeypatch.setenv("QUANTORA_DATA_DIR", str(_REAL))
    with pytest.raises(RuntimeError, match="real data"):
        common.refuse_real_data_dir()
    monkeypatch.delenv("QUANTORA_DATA_DIR", raising=False)
    with pytest.raises(RuntimeError, match="QUANTORA_DATA_DIR"):
        common.refuse_real_data_dir()
    monkeypatch.setenv("QUANTORA_DATA_DIR", str(tmp_path))
    assert common.refuse_real_data_dir() == tmp_path.resolve()


def test_seed_for_is_the_ruling_mix() -> None:
    common = _load()
    expect = ((7 * 0x9E3779B1) ^ (3 * 0x85EBCA6B)) & 0x7FFFFFFF
    assert common.seed_for(7, 3) == expect
    assert common.seed_for(7, 3) == common.seed_for(7, 3)
    assert common.seed_for(7, 3) != common.seed_for(8, 3)
    assert 0 <= expect < 2**31
    seeds = {common.seed_for(7, i) for i in range(1000)}
    assert len(seeds) == 1000
