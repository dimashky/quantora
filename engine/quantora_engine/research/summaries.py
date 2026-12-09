"""Deterministic compressors: a tool result becomes a small, stable dict.

Pure functions. Floats are rounded to 4 significant figures, lists are cut to a few items with
the real count kept beside them, and a byte cap is enforced. Nothing here invents a value.
"""

import json
import math
from typing import Any

import numpy as np
from numpy.typing import NDArray

DEFAULT_CAP = 2048
DROP_KEYS = frozenset({"evidence", "definitions_version", "rules", "notes"})


def sig(x: float, digits: int = 4) -> float | int | None:
    """Round to significant figures; undefined numbers become None."""
    if x is None or isinstance(x, bool) or not math.isfinite(x):
        return None
    if x == 0:
        return 0
    rounded = round(x, digits - 1 - int(math.floor(math.log10(abs(x)))))
    return int(rounded) if float(rounded).is_integer() and abs(rounded) < 1e15 else rounded


def compact(value: Any, max_items: int = 8) -> Any:
    """Round numbers, drop bulky bookkeeping keys, cut long lists (keeping `<key>_total`)."""
    if isinstance(value, bool) or value is None or isinstance(value, str):
        return value
    if isinstance(value, int | float | np.integer | np.floating):
        return sig(float(value)) if not isinstance(value, int) else value
    if isinstance(value, dict):
        out: dict[str, Any] = {}
        for k, v in value.items():
            if k in DROP_KEYS:
                continue
            if isinstance(v, list) and len(v) > max_items:
                out[k] = [compact(i, max_items) for i in v[:max_items]]
                out[f"{k}_total"] = len(v)
            else:
                out[k] = compact(v, max_items)
        return out
    if isinstance(value, list | tuple):
        return [compact(i, max_items) for i in value[: max_items * 2]]
    return str(value)


def size(summary: dict[str, Any]) -> int:
    return len(json.dumps(summary, separators=(",", ":"), allow_nan=False).encode())


def fit(summary: dict[str, Any], cap: int = DEFAULT_CAP) -> dict[str, Any]:
    """Halve the longest list until the summary fits; say so in `reduced`."""
    reduced: list[str] = []
    out = summary
    for _ in range(64):
        if size(out) <= cap - (40 if reduced else 0):  # room for the `reduced` note
            break
        target = _longest_list(out)
        if target is None:
            break
        holder, key = target
        before = len(holder[key])
        holder[f"{key}_total"] = holder.get(f"{key}_total", before)
        holder[key] = holder[key][: max(1, before // 2)]
        reduced.append(key)
    if reduced:
        out["reduced"] = sorted(set(reduced))
    return out


def _longest_list(node: Any) -> tuple[dict[str, Any], str] | None:
    best: tuple[dict[str, Any], str] | None = None
    best_len = 1
    stack = [node]
    while stack:
        cur = stack.pop()
        if isinstance(cur, dict):
            for k, v in cur.items():
                if isinstance(v, list):
                    if len(v) > best_len:
                        best, best_len = (cur, k), len(v)
                    stack.extend(v)
                elif isinstance(v, dict):
                    stack.append(v)
        elif isinstance(cur, list):
            stack.extend(cur)
    return best


def quality_flags(evidence: dict[str, Any] | None) -> list[str]:
    """Flags an evidence block carries: counts per flagged bar kind, and provisional data."""
    if not evidence:
        return []
    flags = [f"{k}:{int(v)}" for k, v in sorted((evidence.get("flagged_counts") or {}).items())]
    if (evidence.get("provisional") or {}).get("active"):
        flags.append("provisional")
    return flags


def merge_flags(evidences: list[dict[str, Any]]) -> list[str]:
    totals: dict[str, int] = {}
    other: set[str] = set()
    for ev in evidences:
        for f in quality_flags(ev):
            if ":" in f:
                k, n = f.split(":")
                totals[k] = totals.get(k, 0) + int(n)
            else:
                other.add(f)
    return [f"{k}:{n}" for k, n in sorted(totals.items())] + sorted(other)


# -- tool-specific -----------------------------------------------------------


def summarise_coverage(
    datasets: list[dict[str, Any]], issue_counts: dict[str, int]
) -> dict[str, Any]:
    rows = [
        {
            "tf": d["timeframe"],
            "source": d["source"],
            "primary": d["is_primary"],
            "bars": d["bar_count"],
            "start_ms": d["start_ts"],
            "end_ms": d["end_ts"],
            "volume_scope": d["volume_scope"],
        }
        for d in datasets
    ]
    return {"datasets": rows, "issues": dict(sorted(issue_counts.items()))}


def _pct(a: float, b: float) -> float | None:
    return sig((a / b - 1.0) * 100.0) if b else None


def summarise_prices(
    ts: NDArray[np.int64],
    high: NDArray[np.float64],
    low: NDArray[np.float64],
    close: NDArray[np.float64],
    gap_bars: int,
    missing_volume: int,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """(observed, calculated) summaries of the latest window."""
    last = float(close[-1])
    hi_i, lo_i = int(np.argmax(high)), int(np.argmin(low))
    observed = {
        "bars": int(len(ts)),
        "first_ts_ms": int(ts[0]),
        "last_ts_ms": int(ts[-1]),
        "last_close": sig(last),
        "window_high": sig(float(high[hi_i])),
        "window_high_ts_ms": int(ts[hi_i]),
        "window_low": sig(float(low[lo_i])),
        "window_low_ts_ms": int(ts[lo_i]),
        "gap_bars": gap_bars,
        "missing_volume_bars": missing_volume,
    }
    returns = {
        f"{n}_bars_pct": _pct(last, float(close[-1 - n])) for n in (1, 5, 20, 60) if len(close) > n
    }
    drawdown = float(np.max(np.maximum.accumulate(close) - close) / max(np.max(close), 1e-12))
    calculated = {
        "returns": returns,
        "max_drawdown_pct": sig(drawdown * 100.0),
        "from_window_high_pct": _pct(last, float(high[hi_i])),
        "from_window_low_pct": _pct(last, float(low[lo_i])),
    }
    return observed, calculated


def summarise_indicators(
    columns: dict[str, NDArray[np.float64]], families: dict[str, str], tail: int = 5
) -> dict[str, Any]:
    """Latest value and a short tail per column. A column that is all null says so."""
    out: dict[str, Any] = {}
    for name, arr in columns.items():
        valid = arr[~np.isnan(arr)]
        entry: dict[str, Any] = {"family": families.get(name.split(".")[0], "unknown")}
        if len(valid) == 0:
            entry["latest"] = None
            entry["note"] = "no valid values in this window"
        else:
            entry["latest"] = sig(float(arr[-1])) if not np.isnan(arr[-1]) else None
            entry["tail"] = [sig(float(v)) for v in arr[-tail:]]
        out[name] = entry
    return {"indicators": out}
