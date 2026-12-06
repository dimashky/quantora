"""Golden values from an independent pandas implementation (engine/tools/make_golden.py)."""

import csv
from pathlib import Path

import numpy as np
import pytest
from numpy.typing import NDArray

from quantora_engine.analysis.kernels import KernelInput, anchor_keys, run_kernel
from quantora_engine.analysis.kernels.state import slot_keys
from quantora_engine.analysis.registry import Spec, validate_specs

FIX = Path(__file__).parent / "fixtures"
F = NDArray[np.float64]
INDICATORS = ["sma", "ema", "bbands", "rsi", "macd", "atr", "obv", "vwap", "relvol"]


def _read(name: str) -> dict[str, F]:
    with (FIX / name).open(newline="") as fh:
        rows = list(csv.DictReader(fh))
    return {
        k: np.array([float(r[k]) if r[k] != "" else np.nan for r in rows], dtype=np.float64)
        for k in rows[0]
    }


@pytest.fixture(scope="module")
def golden_in() -> KernelInput:
    d = _read("golden_input.csv")
    return KernelInput(
        ts=d["ts"].astype(np.int64),
        high=d["high"],
        low=d["low"],
        close=d["close"],
        volume=d["volume"],
        volume_missing=d["volume_missing"].astype(np.bool_),
        anchor=d["anchor"].astype(np.int64),
        slot=slot_keys(d["ts"].astype(np.int64), "crypto"),
        periods_per_year=252.0,
    )


@pytest.fixture(scope="module")
def golden_out() -> dict[str, F]:
    return _read("golden_expected.csv")


def test_fixture_shape(golden_in: KernelInput, golden_out: dict[str, F]) -> None:
    assert len(golden_in.close) == 400
    assert int(golden_in.volume_missing.sum()) == 2
    assert all(len(v) == 400 for v in golden_out.values())


def test_fixture_anchor_matches_engine_session_keys(golden_in: KernelInput) -> None:
    assert np.array_equal(anchor_keys(golden_in.ts, "equity"), golden_in.anchor)


@pytest.mark.parametrize("indicator", INDICATORS)
def test_golden_values_match(
    indicator: str, golden_in: KernelInput, golden_out: dict[str, F]
) -> None:
    rs = validate_specs([Spec(id=indicator)], tf="30m")[0]
    out, _ = run_kernel(rs, golden_in, None)
    assert out, indicator
    for name, got in out.items():
        want = golden_out[f"{indicator}.{name}"]
        assert np.array_equal(np.isnan(got), np.isnan(want)), f"{indicator}.{name} null pattern"
        np.testing.assert_allclose(
            got, want, rtol=1e-12, atol=1e-12, equal_nan=True, err_msg=f"{indicator}.{name}"
        )
    for name in (k for k in golden_out if k.startswith(f"{indicator}.")):
        assert name.split(".", 1)[1] in out
