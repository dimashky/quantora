"""Torch-free Kronos input mapping: seeds, batches, frames, and error classes."""

import numpy as np
import pytest
from quantora_kronos.mapping import (
    build_frame,
    check_inputs,
    classify_error,
    plan_batches,
    seed_for,
    wallclock,
)
from quantora_protocol.guard import NetworkAttempt
from quantora_protocol.runtime import AdapterError


def test_seed_is_deterministic_and_distinct() -> None:
    seeds = {seed_for(7, i) for i in range(1000)}
    assert len(seeds) == 1000
    assert seed_for(7, 3) == seed_for(7, 3)
    assert seed_for(7, 3) != seed_for(8, 3)
    assert all(0 <= s < 2**31 for s in seeds)


def test_seed_matches_the_ruled_mix() -> None:
    assert seed_for(7, 3) == ((7 * 0x9E3779B1) ^ (3 * 0x85EBCA6B)) & 0x7FFFFFFF


def test_plan_batches_cover_samples() -> None:
    assert plan_batches(12, 5) == [(0, 5), (5, 5), (10, 2)]
    assert plan_batches(3, 5) == [(0, 3)]


def _ok(rows: int = 64) -> dict[str, object]:
    ts = np.arange(rows, dtype=np.int64) * 60_000
    return {
        "context": np.ones((rows, 5)),
        "timestamps": ts,
        "future": np.arange(1, 4, dtype=np.int64) + ts[-1],
        "turnover": None,
        "horizon": 3,
        "min_context": 8,
    }


def test_513_bars_are_rejected_not_truncated() -> None:
    with pytest.raises(AdapterError) as caught:
        check_inputs(**_ok(513))  # type: ignore[arg-type]
    assert caught.value.code == "bad_input"


@pytest.mark.parametrize("break_it", ["nan", "inf", "short", "flip_ts", "future_len", "columns"])
def test_bad_inputs_are_rejected(break_it: str) -> None:
    args = _ok()
    if break_it == "nan":
        args["context"][3, 1] = np.nan  # type: ignore[index]
    elif break_it == "inf":
        args["context"][3, 1] = np.inf  # type: ignore[index]
    elif break_it == "short":
        args = _ok(4)
    elif break_it == "flip_ts":
        args["timestamps"][5] = args["timestamps"][4]  # type: ignore[index]
    elif break_it == "future_len":
        args["horizon"] = 5
    elif break_it == "columns":
        args["context"] = np.ones((64, 3))
    with pytest.raises(AdapterError) as caught:
        check_inputs(**args)  # type: ignore[arg-type]
    assert caught.value.code == "bad_input"


def test_exactly_512_is_accepted() -> None:
    check_inputs(**_ok(512))  # type: ignore[arg-type]


def test_four_columns_are_accepted() -> None:
    args = _ok()
    args["context"] = np.ones((64, 4))
    check_inputs(**args)  # type: ignore[arg-type]


def test_mismatched_lengths_are_rejected() -> None:
    short_ts = _ok()
    short_ts["timestamps"] = short_ts["timestamps"][:-1]  # type: ignore[index]
    with pytest.raises(AdapterError) as caught:
        check_inputs(**short_ts)  # type: ignore[arg-type]
    assert caught.value.code == "bad_input"
    bad_turnover = _ok()
    turnover = np.ones(64)
    turnover[0] = np.nan
    bad_turnover["turnover"] = turnover
    with pytest.raises(AdapterError) as caught:
        check_inputs(**bad_turnover)  # type: ignore[arg-type]
    assert caught.value.code == "bad_input"


def test_build_frame_columns() -> None:
    four = build_frame(np.ones((5, 4)), None)
    assert list(four.columns) == ["open", "high", "low", "close"]
    five = build_frame(np.ones((5, 5)), None)
    assert list(five.columns) == ["open", "high", "low", "close", "volume"]
    six = build_frame(np.ones((5, 5)), np.full(5, 3.0))
    assert list(six.columns) == ["open", "high", "low", "close", "volume", "amount"]


def test_wallclock_uses_the_zone() -> None:
    ts = np.array([1_710_000_000_000], dtype=np.int64)  # 2024-03-09 16:00 UTC
    assert wallclock(ts, "UTC").iloc[0].hour == 16
    assert wallclock(ts, "America/New_York").iloc[0].hour == 11


def test_error_classes() -> None:
    mps_op = RuntimeError("The operator 'aten::x' is not currently implemented for the MPS device")
    assert classify_error(mps_op, "mps") == ("mps_unsupported_op", True)
    assert classify_error(RuntimeError("MPS backend out of memory"), "mps") == ("mps_oom", True)
    assert classify_error(RuntimeError("out of memory"), "cpu") == ("oom", False)
    assert classify_error(ValueError("Input DataFrame contains NaN"), "cpu") == ("bad_input", False)
    assert classify_error(KeyError("x"), "cpu") == ("internal", False)
    assert classify_error(NetworkAttempt("refused"), "cpu") == ("network_attempt", False)
