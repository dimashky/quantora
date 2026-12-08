"""Spike 3: Kronos input contract on the pinned weights. Runs in the worker venv.

``QUANTORA_SPIKE_QUICK=1`` shortens repeats for a smoke run. The committed JSON is a
full run (that variable unset). Weights are read from ``QUANTORA_HF_CACHE`` only.
"""

from __future__ import annotations

import gc
import json
import os
import subprocess
import sys
import time
from datetime import date
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
from common import (
    clean_env,
    machine,
    missing_reason,
    seed_for,
    synthetic_ohlcv,
    write_json,
)
from kronos_cell import apply_seed, load_predictor, script_path, sync

OWNER = (
    "QUANTORA_DATA_DIR=$(mktemp -d) "
    "QUANTORA_HF_CACHE=/tmp/quantora-phase3a-kronos-R7t7/hf/hub "
    "HF_HUB_OFFLINE=1 "
    "engine/workers/kronos/.venv/bin/python engine/bench/phase3b/spike3_contract.py"
)
PREDICT = {"T": 1.0, "top_k": 0, "top_p": 0.9}


def quick() -> bool:
    return os.environ.get("QUANTORA_SPIKE_QUICK") == "1"


def result_name() -> str:
    return "spike3_contract_quick" if quick() else "spike3_contract"


def log(message: str) -> None:
    print(f"{time.strftime('%H:%M:%S')} {message}", file=sys.stderr, flush=True)


def counts() -> dict[str, Any]:
    short = quick()
    return {
        "quick": short,
        "c_samples": 2 if short else 20,
        "d_samples": 2 if short else 20,
        "e_draws": 4 if short else 50,
        "e_batch": 2 if short else 10,
        "e_batches": 2 if short else 5,
        "e_repeats": 2 if short else 10,
        "h_draws": 2 if short else 100,
        "g_repeats": 1 if short else 3,
        "g_horizons": (1, 12) if short else (1, 12, 48, 120),
        "g_contexts": (128,) if short else (400, 512),
        "f_context": 32 if short else 64,
        "f_horizon": 2 if short else 8,
        "run_mps": True,
    }


def exc_text(exc: BaseException, limit: int = 200) -> str:
    return f"{type(exc).__name__}: {exc}"[:limit]


def predict_one(
    predictor: Any,
    torch: Any,
    frame: pd.DataFrame,
    history: pd.Series,
    future: pd.Series,
    horizon: int,
    seed: int | None,
    *,
    sample_count: int = 1,
    backend: str = "cpu",
) -> np.ndarray:
    apply_seed(seed, backend, "manual", torch)
    out = predictor.predict(
        frame,
        history,
        future,
        horizon,
        T=PREDICT["T"],
        top_k=PREDICT["top_k"],
        top_p=PREDICT["top_p"],
        sample_count=sample_count,
        verbose=False,
    )
    sync(backend, torch)
    return out.to_numpy(dtype=np.float64)


def predict_many(
    predictor: Any,
    torch: Any,
    frame: pd.DataFrame,
    history: pd.Series,
    future: pd.Series,
    horizon: int,
    run_seed: int,
    samples: int,
    *,
    backend: str = "cpu",
    label: str = "",
) -> np.ndarray:
    drawn = []
    for index in range(samples):
        if label and index % 5 == 0:
            log(f"{label} {index + 1}/{samples}")
        drawn.append(
            predict_one(
                predictor,
                torch,
                frame,
                history,
                future,
                horizon,
                seed_for(run_seed, index),
                backend=backend,
            )
        )
    return np.stack(drawn, axis=0)


def utc_clock(
    n: int, horizon: int, *, start: str = "2024-01-02 14:30"
) -> tuple[pd.Series, pd.Series]:
    history = pd.Series(pd.date_range(start, periods=n, freq="30min", tz="UTC"))
    future = pd.Series(
        pd.date_range(history.iloc[-1] + pd.Timedelta(minutes=30), periods=horizon, freq="30min")
    )
    return history, future


def session_bars(start: str, count: int) -> pd.DatetimeIndex:
    day = pd.Timestamp(start).normalize()
    stamps: list[pd.Timestamp] = []
    while len(stamps) < count:
        if int(day.dayofweek) < 5:
            for step in range(13):
                hour, minute = divmod(9 * 60 + 30 + 30 * step, 60)
                stamps.append(
                    pd.Timestamp(
                        year=int(day.year),
                        month=int(day.month),
                        day=int(day.day),
                        hour=hour,
                        minute=minute,
                        tz="America/New_York",
                    )
                )
                if len(stamps) >= count:
                    break
        day += pd.Timedelta(days=1)
    return pd.DatetimeIndex(stamps)


def next_open(local: pd.Timestamp) -> pd.Timestamp:
    day = local.tz_convert("America/New_York").normalize() + pd.Timedelta(days=1)
    while int(day.dayofweek) >= 5:
        day += pd.Timedelta(days=1)
    return pd.Timestamp(
        year=int(day.year),
        month=int(day.month),
        day=int(day.day),
        hour=9,
        minute=30,
        tz="America/New_York",
    )


def future_session(last: pd.Timestamp, horizon: int) -> pd.DatetimeIndex:
    stamps: list[pd.Timestamp] = []
    cursor = last
    while len(stamps) < horizon:
        nxt = cursor + pd.Timedelta(minutes=30)
        local = nxt.tz_convert("America/New_York")
        minutes = local.hour * 60 + local.minute
        in_session = local.dayofweek < 5 and (9 * 60 + 30) <= minutes <= (15 * 60 + 30)
        if not in_session:
            nxt = next_open(local)
        stamps.append(nxt)
        cursor = nxt
    return pd.DatetimeIndex(stamps)


def dst_window(n: int = 256) -> pd.DatetimeIndex:
    bars = session_bars("2026-02-02", 520)
    dates = list(bars.tz_convert("America/New_York").date)
    pre = [i for i, day in enumerate(dates) if day == date(2026, 3, 6)]
    post = [i for i, day in enumerate(dates) if day == date(2026, 3, 9)]
    if not pre or not post:
        raise RuntimeError("the March 2026 DST window is not in the generated sessions")
    start = max(0, pre[0] - 13 * 8)
    chosen = bars[start : start + n]
    if len(chosen) != n:
        raise RuntimeError(f"DST window length is {len(chosen)}, not {n}")
    return pd.DatetimeIndex(chosen)


def kolmogorov_sf(z: float) -> float:
    """Survival function of the Kolmogorov distribution (two-sided asymptotic)."""
    if z <= 0:
        return 1.0
    if z < 0.27:
        total = 0.0
        for k in range(1, 100):
            term = float(np.exp(-((2 * k - 1) ** 2) * (np.pi**2) / (8.0 * z * z)))
            total += term
            if abs(term) <= 1e-12 * total:
                break
        cdf = (np.sqrt(2.0 * np.pi) / z) * total
        return float(min(1.0, max(0.0, 1.0 - cdf)))
    total = 0.0
    sign = 1.0
    for k in range(1, 200):
        term = sign * float(np.exp(-2.0 * k * k * z * z))
        total += term
        sign = -sign
        if abs(term) <= 1e-12:
            break
    return float(min(1.0, max(0.0, 2.0 * total)))


def ks_two_sample(left: np.ndarray, right: np.ndarray) -> dict[str, float]:
    """D and the asymptotic two-sample p. ``p = K_sf(D * sqrt(n*m/(n+m)))``."""
    x = np.sort(np.asarray(left, dtype=np.float64))
    y = np.sort(np.asarray(right, dtype=np.float64))
    n = int(x.size)
    m = int(y.size)
    grid = np.sort(np.concatenate([x, y]))
    cdf_x = np.searchsorted(x, grid, side="right") / n
    cdf_y = np.searchsorted(y, grid, side="right") / m
    stat = float(np.max(np.abs(cdf_x - cdf_y)))
    en = float(np.sqrt(n * m / (n + m)))
    return {"D": stat, "p": kolmogorov_sf(en * stat), "n": float(n), "m": float(m), "n_eff": en}


def close_col(stack: np.ndarray) -> np.ndarray:
    return stack[..., 3]


def finite_report(array: np.ndarray) -> dict[str, Any]:
    finite = bool(np.isfinite(array).all())
    report: dict[str, Any] = {"finite": finite, "shape": list(array.shape)}
    if finite and array.size:
        report["min"] = float(np.min(array))
        report["max"] = float(np.max(array))
    return report


def section_a(predictor: Any, torch: Any) -> dict[str, Any]:
    horizon = 12
    frame = synthetic_ohlcv(513, 7)
    history, future = utc_clock(513, horizon)
    report: dict[str, Any] = {
        "backend": "cpu",
        "context": 513,
        "compared_with": 512,
        "horizon": horizon,
        "seed": 7,
    }
    try:
        long = predict_one(predictor, torch, frame, history, future, horizon, 7)
    except Exception as exc:
        report["raised"] = True
        report["exception"] = exc_text(exc)
        report["equal_exact"] = None
        report["allclose"] = None
        return report
    short_frame = frame.iloc[-512:].reset_index(drop=True)
    short_history = history.iloc[-512:].reset_index(drop=True)
    short = predict_one(predictor, torch, short_frame, short_history, future, horizon, 7)
    report["raised"] = False
    report["exception"] = None
    report["equal_exact"] = bool(np.array_equal(long, short))
    report["allclose"] = bool(np.allclose(long, short))
    report["max_abs_diff"] = float(np.max(np.abs(long - short)))
    report["long"] = finite_report(long)
    report["short"] = finite_report(short)
    return report


def section_b(predictor: Any, torch: Any) -> dict[str, Any]:
    horizon = 12

    def run(frame: pd.DataFrame) -> dict[str, Any]:
        history, future = utc_clock(len(frame), horizon)
        try:
            array = predict_one(predictor, torch, frame, history, future, horizon, 7)
        except Exception as exc:
            return {"raised": True, "exception": exc_text(exc), "finite": False}
        found = finite_report(array)
        found["raised"] = False
        found["exception"] = None
        return found

    flat_price = synthetic_ohlcv(128, 7, flat=True)
    walk = synthetic_ohlcv(128, 11)
    flat_volume = walk.copy()
    flat_volume["volume"] = 1000.0
    contexts = {}
    for length in (1, 2, 8, 32, 64):
        log(f"b short context {length}")
        contexts[str(length)] = run(synthetic_ohlcv(length, 7))
    return {
        "horizon": horizon,
        "seed": 7,
        "flat_ohlc_real_volume": run(flat_price),
        "flat_volume": run(flat_volume),
        "flat_volume_constant": 1000.0,
        "short_contexts": contexts,
    }


def path_ratio(left: np.ndarray, right: np.ndarray, ref: np.ndarray) -> dict[str, Any]:
    med_left = np.median(close_col(left), axis=0)
    med_right = np.median(close_col(right), axis=0)
    median_abs = float(np.median(np.abs(med_left - med_right)))
    step_std = np.std(close_col(ref), axis=0, ddof=1)
    cross = float(np.mean(step_std))
    last_abs = float(abs(med_left[-1] - med_right[-1]))
    last_std = float(step_std[-1])
    return {
        "median_abs_diff_of_median_close_path": median_abs,
        "mean_cross_sample_std": cross,
        "ratio": None if cross == 0 else median_abs / cross,
        "abs_diff_of_median_close_at_horizon": last_abs,
        "cross_sample_std_at_horizon": last_std,
        "ratio_at_horizon": None if last_std == 0 else last_abs / last_std,
    }


def section_c(predictor: Any, torch: Any, samples: int) -> dict[str, Any]:
    horizon = 24
    window = dst_window(256)
    future_idx = future_session(window[-1], horizon)
    history_ny = pd.Series(window)
    future_ny = pd.Series(future_idx)
    history_utc = pd.Series(window.tz_convert("UTC"))
    future_utc = pd.Series(future_idx.tz_convert("UTC"))
    frame = synthetic_ohlcv(256, 7)
    opens = window.tz_convert("America/New_York")
    open_bars = [ts for ts in opens if ts.hour == 9 and ts.minute == 30]
    utc_hours = sorted({int(ts.tz_convert("UTC").hour) for ts in open_bars})
    log("c NY seed 7")
    ny = predict_many(
        predictor, torch, frame, history_ny, future_ny, horizon, 7, samples, label="c-ny"
    )
    log("c UTC seed 7")
    utc = predict_many(
        predictor, torch, frame, history_utc, future_utc, horizon, 7, samples, label="c-utc"
    )
    log("c NY seed 8")
    other = predict_many(
        predictor, torch, frame, history_ny, future_ny, horizon, 8, samples, label="c-seed8"
    )
    local_dates = list(window.tz_convert("America/New_York").date)
    gap_day = date(2026, 3, 4)
    if gap_day not in local_dates:
        gap_day = next(day for day in local_dates if local_dates.count(day) == 13)
    keep = [i for i, day in enumerate(local_dates) if day != gap_day]
    gap_frame = frame.iloc[keep].reset_index(drop=True)
    gap_history = pd.Series(window[keep])
    gap_future = pd.Series(future_session(window[keep][-1], horizon))
    gap: dict[str, Any]
    try:
        gap_out = predict_one(
            predictor, torch, gap_frame, gap_history, gap_future, horizon, seed_for(7, 0)
        )
        gap = {"raised": False, "exception": None, **finite_report(gap_out), "bars": int(len(keep))}
    except Exception as exc:
        gap = {"raised": True, "exception": exc_text(exc), "finite": False, "bars": int(len(keep))}
    return {
        "backend": "cpu",
        "context": 256,
        "horizon": horizon,
        "samples": samples,
        "bars_per_day": 13,
        "session": "09:30-15:30 America/New_York",
        "window_start": str(window[0]),
        "window_end": str(window[-1]),
        "utc_hours_of_0930": utc_hours,
        "includes_pre_dst_2026_03_06": date(2026, 3, 6) in local_dates,
        "includes_post_dst_2026_03_09": date(2026, 3, 9) in local_dates,
        "tz_vs_tz": path_ratio(ny, utc, ny),
        "seed_vs_seed": {**path_ratio(ny, other, ny), "run_seeds": [7, 8]},
        "per_sample_seeds": "seed_for(run_seed, i)",
        "gap": {**gap, "missing_day": str(gap_day)},
        "ny_finite": bool(np.isfinite(ny).all()),
        "utc_finite": bool(np.isfinite(utc).all()),
    }


def shift_at_horizon(real: np.ndarray, other: np.ndarray) -> dict[str, Any]:
    real_close = close_col(real)[:, -1]
    other_close = close_col(other)[:, -1]
    med_real = float(np.median(real_close))
    med_other = float(np.median(other_close))
    std_real = float(np.std(real_close, ddof=1))
    std_other = float(np.std(other_close, ddof=1))
    shift = med_real - med_other
    return {
        "median_close_real": med_real,
        "median_close_other": med_other,
        "shift_real_minus_other": shift,
        "cross_sample_std_real": std_real,
        "cross_sample_std_other": std_other,
        "shift_over_real_std": None if std_real == 0 else shift / std_real,
    }


def section_d(predictor: Any, torch: Any, samples: int) -> dict[str, Any]:
    horizon = 24
    context = 128
    frame = synthetic_ohlcv(context, 7)
    history, future = utc_clock(context, horizon)
    zero = frame.copy()
    zero["volume"] = 0.0
    zero["amount"] = 0.0
    omitted = frame.drop(columns=["volume"])
    supplied = frame.copy()
    price = supplied[["open", "high", "low", "close"]].mean(axis=1)
    supplied["amount"] = supplied["volume"] * price
    log("d real")
    real = predict_many(
        predictor, torch, frame, history, future, horizon, 7, samples, label="d-real"
    )
    log("d zero")
    zeros = predict_many(
        predictor, torch, zero, history, future, horizon, 7, samples, label="d-zero"
    )
    log("d omitted")
    omit = predict_many(
        predictor, torch, omitted, history, future, horizon, 7, samples, label="d-omit"
    )
    log("d amount supplied")
    with_amount = predict_many(
        predictor, torch, supplied, history, future, horizon, 7, samples, label="d-amount"
    )
    return {
        "backend": "cpu",
        "context": context,
        "horizon": horizon,
        "samples": samples,
        "run_seed": 7,
        "real_vs_omitted": shift_at_horizon(real, omit),
        "real_vs_zero": shift_at_horizon(real, zeros),
        "omitted_equals_zero_exact": bool(np.array_equal(omit, zeros)),
        "omitted_equals_zero_allclose": bool(np.allclose(omit, zeros)),
        "amount_supplied_vs_derived": {
            "formula": "amount = volume * mean(open, high, low, close)",
            "equal_exact": bool(np.array_equal(with_amount, real)),
            "allclose": bool(np.allclose(with_amount, real)),
            "max_abs_diff": float(np.max(np.abs(with_amount - real))),
        },
        "finite": {
            "real": bool(np.isfinite(real).all()),
            "zero": bool(np.isfinite(zeros).all()),
            "omitted": bool(np.isfinite(omit).all()),
            "amount_supplied": bool(np.isfinite(with_amount).all()),
        },
    }


def batch_rows(
    predictor: Any,
    torch: Any,
    frame: pd.DataFrame,
    history: pd.Series,
    future: pd.Series,
    horizon: int,
    batches: int,
    batch: int,
) -> np.ndarray:
    rows = []
    for index in range(batches):
        log(f"e batch {index + 1}/{batches}")
        apply_seed(seed_for(7, index * batch), "cpu", "manual", torch)
        frames = predictor.predict_batch(
            [frame] * batch,
            [history] * batch,
            [future] * batch,
            horizon,
            T=PREDICT["T"],
            top_k=PREDICT["top_k"],
            top_p=PREDICT["top_p"],
            sample_count=1,
            verbose=False,
        )
        sync("cpu", torch)
        rows.extend(item.to_numpy(dtype=np.float64) for item in frames)
    return np.stack(rows, axis=0)


def gate_row(stat: dict[str, float], std_ratio: float | None) -> dict[str, Any]:
    ratio_ok = std_ratio is not None and 0.8 <= std_ratio <= 1.25
    p_ok = stat["p"] >= 0.01
    return {
        "p_at_least_0_01": p_ok,
        "std_ratio_in_0_8_to_1_25": ratio_ok,
        "pass": p_ok and ratio_ok,
    }


def section_e(predictor: Any, torch: Any, cfg: dict[str, Any]) -> dict[str, Any]:
    horizon = 12
    context = 128
    history, future = utc_clock(context, horizon)
    frame = synthetic_ohlcv(context, 7)
    repeats = int(cfg["e_repeats"])
    averaged = []
    singles_same_seed = []
    for index in range(repeats):
        log(f"e average repeat {index + 1}/{repeats}")
        seed = seed_for(200, index)
        averaged.append(
            close_col(
                predict_one(predictor, torch, frame, history, future, horizon, seed, sample_count=5)
            )
        )
        singles_same_seed.append(
            close_col(predict_one(predictor, torch, frame, history, future, horizon, seed))
        )
    avg_stack = np.stack(averaged, axis=0)
    single_stack = np.stack(singles_same_seed, axis=0)
    five = np.stack(
        [
            predict_one(predictor, torch, frame, history, future, horizon, seed_for(7, i))
            for i in range(5)
        ],
        axis=0,
    )
    one_avg = predict_one(
        predictor, torch, frame, history, future, horizon, seed_for(7, 0), sample_count=5
    )
    mean_of_five = np.mean(five, axis=0)
    disp_avg = float(np.mean(np.std(avg_stack, axis=0, ddof=1)))
    disp_single = float(np.mean(np.std(single_stack, axis=0, ddof=1)))
    fixtures = {
        "random_walk": synthetic_ohlcv(context, 7),
        "trending": synthetic_ohlcv(context, 7),
        "high_volatility": None,
    }
    trend = fixtures["trending"]
    assert isinstance(trend, pd.DataFrame)
    drift = np.linspace(0.0, 30.0, context)
    for column in ("open", "high", "low", "close"):
        trend[column] = trend[column].to_numpy() + drift
    rng = np.random.default_rng(7 + 99)
    shocks = rng.normal(0.0, 4.0, size=context)
    close = 100.0 + np.cumsum(shocks)
    open_ = np.empty(context, dtype=np.float64)
    open_[0] = 100.0
    open_[1:] = close[:-1]
    wick = np.abs(rng.normal(0.0, 1.0, size=context))
    fixtures["high_volatility"] = pd.DataFrame(
        {
            "open": open_,
            "high": np.maximum(open_, close) + wick,
            "low": np.minimum(open_, close) - wick,
            "close": close,
            "volume": rng.uniform(100.0, 5000.0, size=context),
        }
    )
    draws = int(cfg["e_draws"])
    batch = int(cfg["e_batch"])
    batches = int(cfg["e_batches"])
    comparisons = {}
    for name, fixture in fixtures.items():
        assert isinstance(fixture, pd.DataFrame)
        log(f"e singles {name}")
        singles = predict_many(
            predictor,
            torch,
            fixture,
            history,
            future,
            horizon,
            7,
            draws,
            label=f"e-{name}",
        )
        log(f"e predict_batch {name}")
        batched = batch_rows(predictor, torch, fixture, history, future, horizon, batches, batch)
        single_close = close_col(singles)[:, -1]
        batch_close = close_col(batched)[:, -1]
        stat = ks_two_sample(single_close, batch_close)
        std_single = float(np.std(single_close, ddof=1))
        std_batch = float(np.std(batch_close, ddof=1))
        std_ratio = None if std_single == 0 else std_batch / std_single
        mean_single = float(np.mean(single_close))
        mean_batch = float(np.mean(batch_close))
        same = singles[0]
        row = batched[0]
        comparisons[name] = {
            "ks": stat,
            "mean_single": mean_single,
            "mean_batch": mean_batch,
            "mean_ratio_batch_over_single": None if mean_single == 0 else mean_batch / mean_single,
            "std_single": std_single,
            "std_batch": std_batch,
            "std_ratio_batch_over_single": std_ratio,
            "same_seed_row_equal_exact": bool(np.array_equal(row, same)),
            "same_seed_row_max_abs": float(np.max(np.abs(row - same))),
            "gate": gate_row(stat, std_ratio),
        }
    passed = all(item["gate"]["pass"] for item in comparisons.values())
    return {
        "backend": "cpu",
        "context": context,
        "horizon": horizon,
        "averaging": {
            "sample_count": 5,
            "shape": list(one_avg.shape),
            "columns": ["open", "high", "low", "close", "volume", "amount"],
            "returns_one_path": list(one_avg.shape) == [horizon, 6],
            "repeats": repeats,
            "repeat_seed": "seed_for(200, i)",
            "dispersion_mean_std_close_sample_count_5": disp_avg,
            "dispersion_mean_std_close_single": disp_single,
            "averaged_dispersion_smaller": disp_avg < disp_single,
            "mean_of_five_singles_seed_for_7_0_to_4_equal_exact": bool(
                np.array_equal(one_avg, mean_of_five)
            ),
            "mean_of_five_singles_max_abs": float(np.max(np.abs(one_avg - mean_of_five))),
        },
        "batching": {
            "singles": draws,
            "single_seeds": "seed_for(7, i)",
            "predict_batch": f"{batches} calls of {batch} duplicated frames",
            "batch_seeds": "seed_for(7, batch_index * batch)",
            "fixtures": comparisons,
            "gate_every_fixture": passed,
            "gate_rule": "every fixture has p >= 0.01 and std ratio inside 0.8 to 1.25",
            "p_method": "kolmogorov_sf(D * sqrt(n*m/(n+m)))",
        },
    }


def section_h(predictor: Any, torch: Any, draws: int) -> dict[str, Any]:
    horizon = 48
    context = 128
    frame = synthetic_ohlcv(context, 7)
    history, future = utc_clock(context, horizon)
    invalid = 0
    negative = 0
    bars = 0
    nonfinite = False
    for index in range(draws):
        if index % 10 == 0:
            log(f"h draw {index + 1}/{draws}")
        array = predict_one(predictor, torch, frame, history, future, horizon, seed_for(7, index))
        if not np.isfinite(array).all():
            nonfinite = True
        open_, high, low, close, volume = (array[:, i] for i in range(5))
        bad = (
            (high < open_)
            | (high < close)
            | (high < low)
            | (low > open_)
            | (low > close)
            | (low > high)
        )
        invalid += int(np.count_nonzero(bad))
        negative += int(np.count_nonzero(volume < 0))
        bars += int(array.shape[0])
    return {
        "backend": "cpu",
        "context": context,
        "horizon": horizon,
        "draws": draws,
        "bars": bars,
        "ohlc_invalid_bars": invalid,
        "ohlc_invalid_share": None if bars == 0 else invalid / bars,
        "negative_volume_values": negative,
        "negative_volume_share": None if bars == 0 else negative / bars,
        "any_nonfinite": nonfinite,
    }


def fit_line(rows: list[dict[str, float]]) -> dict[str, float]:
    horizon = np.array([row["horizon"] for row in rows], dtype=np.float64)
    seconds = np.array([row["seconds"] for row in rows], dtype=np.float64)
    design = np.column_stack([np.ones(horizon.shape[0]), horizon])
    coef, *_rest = np.linalg.lstsq(design, seconds, rcond=None)
    return {"a": float(coef[0]), "b": float(coef[1]), "n_points": float(horizon.shape[0])}


def section_g(backend: str, cfg: dict[str, Any]) -> dict[str, Any]:
    log(f"g load {backend}")
    try:
        predictor, import_s, load_s, torch = load_predictor(backend)
    except Exception as exc:
        return {"backend": backend, "status": "not_run", "reason": exc_text(exc, 500)}
    full = synthetic_ohlcv(max(cfg["g_contexts"]), 7)
    full_history, _ignored = utc_clock(len(full), 1)
    repeats = int(cfg["g_repeats"])
    cells = []
    try:
        for context in cfg["g_contexts"]:
            frame = full.iloc[-context:].reset_index(drop=True)
            history = full_history.iloc[-context:].reset_index(drop=True)
            for horizon in cfg["g_horizons"]:
                future = pd.Series(
                    pd.date_range(
                        history.iloc[-1] + pd.Timedelta(minutes=30),
                        periods=horizon,
                        freq="30min",
                    )
                )
                log(f"g {backend} c{context} h{horizon}")
                started = time.perf_counter()
                predict_one(predictor, torch, frame, history, future, horizon, 7, backend=backend)
                warmup_s = time.perf_counter() - started
                timed = []
                for _rep in range(repeats):
                    started = time.perf_counter()
                    predict_one(
                        predictor, torch, frame, history, future, horizon, 7, backend=backend
                    )
                    timed.append(time.perf_counter() - started)
                cells.append(
                    {
                        "context": context,
                        "horizon": horizon,
                        "warmup_s": warmup_s,
                        "repeats_s": timed,
                        "mean_s": float(np.mean(timed)),
                    }
                )
    except Exception as exc:
        return {
            "backend": backend,
            "status": "error",
            "reason": exc_text(exc, 500),
            "import_s": import_s,
            "load_s": load_s,
            "cells": cells,
        }
    fits = {}
    for context in cfg["g_contexts"]:
        points = [
            {"horizon": float(cell["horizon"]), "seconds": float(second)}
            for cell in cells
            if cell["context"] == context
            for second in cell["repeats_s"]
        ]
        fits[str(context)] = fit_line(points)
    del predictor
    gc.collect()
    return {
        "backend": backend,
        "status": "ok",
        "import_s": import_s,
        "load_s": load_s,
        "repeats": repeats,
        "sample_count": 1,
        "seed": 7,
        "cells": cells,
        "fit_t_eq_a_plus_b_H": fits,
    }


def fresh_cell(backend: str, seed_how: str, context: int, horizon: int) -> dict[str, Any]:
    cmd = [
        sys.executable,
        str(script_path()),
        "--backend",
        backend,
        "--context",
        str(context),
        "--horizon",
        str(horizon),
        "--batch",
        "1",
        "--mode",
        "singles",
        "--seed",
        "7",
        "--seed-how",
        seed_how,
        "--emit-values",
    ]
    try:
        proc = subprocess.run(
            cmd, env=clean_env(), capture_output=True, text=True, timeout=900, check=False
        )
    except subprocess.TimeoutExpired as exc:
        return {"status": "timeout", "stderr_tail": str(exc.stderr)[-400:] if exc.stderr else ""}
    cell = None
    for line in proc.stdout.splitlines():
        if line.startswith("CELL "):
            cell = json.loads(line[5:])
    return {
        "status": "ok" if proc.returncode == 0 and cell and "error" not in cell else "error",
        "returncode": proc.returncode,
        "cell": cell,
        "stderr_tail": proc.stderr[-400:],
    }


def _values(cell: dict[str, Any] | None) -> np.ndarray | None:
    if not cell or "values" not in cell:
        return None
    return np.asarray(cell["values"], dtype=np.float64)


def _digest(cell: dict[str, Any] | None) -> str | None:
    if not cell:
        return None
    value = cell.get("sha256")
    return str(value) if isinstance(value, str) else None


def compare_runs(left: dict[str, Any], right: dict[str, Any]) -> dict[str, Any]:
    a = _values(left.get("cell"))
    b = _values(right.get("cell"))
    report: dict[str, Any] = {
        "sha256_left": _digest(left.get("cell")),
        "sha256_right": _digest(right.get("cell")),
        "hash_equal": _digest(left.get("cell")) == _digest(right.get("cell"))
        and _digest(left.get("cell")) is not None,
    }
    if a is None or b is None or a.shape != b.shape:
        report["max_abs"] = None
        report["max_rel"] = None
        report["equal_exact"] = None
        return report
    diff = np.abs(a - b)
    report["equal_exact"] = bool(np.array_equal(a, b))
    report["max_abs"] = float(np.max(diff))
    scale = np.maximum(np.maximum(np.abs(a), np.abs(b)), 1e-12)
    report["max_rel"] = float(np.max(diff / scale))
    return report


def section_f(cfg: dict[str, Any], mps: bool) -> dict[str, Any]:
    context = int(cfg["f_context"])
    horizon = int(cfg["f_horizon"])
    log("f cpu seed 1")
    cpu_a = fresh_cell("cpu", "manual", context, horizon)
    log("f cpu seed 2")
    cpu_b = fresh_cell("cpu", "manual", context, horizon)
    log("f cpu unseeded 1")
    bare_a = fresh_cell("cpu", "none", context, horizon)
    log("f cpu unseeded 2")
    bare_b = fresh_cell("cpu", "none", context, horizon)
    report: dict[str, Any] = {
        "context": context,
        "horizon": horizon,
        "seed": 7,
        "cpu_manual_twice": compare_runs(cpu_a, cpu_b),
        "cpu_no_seed_twice": compare_runs(bare_a, bare_b),
        "cpu_runs": [_digest(cpu_a.get("cell")), _digest(cpu_b.get("cell"))],
        "unseeded_runs": [_digest(bare_a.get("cell")), _digest(bare_b.get("cell"))],
    }
    if not mps:
        report["mps"] = {
            "status": "not_run",
            "reason": "torch.backends.mps.is_available() is false",
        }
        return report
    log("f mps manual 1")
    mps_a = fresh_cell("mps", "manual", context, horizon)
    log("f mps manual 2")
    mps_b = fresh_cell("mps", "manual", context, horizon)
    log("f mps manual+mps.manual_seed")
    mps_both = fresh_cell("mps", "both", context, horizon)
    report["mps_manual_twice"] = compare_runs(mps_a, mps_b)
    report["mps_manual_vs_manual_and_mps_manual_seed"] = compare_runs(mps_a, mps_both)
    report["cpu_vs_mps"] = compare_runs(cpu_a, mps_a)
    report["mps_runs"] = [
        _digest(mps_a.get("cell")),
        _digest(mps_b.get("cell")),
        _digest(mps_both.get("cell")),
    ]
    report["mps_errors"] = [
        (run.get("cell") or {}).get("error")
        for run in (mps_a, mps_b, mps_both)
        if run.get("status") != "ok"
    ]
    return report


def mps_available() -> bool:
    import torch

    return bool(torch.backends.mps.is_available())


def not_run(reason: str) -> int:
    write_json(
        result_name(),
        {"spike": "3", "status": "not_run", "reason": reason, "owner_command": OWNER},
    )
    log(f"not_run: {reason}")
    return 0


def main() -> int:
    try:
        from common import refuse_real_data_dir

        refuse_real_data_dir()
    except Exception as exc:
        return not_run(exc_text(exc, 500))
    reason = missing_reason()
    if reason:
        return not_run(reason)
    cfg = counts()
    name = result_name()
    payload: dict[str, Any] = {
        "spike": "3",
        "status": "running",
        "quick": cfg["quick"],
        "owner_command": OWNER,
        "sampling": {**PREDICT, "sample_count_default": 1},
        "seed_for": "((run_seed * 0x9E3779B1) ^ (first_sample * 0x85EBCA6B)) & 0x7FFFFFFF",
        "machine": machine(),
    }
    resume = os.environ.get("QUANTORA_SPIKE_RESUME") == "1"
    path = Path(__file__).resolve().parents[2] / "bench" / "results" / "phase3b" / f"{name}.json"
    if resume and path.is_file():
        previous = json.loads(path.read_text(encoding="utf-8"))
        if previous.get("quick") == cfg["quick"]:
            payload.update({key: previous[key] for key in previous if key != "status"})
            log("resuming")
    mps = mps_available()
    payload["mps_available"] = mps
    log(f"mps_available={mps} quick={cfg['quick']}")
    cpu_keys = ("a_513", "b_flat", "c_timestamps", "d_volume", "e_samples", "h_output")
    need_cpu = any(key not in payload for key in cpu_keys)
    predictor: Any = None
    torch: Any = None
    if need_cpu:
        log("loading CPU predictor")
        predictor, import_s, load_s, torch = load_predictor("cpu")
        payload["cpu_load"] = {"import_s": import_s, "load_s": load_s}
    sections: list[tuple[str, Any]] = []
    if predictor is not None:
        sections = [
            ("a_513", lambda: section_a(predictor, torch)),
            ("b_flat", lambda: section_b(predictor, torch)),
            ("c_timestamps", lambda: section_c(predictor, torch, int(cfg["c_samples"]))),
            ("d_volume", lambda: section_d(predictor, torch, int(cfg["d_samples"]))),
            ("e_samples", lambda: section_e(predictor, torch, cfg)),
            ("h_output", lambda: section_h(predictor, torch, int(cfg["h_draws"]))),
        ]
    for key, fn in sections:
        if key in payload and "script_error" not in payload[key]:
            log(f"skip {key}")
            continue
        log(f"start {key}")
        try:
            payload[key] = fn()
        except Exception as exc:
            payload[key] = {"script_error": exc_text(exc, 500)}
            log(f"script_error {key}: {payload[key]['script_error']}")
        payload["status"] = "running"
        write_json(name, payload)
    if predictor is not None:
        del predictor
        predictor = None
    g_cost = payload.get("g_cost")
    if not isinstance(g_cost, dict) or "cpu" not in g_cost:
        log("start g_cost")
        try:
            g_cpu = section_g("cpu", cfg)
            g_mps: dict[str, Any]
            if mps and cfg["run_mps"]:
                g_mps = section_g("mps", cfg)
            else:
                g_mps = {"backend": "mps", "status": "not_run", "reason": "MPS is not available"}
            payload["g_cost"] = {"cpu": g_cpu, "mps": g_mps}
        except Exception as exc:
            payload["g_cost"] = {"script_error": exc_text(exc, 500)}
        write_json(name, payload)
    if "f_seed" not in payload or "script_error" in payload["f_seed"]:
        log("start f_seed")
        try:
            payload["f_seed"] = section_f(cfg, mps)
        except Exception as exc:
            payload["f_seed"] = {"script_error": exc_text(exc, 500)}
        write_json(name, payload)
    errored = [
        key
        for key in (
            "a_513",
            "b_flat",
            "c_timestamps",
            "d_volume",
            "e_samples",
            "h_output",
            "g_cost",
            "f_seed",
        )
        if isinstance(payload.get(key), dict) and "script_error" in payload[key]
    ]
    payload["status"] = "partial" if errored else "ok"
    payload["script_errors"] = errored
    write_json(name, payload)
    log(f"wrote {name} status={payload['status']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
