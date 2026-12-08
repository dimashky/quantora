"""Spike 6: numpy baselines against statsmodels, when that library is already installed.

The engine does not depend on statsmodels. Run this only with an extra, offline if the
wheel is already cached:

    cd engine && uv run --with statsmodels python bench/phase3c/spike6_baselines.py
"""

from __future__ import annotations

import json
import platform
import time
from pathlib import Path

import numpy as np

OUT = (
    Path(__file__).resolve().parents[2] / "bench" / "results" / "phase3c" / "spike6_baselines.json"
)


def _not_run(reason: str) -> dict[str, object]:
    return {
        "status": "not_run",
        "reason": reason,
        "machine": platform.platform(),
        "owner_command": (
            "cd engine && uv run --with statsmodels python bench/phase3c/spike6_baselines.py"
        ),
        "rulings": [
            "Ruling: statsmodels was not imported, so smoothing and ARIMA stay out of the engine.",
            "Ruling: the engine ships last, drift, moving average, and seasonal naive on numpy.",
        ],
    }


def main() -> None:
    try:
        import statsmodels.tsa.api as tsa  # type: ignore[import-not-found]
    except Exception as exc:
        _write(_not_run(f"{type(exc).__name__}: {exc}"))
        return
    close = np.array([100, 101, 103, 102, 106, 105, 108, 107, 111, 110], dtype=np.float64)
    started = time.perf_counter()
    last = float(close[-1])
    window = close[-5:]
    average = float(np.mean(window))
    season = 5
    seasonal = float(close[close.size - season])
    drift = float(np.mean(np.diff(close)))
    numpy_ses = _ses(close, 0.4)
    fit = tsa.SimpleExpSmoothing(close, initialization_method="known", initial_level=close[0]).fit(
        smoothing_level=0.4, optimized=False
    )
    stats_ses = float(np.asarray(fit.forecast(1))[0])
    elapsed = time.perf_counter() - started
    agree = abs(numpy_ses - stats_ses) < 1e-6
    _write(
        {
            "status": "ok" if agree else "mismatch",
            "elapsed_s": elapsed,
            "numpy": {
                "last": last,
                "ma": average,
                "seasonal": seasonal,
                "drift": drift,
                "ses": numpy_ses,
            },
            "statsmodels_ses": stats_ses,
            "rulings": [
                "Ruling: last, moving average, seasonal naive, and drift do not need statsmodels.",
                (
                    "Ruling: a fixed-alpha numpy smoother matches statsmodels on this window."
                    if agree
                    else "Ruling: numpy smoothing does not match, so smoothing stays out."
                ),
                "Ruling: ARIMA stays out. A fixed-order fit is not required here.",
            ],
        }
    )


def _ses(close: np.ndarray, alpha: float) -> float:
    level = float(close[0])
    for value in close[1:]:
        level = alpha * float(value) + (1 - alpha) * level
    return level


def _write(body: dict[str, object]) -> None:
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(body, indent=2) + "\n")
    print(f"wrote {OUT} status={body['status']}")
    for line in body["rulings"]:  # type: ignore[union-attr]
        print(line)


if __name__ == "__main__":
    main()
