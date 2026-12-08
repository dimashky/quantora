"""One Kronos load in the worker venv. Prints LOADED, then CELL or CONTRACT lines.

Run with the worker interpreter. Weights come from the snapshot directories passed
on the command line. HF_HUB_OFFLINE is set before the model import.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
import time
import traceback
from datetime import date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd
from common import (
    jsonable,
    quick,
    refuse_real_data_dir,
    repo_root,
    seed_for,
    snapshot_dirs,
    synthetic_ohlcv,
)

PREDICT = {"T": 1.0, "top_k": 0, "top_p": 0.9, "verbose": False}
COLUMNS = ["open", "high", "low", "close", "volume", "amount"]
EQUITY_START = date(2026, 2, 17)
GAP_DAY = date(2026, 3, 4)
GATE_P = 0.01
GATE_STD_LOW = 0.8
GATE_STD_HIGH = 1.25


def emit(kind: str, payload: dict[str, object]) -> None:
    print(kind + " " + json.dumps(jsonable(payload)), flush=True)


def log(message: str) -> None:
    print(message, file=sys.stderr, flush=True)


def exc_text(exc: BaseException) -> str:
    return f"{type(exc).__name__}: {exc}"[:200]


def apply_seed(seed: int | None, backend: str, how: str, torch: object) -> None:
    """`manual` seeds torch. `both` also seeds MPS. `none` leaves the generator alone."""
    if how == "none" or seed is None:
        return
    torch.manual_seed(int(seed))  # type: ignore[attr-defined]
    if how == "both" and backend == "mps":
        torch.mps.manual_seed(int(seed))  # type: ignore[attr-defined]


def sync(backend: str, torch: object) -> None:
    if backend == "mps":
        torch.mps.synchronize()  # type: ignore[attr-defined]


def sync_device(torch: object, backend: str) -> None:
    sync(backend, torch)


def script_path() -> Path:
    return Path(__file__).resolve()


def regular_pair(n: int, horizon: int, tz: str) -> tuple[pd.Series, pd.Series]:
    index = pd.date_range("2024-01-02 14:30", periods=n + horizon, freq="30min", tz=tz)
    return pd.Series(index[:n]), pd.Series(index[n:])


def session_index(n: int, skip: set[date]) -> pd.DatetimeIndex:
    """30-minute regular-session opens, 09:30 through 15:30 New York, weekdays only."""
    ny = ZoneInfo("America/New_York")
    day = EQUITY_START
    found: list[datetime] = []
    while len(found) < n:
        if day.weekday() < 5 and day not in skip:
            opening = datetime(day.year, day.month, day.day, 9, 30, tzinfo=ny)
            for step in range(13):
                found.append(opening + timedelta(minutes=30 * step))
                if len(found) == n:
                    break
        day += timedelta(days=1)
    return pd.DatetimeIndex(found)


def frame_values(frame: pd.DataFrame) -> np.ndarray:
    return np.ascontiguousarray(frame[COLUMNS].to_numpy(dtype=np.float64))


def digest(values: np.ndarray) -> str:
    return hashlib.sha256(np.ascontiguousarray(values, dtype=np.float64).tobytes()).hexdigest()


def import_kronos() -> tuple[object, object, object, object]:
    vendor = repo_root() / "engine" / "workers" / "kronos" / "vendor"
    sys.path.insert(0, str(vendor))
    import torch
    from model.kronos import Kronos, KronosPredictor, KronosTokenizer

    return torch, Kronos, KronosTokenizer, KronosPredictor


def build_predictor(
    torch: object,
    kronos_cls: object,
    tokenizer_cls: object,
    predictor_cls: object,
    model_dir: str,
    tokenizer_dir: str,
    backend: str,
) -> object:
    os.environ["HF_HUB_OFFLINE"] = "1"
    tokenizer = tokenizer_cls.from_pretrained(tokenizer_dir)  # type: ignore[attr-defined]
    model = kronos_cls.from_pretrained(model_dir)  # type: ignore[attr-defined]
    model.eval()
    tokenizer.eval()
    return predictor_cls(model, tokenizer, device=backend, max_context=512)  # type: ignore[operator]


def load_predictor(backend: str) -> tuple[object, float, float, object]:
    """Load once. Returns predictor, import seconds, load seconds, and the torch module."""
    os.environ["HF_HUB_OFFLINE"] = "1"
    started = time.perf_counter()
    torch, kronos_cls, tokenizer_cls, predictor_cls = import_kronos()
    import_s = time.perf_counter() - started
    if backend == "mps" and not torch.backends.mps.is_available():
        raise RuntimeError("torch.backends.mps.is_available() is false")
    model_dir, tokenizer_dir = snapshot_dirs()
    load_started = time.perf_counter()
    predictor = build_predictor(
        torch,
        kronos_cls,
        tokenizer_cls,
        predictor_cls,
        str(model_dir),
        str(tokenizer_dir),
        backend,
    )
    return predictor, import_s, time.perf_counter() - load_started, torch


def one_predict(
    predictor: object,
    torch: object,
    backend: str,
    frame: pd.DataFrame,
    x_ts: pd.Series,
    y_ts: pd.Series,
    horizon: int,
    sample_count: int,
    seed: int | None,
    seed_mode: str,
) -> tuple[np.ndarray, float]:
    apply_seed(seed, backend, seed_mode, torch)
    started = time.perf_counter()
    predicted = predictor.predict(  # type: ignore[attr-defined]
        frame,
        x_ts,
        y_ts,
        horizon,
        sample_count=sample_count,
        **PREDICT,
    )
    sync_device(torch, backend)
    return frame_values(predicted), time.perf_counter() - started


def one_batch(
    predictor: object,
    torch: object,
    backend: str,
    frame: pd.DataFrame,
    x_ts: pd.Series,
    y_ts: pd.Series,
    horizon: int,
    count: int,
    seed: int | None,
    seed_mode: str,
    sample_count: int = 1,
) -> tuple[np.ndarray, float]:
    apply_seed(seed, backend, seed_mode, torch)
    frames = [frame.copy() for _ in range(count)]
    xs = [x_ts.copy() for _ in range(count)]
    ys = [y_ts.copy() for _ in range(count)]
    started = time.perf_counter()
    predicted = predictor.predict_batch(  # type: ignore[attr-defined]
        frames,
        xs,
        ys,
        horizon,
        sample_count=sample_count,
        **PREDICT,
    )
    sync_device(torch, backend)
    stacked = np.stack([frame_values(item) for item in predicted])
    return stacked, time.perf_counter() - started


def try_case(
    predictor: object,
    torch: object,
    backend: str,
    frame: pd.DataFrame,
    horizon: int,
    seed: int,
) -> dict[str, object]:
    x_ts, y_ts = regular_pair(len(frame), horizon, "UTC")
    try:
        values, elapsed = one_predict(
            predictor, torch, backend, frame, x_ts, y_ts, horizon, 1, seed, "both"
        )
    except Exception as exc:
        traceback.print_exc(file=sys.stderr)
        return {
            "raised": True,
            "exception": exc_text(exc),
            "finite": None,
            "min": None,
            "max": None,
            "shape": None,
            "seconds": None,
        }
    return {
        "raised": False,
        "exception": None,
        "finite": bool(np.isfinite(values).all()),
        "min": float(np.min(values)),
        "max": float(np.max(values)),
        "shape": list(values.shape),
        "seconds": elapsed,
    }


def section_a(predictor: object, torch: object, backend: str) -> dict[str, object]:
    horizon = 12
    frame = synthetic_ohlcv(513, 7)
    index = pd.date_range("2024-01-02 14:30", periods=513 + horizon, freq="30min", tz="UTC")
    x513 = pd.Series(index[:513])
    y_ts = pd.Series(index[513:])
    x512 = pd.Series(index[1:513])
    tail = frame.iloc[-512:].reset_index(drop=True)
    out513: np.ndarray | None = None
    raised = False
    text = None
    try:
        out513, _ = one_predict(predictor, torch, backend, frame, x513, y_ts, horizon, 1, 7, "both")
    except Exception as exc:
        traceback.print_exc(file=sys.stderr)
        raised = True
        text = exc_text(exc)
    out512, _ = one_predict(predictor, torch, backend, tail, x512, y_ts, horizon, 1, 7, "both")
    compared: dict[str, object]
    if out513 is None or out513.shape != out512.shape:
        compared = {
            "equal": False if out513 is not None else None,
            "allclose": False if out513 is not None else None,
            "max_abs": None,
            "shape_513": None if out513 is None else list(out513.shape),
            "shape_512": list(out512.shape),
        }
    else:
        diff = np.abs(out513 - out512)
        compared = {
            "equal": bool(np.array_equal(out513, out512)),
            "allclose": bool(np.allclose(out513, out512)),
            "max_abs": float(diff.max()),
            "shape_513": list(out513.shape),
            "shape_512": list(out512.shape),
        }
    return {
        "status": "ok",
        "backend": backend,
        "context_long": 513,
        "context_tail": 512,
        "horizon": horizon,
        "seed": 7,
        "raised": raised,
        "exception": text,
        "comparison": compared,
        "finite_512": bool(np.isfinite(out512).all()),
    }


def section_b(predictor: object, torch: object, backend: str) -> dict[str, object]:
    horizon = 12
    flat_price = synthetic_ohlcv(128, 7, flat=True)
    flat_volume = synthetic_ohlcv(128, 7)
    flat_volume["volume"] = 500.0
    cases: dict[str, object] = {
        "flat_ohlc_real_volume": try_case(predictor, torch, backend, flat_price, horizon, 7),
        "flat_volume": try_case(predictor, torch, backend, flat_volume, horizon, 7),
    }
    short: dict[str, object] = {}
    for length in (1, 2, 8, 32, 64):
        log(f"b_flat context {length}")
        short[str(length)] = try_case(
            predictor, torch, backend, synthetic_ohlcv(length, 7), horizon, 7
        )
    return {
        "status": "ok",
        "backend": backend,
        "horizon": horizon,
        "seed": 7,
        "flat_ohlc_rows_identical": bool(
            (flat_price["open"] == flat_price["high"]).all()
            and (flat_price["open"] == flat_price["close"]).all()
        ),
        "cases": cases,
        "short_random_walk": short,
    }


def _stack_closes(
    predictor: object,
    torch: object,
    backend: str,
    frame: pd.DataFrame,
    x_ts: pd.Series,
    y_ts: pd.Series,
    horizon: int,
    samples: int,
) -> np.ndarray:
    closes = []
    for index in range(samples):
        values, _ = one_predict(
            predictor,
            torch,
            backend,
            frame,
            x_ts,
            y_ts,
            horizon,
            1,
            seed_for(7, index),
            "both",
        )
        closes.append(values[:, 3])
    return np.stack(closes)


def section_c(predictor: object, torch: object, backend: str) -> dict[str, object]:
    horizon = 24
    samples = 2 if quick() else 20
    context = 256
    log(f"c_timestamps samples {samples}")
    full = session_index(context + horizon, set())
    ny_x, ny_y = pd.Series(full[:context]), pd.Series(full[context:])
    utc = full.tz_convert("UTC")
    utc_x, utc_y = pd.Series(utc[:context]), pd.Series(utc[context:])
    frame = synthetic_ohlcv(context, 7)
    close_ny = _stack_closes(predictor, torch, backend, frame, ny_x, ny_y, horizon, samples)
    close_utc = _stack_closes(predictor, torch, backend, frame, utc_x, utc_y, horizon, samples)
    median_abs_tz = float(np.median(np.abs(close_ny - close_utc)))
    median_abs_seed = float(np.median(np.abs(close_ny[0] - close_ny[1])))
    cross = float(np.median(close_ny.std(axis=0, ddof=1)))
    at_horizon = float(close_ny[:, -1].std(ddof=1))
    gap_index = session_index(context + horizon, {GAP_DAY})
    gap_x, gap_y = pd.Series(gap_index[:context]), pd.Series(gap_index[context:])
    gap_raised = False
    gap_exception = None
    try:
        one_predict(
            predictor, torch, backend, frame, gap_x, gap_y, horizon, 1, seed_for(7, 0), "both"
        )
    except Exception as exc:
        traceback.print_exc(file=sys.stderr)
        gap_raised = True
        gap_exception = exc_text(exc)
    deltas = np.diff(gap_index[:context].asi8) / 60_000_000_000
    offsets = sorted({int(item.utcoffset().total_seconds() // 3600) for item in full[:context]})
    return {
        "status": "ok",
        "backend": backend,
        "context": context,
        "horizon": horizon,
        "samples": samples,
        "start": EQUITY_START.isoformat(),
        "first": full[0].isoformat(),
        "last_context": full[context - 1].isoformat(),
        "utc_offsets_hours": offsets,
        "definition": {
            "median_abs_tz": "median of |close_ny - close_utc| over samples and steps",
            "median_abs_seed": "median over steps of |seed_for(7,0) - seed_for(7,1)| on New York",
            "cross_sample_std": "median over steps of sample std (ddof=1) of New York closes",
        },
        "median_abs_tz": median_abs_tz,
        "median_abs_seed": median_abs_seed,
        "cross_sample_std": cross,
        "cross_sample_std_at_horizon": at_horizon,
        "ratio_tz": median_abs_tz / cross if cross else None,
        "ratio_seed": median_abs_seed / cross if cross else None,
        "close_ny": close_ny,
        "close_utc": close_utc,
        "gap": {
            "skipped_date": GAP_DAY.isoformat(),
            "skipped_present": bool(GAP_DAY in {item.date() for item in gap_index[:context]}),
            "max_step_minutes": float(np.max(deltas)),
            "raised": gap_raised,
            "exception": gap_exception,
        },
    }


def _paths(
    predictor: object,
    torch: object,
    backend: str,
    frame: pd.DataFrame,
    x_ts: pd.Series,
    y_ts: pd.Series,
    horizon: int,
    samples: int,
) -> np.ndarray:
    rows = []
    for index in range(samples):
        values, _ = one_predict(
            predictor,
            torch,
            backend,
            frame,
            x_ts,
            y_ts,
            horizon,
            1,
            seed_for(7, index),
            "both",
        )
        rows.append(values)
    return np.stack(rows)


def section_d(predictor: object, torch: object, backend: str) -> dict[str, object]:
    horizon = 24
    context = 128
    samples = 2 if quick() else 20
    log(f"d_volume samples {samples}")
    base = synthetic_ohlcv(context, 7)
    x_ts, y_ts = regular_pair(context, horizon, "UTC")
    zero = base.copy()
    zero["volume"] = 0.0
    zero["amount"] = 0.0
    omitted = base.drop(columns=["volume"])
    supplied = base.copy()
    supplied["amount"] = supplied["volume"] * supplied[COLUMNS[:4]].mean(axis=1)
    real = _paths(predictor, torch, backend, base, x_ts, y_ts, horizon, samples)
    zero_paths = _paths(predictor, torch, backend, zero, x_ts, y_ts, horizon, samples)
    omit_paths = _paths(predictor, torch, backend, omitted, x_ts, y_ts, horizon, samples)
    with_amount, _ = one_predict(
        predictor, torch, backend, supplied, x_ts, y_ts, horizon, 1, 7, "both"
    )
    without_amount, _ = one_predict(
        predictor, torch, backend, base, x_ts, y_ts, horizon, 1, 7, "both"
    )

    def horizon_close(paths: np.ndarray) -> np.ndarray:
        return paths[:, -1, 3]

    real_h = horizon_close(real)
    zero_h = horizon_close(zero_paths)
    omit_h = horizon_close(omit_paths)
    std_real = float(real_h.std(ddof=1))
    med_real = float(np.median(real_h))
    med_zero = float(np.median(zero_h))
    med_omit = float(np.median(omit_h))

    def shift(other: float) -> float | None:
        if std_real == 0:
            return None
        return (med_real - other) / std_real

    return {
        "status": "ok",
        "backend": backend,
        "context": context,
        "horizon": horizon,
        "samples": samples,
        "seed_rule": "seed_for(7, i) before each single draw",
        "std_ddof": 1,
        "real": {"median_close_at_horizon": med_real, "std_close_at_horizon": std_real},
        "zero": {
            "median_close_at_horizon": med_zero,
            "std_close_at_horizon": float(zero_h.std(ddof=1)),
        },
        "omitted": {
            "median_close_at_horizon": med_omit,
            "std_close_at_horizon": float(omit_h.std(ddof=1)),
        },
        "shift_real_vs_omitted": shift(med_omit),
        "shift_real_vs_zero": shift(med_zero),
        "omitted_equals_zero": bool(np.array_equal(omit_paths, zero_paths)),
        "omitted_close_equals_zero_close": bool(np.array_equal(omit_h, zero_h)),
        "amount_derivation": {
            "formula": "amount = volume * mean(open, high, low, close)",
            "equal": bool(np.array_equal(with_amount, without_amount)),
            "allclose": bool(np.allclose(with_amount, without_amount)),
            "max_abs": float(np.max(np.abs(with_amount - without_amount))),
            "seed": 7,
            "sample_count": 1,
        },
        "close_at_horizon": {"real": real_h, "zero": zero_h, "omitted": omit_h},
    }


def kolmogorov_sf(z: float) -> float:
    """Survival function of the Kolmogorov distribution, two-sided."""
    if z <= 0:
        return 1.0
    if z < 0.27:
        total = 0.0
        for k in range(1, 200):
            odd = 2 * k - 1
            term = float(np.exp(-(odd * odd) * np.pi * np.pi / (8.0 * z * z)))
            total += term
            if term < 1e-12:
                break
        cdf = (np.sqrt(2.0 * np.pi) / z) * total
        return float(np.clip(1.0 - cdf, 0.0, 1.0))
    total = 0.0
    sign = 1.0
    for k in range(1, 200):
        term = sign * float(np.exp(-2.0 * k * k * z * z))
        total += term
        sign = -sign
        if abs(term) < 1e-12:
            break
    return float(np.clip(2.0 * total, 0.0, 1.0))


def ks_2samp(left: np.ndarray, right: np.ndarray) -> tuple[float, float]:
    """Two-sample D and the Stephens asymptotic p (scipy ks_2samp method='asymp')."""
    x = np.sort(np.asarray(left, dtype=np.float64))
    y = np.sort(np.asarray(right, dtype=np.float64))
    n1 = x.size
    n2 = y.size
    combined = np.concatenate([x, y])
    cdf1 = np.searchsorted(x, combined, side="right") / n1
    cdf2 = np.searchsorted(y, combined, side="right") / n2
    diffs = cdf1 - cdf2
    statistic = float(max(-float(np.min(diffs)), float(np.max(diffs))))
    en = float(np.sqrt(n1 * n2 / (n1 + n2)))
    z = (en + 0.12 + 0.11 / en) * statistic
    return statistic, kolmogorov_sf(z)


def _stretch(frame: pd.DataFrame, factor: float) -> pd.DataFrame:
    out = frame.copy()
    for column in COLUMNS[:4]:
        mu = float(out[column].mean())
        out[column] = mu + (out[column].to_numpy() - mu) * factor
    high = np.maximum(out["high"].to_numpy(), np.maximum(out["open"], out["close"]))
    low = np.minimum(out["low"].to_numpy(), np.minimum(out["open"], out["close"]))
    out["high"] = high
    out["low"] = low
    return out


def _fixtures(context: int) -> dict[str, pd.DataFrame]:
    base = synthetic_ohlcv(context, 7)
    trending = base.copy()
    drift = np.linspace(0.0, 20.0, context)
    for column in COLUMNS[:4]:
        trending[column] = trending[column].to_numpy() + drift
    return {
        "random_walk": base,
        "trending": trending,
        "high_volatility": _stretch(base, 4.0),
    }


def section_e(predictor: object, torch: object, backend: str) -> dict[str, object]:
    context = 128
    horizon = 12
    repeats = 2 if quick() else 10
    draws = 10 if quick() else 50
    batch = 10
    log(f"e_samples repeats {repeats} draws {draws}")
    frame = synthetic_ohlcv(context, 7)
    x_ts, y_ts = regular_pair(context, horizon, "UTC")
    averaged = []
    singles = []
    for index in range(repeats):
        seed = seed_for(11, index)
        values, _ = one_predict(
            predictor, torch, backend, frame, x_ts, y_ts, horizon, 5, seed, "both"
        )
        averaged.append(values)
        values, _ = one_predict(
            predictor, torch, backend, frame, x_ts, y_ts, horizon, 1, seed, "both"
        )
        singles.append(values)
    avg = np.stack(averaged)
    single = np.stack(singles)
    counted, _ = one_predict(predictor, torch, backend, frame, x_ts, y_ts, horizon, 5, 7, "both")
    five = [
        one_predict(
            predictor, torch, backend, frame, x_ts, y_ts, horizon, 1, seed_for(7, index), "both"
        )[0]
        for index in range(5)
    ]
    mean_of_five = np.mean(np.stack(five), axis=0)
    disp_avg = float(avg[:, -1, 3].std(ddof=1))
    disp_single = float(single[:, -1, 3].std(ddof=1))
    batch_rows: dict[str, object] = {}
    for name, fixture in _fixtures(context).items():
        log(f"e_samples batch {name}")
        fx, fy = regular_pair(context, horizon, "UTC")
        single_close = []
        first_single = None
        for index in range(draws):
            values, _ = one_predict(
                predictor,
                torch,
                backend,
                fixture,
                fx,
                fy,
                horizon,
                1,
                seed_for(7, index),
                "both",
            )
            if index == 0:
                first_single = values
            single_close.append(float(values[-1, 3]))
        batch_close: list[float] = []
        first_row = None
        for start in range(0, draws, batch):
            stacked, _ = one_batch(
                predictor,
                torch,
                backend,
                fixture,
                fx,
                fy,
                horizon,
                batch,
                seed_for(7, start),
                "both",
            )
            if start == 0:
                first_row = stacked[0]
            batch_close.extend(float(item) for item in stacked[:, -1, 3])
        single_arr = np.asarray(single_close, dtype=np.float64)
        batch_arr = np.asarray(batch_close, dtype=np.float64)
        statistic, p_value = ks_2samp(single_arr, batch_arr)
        std_single = float(single_arr.std(ddof=1))
        std_batch = float(batch_arr.std(ddof=1))
        ratio = None if std_single == 0 else std_batch / std_single
        passed = bool(
            p_value >= GATE_P and ratio is not None and GATE_STD_LOW <= ratio <= GATE_STD_HIGH
        )
        assert first_single is not None and first_row is not None
        batch_rows[name] = {
            "draws": draws,
            "batch": batch,
            "D": statistic,
            "p_asymptotic": p_value,
            "mean_single": float(single_arr.mean()),
            "mean_batch": float(batch_arr.mean()),
            "mean_ratio_batch_over_single": None
            if single_arr.mean() == 0
            else float(batch_arr.mean() / single_arr.mean()),
            "std_single": std_single,
            "std_batch": std_batch,
            "std_ratio_batch_over_single": ratio,
            "gate_p_min": GATE_P,
            "gate_std_ratio": [GATE_STD_LOW, GATE_STD_HIGH],
            "gate_pass": passed,
            "same_seed_row_equal": bool(np.array_equal(first_single, first_row)),
            "same_seed_row_max_abs": float(np.max(np.abs(first_single - first_row))),
            "close_single": single_arr,
            "close_batch": batch_arr,
        }
    return {
        "status": "ok",
        "backend": backend,
        "context": context,
        "horizon": horizon,
        "averaging": {
            "sample_count": 5,
            "repeats": repeats,
            "shape": list(avg.shape[1:]),
            "dispersion_averaged_close_at_horizon": disp_avg,
            "dispersion_single_close_at_horizon": disp_single,
            "averaged_dispersion_smaller": bool(disp_avg < disp_single),
            "sample_count_5_vs_mean_of_five_seeds": {
                "shape": list(counted.shape),
                "equal": bool(np.array_equal(counted, mean_of_five)),
                "allclose": bool(np.allclose(counted, mean_of_five)),
                "max_abs": float(np.max(np.abs(counted - mean_of_five))),
                "single_seeds": [seed_for(7, index) for index in range(5)],
                "averaged_seed": 7,
            },
        },
        "batching": batch_rows,
        "ks_formula": ("D = sup |F-G|; p = kolmogorov_sf((sqrt(n*m/(n+m)) + 0.12 + 0.11/en) * D)"),
    }


def section_f(
    predictor: object,
    torch: object,
    backend: str,
    seed: int,
    seed_mode: str,
) -> dict[str, object]:
    context = 128
    horizon = 12
    frame = synthetic_ohlcv(context, 7)
    x_ts, y_ts = regular_pair(context, horizon, "UTC")
    used = None if seed_mode == "none" else seed
    values, elapsed = one_predict(
        predictor, torch, backend, frame, x_ts, y_ts, horizon, 1, used, seed_mode
    )
    return {
        "status": "ok",
        "backend": backend,
        "seed_mode": seed_mode,
        "seed": used,
        "context": context,
        "horizon": horizon,
        "seconds": elapsed,
        "shape": list(values.shape),
        "finite": bool(np.isfinite(values).all()),
        "sha256": digest(values),
        "values": values,
    }


def section_g(predictor: object, torch: object, backend: str) -> dict[str, object]:
    repeats = 1 if quick() else 3
    rows = []
    for context in (400, 512):
        for horizon in (1, 12, 48, 120):
            log(f"g_cost {backend} context {context} horizon {horizon}")
            frame = synthetic_ohlcv(context, 7)
            x_ts, y_ts = regular_pair(context, horizon, "UTC")
            _, warmup = one_predict(
                predictor, torch, backend, frame, x_ts, y_ts, horizon, 1, 7, "both"
            )
            samples = []
            for _ in range(repeats):
                _, elapsed = one_predict(
                    predictor, torch, backend, frame, x_ts, y_ts, horizon, 1, 7, "both"
                )
                samples.append(elapsed)
            row = {
                "context": context,
                "horizon": horizon,
                "warmup_s": warmup,
                "seconds": samples,
            }
            rows.append(row)
            emit("GPOINT", {"backend": backend, **row})
    fits = []
    for context in (400, 512):
        horizons: list[float] = []
        times: list[float] = []
        for row in rows:
            if row["context"] != context:
                continue
            for seconds in row["seconds"]:
                horizons.append(float(row["horizon"]))
                times.append(float(seconds))
        design_h = np.asarray(horizons, dtype=np.float64)
        observed = np.asarray(times, dtype=np.float64)
        design = np.column_stack([np.ones_like(design_h), design_h])
        coeff, _, _, _ = np.linalg.lstsq(design, observed, rcond=None)
        slope_a = float(coeff[0])
        slope_b = float(coeff[1])
        residual = observed - (slope_a + slope_b * design_h)
        ss_res = float(np.sum(residual**2))
        ss_tot = float(np.sum((observed - observed.mean()) ** 2))
        fits.append(
            {
                "context": context,
                "a": slope_a,
                "b": slope_b,
                "r_squared": None if ss_tot == 0 else 1.0 - ss_res / ss_tot,
                "n_points": len(times),
            }
        )
    return {
        "status": "ok",
        "backend": backend,
        "repeats": repeats,
        "formula": "t = a + b*H",
        "rows": rows,
        "fit": fits,
    }


def section_h(predictor: object, torch: object, backend: str) -> dict[str, object]:
    draws = 2 if quick() else 100
    horizon = 48
    context = 128
    frame = synthetic_ohlcv(context, 7)
    x_ts, y_ts = regular_pair(context, horizon, "UTC")
    invalid = 0
    negative = 0
    bars = 0
    nonfinite = False
    errors = 0
    first_error = None
    for index in range(draws):
        if index % 10 == 0:
            log(f"h_output {index}/{draws}")
        try:
            values, _ = one_predict(
                predictor,
                torch,
                backend,
                frame,
                x_ts,
                y_ts,
                horizon,
                1,
                seed_for(7, index),
                "both",
            )
        except Exception as exc:
            traceback.print_exc(file=sys.stderr)
            errors += 1
            if first_error is None:
                first_error = exc_text(exc)
            continue
        if not np.isfinite(values).all():
            nonfinite = True
        open_ = values[:, 0]
        high = values[:, 1]
        low = values[:, 2]
        close = values[:, 3]
        volume = values[:, 4]
        bad = (
            (high < open_)
            | (high < close)
            | (high < low)
            | (low > open_)
            | (low > close)
            | (low > high)
        )
        invalid += int(np.sum(bad))
        negative += int(np.sum(volume < 0))
        bars += int(values.shape[0])
    return {
        "status": "ok",
        "backend": backend,
        "context": context,
        "horizon": horizon,
        "fixture": "synthetic_ohlcv(128, seed=7)",
        "draws_requested": draws,
        "draws_ok": draws - errors,
        "errors": errors,
        "first_error": first_error,
        "bars": bars,
        "ohlc_invalid_bars": invalid,
        "ohlc_invalid_share": None if bars == 0 else invalid / bars,
        "negative_volume_bars": negative,
        "negative_volume_share": None if bars == 0 else negative / bars,
        "any_nonfinite": nonfinite,
    }


def mps_memory(torch: object, backend: str) -> tuple[int | None, int | None]:
    if backend != "mps":
        return None, None
    torch.mps.synchronize()  # type: ignore[attr-defined]
    return (
        int(torch.mps.current_allocated_memory()),  # type: ignore[attr-defined]
        int(torch.mps.driver_allocated_memory()),  # type: ignore[attr-defined]
    )


def run_cell(
    predictor: object,
    torch: object,
    backend: str,
    context: int,
    horizon: int,
    batch: int,
    samples: int,
    seed: int,
    mode: str,
    import_s: float,
    load_s: float,
    seed_how: str,
    emit_values: bool,
) -> None:
    frame = synthetic_ohlcv(context, seed)
    x_ts, y_ts = regular_pair(context, horizon, "UTC")

    def once(run_seed: int) -> tuple[np.ndarray, float]:
        if mode == "batch":
            return one_batch(
                predictor,
                torch,
                backend,
                frame,
                x_ts,
                y_ts,
                horizon,
                batch,
                run_seed,
                seed_how,
                samples,
            )
        total = 0.0
        last = None
        for index in range(batch):
            draw_seed = run_seed if batch == 1 else seed_for(run_seed, index)
            values, elapsed = one_predict(
                predictor,
                torch,
                backend,
                frame,
                x_ts,
                y_ts,
                horizon,
                samples,
                draw_seed,
                seed_how,
            )
            total += elapsed
            last = values
        assert last is not None
        return last, total

    _, first_s = once(seed)
    values, steady_s = once(seed)
    allocated, driver = mps_memory(torch, backend)
    payload: dict[str, object] = {
        "import_s": import_s,
        "load_s": load_s,
        "first_run_s": first_s,
        "steady_run_s": steady_s,
        "shape": list(values.shape),
        "finite": bool(np.isfinite(values).all()),
        "torch_mps_allocated": allocated,
        "torch_mps_driver": driver,
        "sha256": digest(values),
    }
    if emit_values:
        payload["values"] = values
    emit("CELL", payload)


def run_section(
    name: str,
    predictor: object,
    torch: object,
    backend: str,
    seed: int,
    seed_mode: str,
) -> dict[str, object]:
    if name == "a_513":
        return section_a(predictor, torch, backend)
    if name == "b_flat":
        return section_b(predictor, torch, backend)
    if name == "c_timestamps":
        return section_c(predictor, torch, backend)
    if name == "d_volume":
        return section_d(predictor, torch, backend)
    if name == "e_samples":
        return section_e(predictor, torch, backend)
    if name == "f_once":
        return section_f(predictor, torch, backend, seed, seed_mode)
    if name == "g_cost":
        return section_g(predictor, torch, backend)
    if name == "h_output":
        return section_h(predictor, torch, backend)
    raise ValueError(f"Unknown section {name}")


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser()
    parser.add_argument("--backend", choices=["cpu", "mps"], required=True)
    parser.add_argument("--model-dir", default="")
    parser.add_argument("--tokenizer-dir", default="")
    parser.add_argument("--context", type=int)
    parser.add_argument("--horizon", type=int)
    parser.add_argument("--batch", type=int)
    parser.add_argument("--samples", type=int, default=1)
    parser.add_argument("--seed", type=int, default=7)
    parser.add_argument("--mode", choices=["singles", "batch"], default="singles")
    parser.add_argument("--sections", default="")
    parser.add_argument("--seed-mode", choices=["both", "cpu", "none"], default="")
    parser.add_argument("--seed-how", choices=["manual", "both", "none"], default="")
    parser.add_argument("--hold-after-load", action="store_true")
    parser.add_argument("--emit-values", action="store_true")
    return parser.parse_args()


def _seed_how(args: argparse.Namespace) -> str:
    if args.seed_how:
        return str(args.seed_how)
    if args.seed_mode == "cpu":
        return "manual"
    if args.seed_mode == "none":
        return "none"
    return "both"


def main() -> int:
    sys.dont_write_bytecode = True
    refuse_real_data_dir()
    args = parse_args()
    os.environ["HF_HUB_OFFLINE"] = "1"
    os.environ["PYTHONDONTWRITEBYTECODE"] = "1"
    started = time.perf_counter()
    torch, kronos_cls, tokenizer_cls, predictor_cls = import_kronos()
    import_s = time.perf_counter() - started
    if args.backend == "mps" and not torch.backends.mps.is_available():
        emit(
            "FATAL",
            {
                "status": "not_run",
                "reason": "torch.backends.mps.is_available() is false",
                "backend": "mps",
            },
        )
        return 0
    model_dir = args.model_dir
    tokenizer_dir = args.tokenizer_dir
    if not model_dir or not tokenizer_dir:
        resolved_model, resolved_tokenizer = snapshot_dirs()
        model_dir = model_dir or str(resolved_model)
        tokenizer_dir = tokenizer_dir or str(resolved_tokenizer)
    load_started = time.perf_counter()
    try:
        predictor = build_predictor(
            torch,
            kronos_cls,
            tokenizer_cls,
            predictor_cls,
            model_dir,
            tokenizer_dir,
            args.backend,
        )
    except Exception as exc:
        traceback.print_exc(file=sys.stderr)
        emit("FATAL", {"status": "error", "exception": exc_text(exc), "backend": args.backend})
        return 1
    load_s = time.perf_counter() - load_started
    emit(
        "META",
        {
            "torch": torch.__version__,
            "import_s": import_s,
            "load_s": load_s,
            "mps_available": bool(torch.backends.mps.is_available()),
            "backend": args.backend,
        },
    )
    print("LOADED", flush=True)
    if args.hold_after_load:
        while True:
            time.sleep(0.5)
    names = [item for item in args.sections.split(",") if item]
    if names:
        for name in names:
            log(f"section {name} start")
            try:
                payload = run_section(
                    name, predictor, torch, args.backend, args.seed, _seed_how(args)
                )
            except Exception as exc:
                traceback.print_exc(file=sys.stderr)
                payload = {"status": "error", "exception": exc_text(exc), "backend": args.backend}
            payload["section"] = name
            emit("CONTRACT", payload)
            log(f"section {name} done")
        return 0
    if args.context is None or args.horizon is None or args.batch is None:
        emit("FATAL", {"status": "error", "exception": "context, horizon and batch are required"})
        return 1
    run_cell(
        predictor,
        torch,
        args.backend,
        args.context,
        args.horizon,
        args.batch,
        args.samples,
        args.seed,
        args.mode,
        import_s,
        load_s,
        _seed_how(args),
        args.emit_values,
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
