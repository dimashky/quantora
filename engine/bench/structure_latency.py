"""Structure benchmark: latency of `POST /analysis/levels`, `mtf` and `patterns`.

    cd engine && uv run python bench/structure_latency.py

Seeds random-walk bars (20,000 per timeframe: 5m, 1h and 1D) into a temporary data folder
(deleted afterwards) through the real stores, then calls both endpoints in process through the
real app, several times each. For patterns it reports the detections and history counts
returned. For levels it also reports how many clusters were scored and
how many times and how long the pure-Python `level_history` loop ran (levels are ranked and
capped to 12 first, so it runs for at most the 12 kept levels). Makes no network call and never
touches your real Quantora data.
"""

import argparse
import json
import os
import platform
import statistics
import subprocess
import tempfile
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import numpy as np
import pyarrow as pa
from fastapi.testclient import TestClient

from quantora_engine.analysis import levels as levels_mod
from quantora_engine.api.app import create_app
from quantora_engine.context import EngineContext
from quantora_engine.core.paths import ENV_VAR, DataPaths
from quantora_engine.core.secrets import SecretStore
from quantora_engine.data.bars import merge_bars
from quantora_engine.data.providers.base import TF_MS
from quantora_engine.data.symbols import SymbolRef

OUT_DIR = Path(__file__).parent / "results"
END_MS = 1_735_689_600_000
TOKEN = "bench-token-0123456789abcdef0123456789abcdef"
PORT = 48124
SOURCE = "alpaca"
TFS = ("5m", "1h", "1D")


def _git(*args: str) -> str:
    out = subprocess.run(
        ["git", *args], capture_output=True, text=True, cwd=Path(__file__).parent, check=False
    )
    return out.stdout.strip()


def _seed(ctx: EngineContext, iid: int, tf: str, n: int, seed: int) -> None:
    rng = np.random.default_rng(seed)
    step = TF_MS[tf]
    ts = END_MS - step * n + step * np.arange(n, dtype=np.int64)
    close = 100.0 * np.exp(np.cumsum(rng.normal(0.0, 0.004, n)))
    open_ = np.concatenate([[100.0], close[:-1]])
    wick = np.abs(rng.normal(0.0, 0.002, (2, n)))
    page = pa.table(
        {
            "ts": pa.array(ts, pa.int64()).cast(pa.timestamp("ms", tz="UTC")),
            "open": open_,
            "high": np.maximum(open_, close) * (1.0 + wick[0]),
            "low": np.minimum(open_, close) * (1.0 - wick[1]),
            "close": close,
            "volume": rng.lognormal(3.0, 0.8, n),
            "session": ["regular"] * n,
        }
    )
    merge_bars(ctx.market_db, iid, tf, SOURCE, page)
    ctx.coverage.upsert_from_bars(
        iid, tf, SOURCE, volume_scope="consolidated", turnover_kind="none"
    )


def _time(fn: Any, runs: int) -> dict[str, Any]:
    secs = []
    last = None
    for _ in range(runs):
        t = time.perf_counter()
        last = fn()
        secs.append(time.perf_counter() - t)
    return {
        "min_s": round(min(secs), 3),
        "median_s": round(statistics.median(secs), 3),
        "max_s": round(max(secs), 3),
        "runs": runs,
        "last": last,
    }


def run(bars: int, runs: int) -> dict[str, Any]:
    with tempfile.TemporaryDirectory(prefix="quantora-bench-") as tmp:
        os.environ[ENV_VAR] = tmp
        ctx = EngineContext.create(DataPaths.from_env(), SecretStore())
        try:
            ref = SymbolRef(
                provider="alpaca",
                provider_symbol="BENCH",
                symbol="BENCH",
                asset_class="equity",
                tz="America/New_York",
            )
            iid = ctx.instruments.add(ref).id
            for i, tf in enumerate(TFS):
                _seed(ctx, iid, tf, bars, 7 + i)
            calls = {"n": 0, "seconds": 0.0}
            original = levels_mod.level_history

            def timed(*a: Any, **kw: Any) -> Any:
                t = time.perf_counter()
                try:
                    return original(*a, **kw)
                finally:
                    calls["n"] += 1
                    calls["seconds"] += time.perf_counter() - t

            levels_mod.level_history = timed  # type: ignore[assignment]
            app = create_app(ctx, TOKEN, lambda: PORT)
            auth = {"Authorization": f"Bearer {TOKEN}"}
            result: dict[str, Any] = {"levels": {}, "mtf": {}, "patterns": {}}
            with TestClient(app, base_url=f"http://127.0.0.1:{PORT}") as client:
                step = TF_MS["1h"]
                window = {"start": END_MS - step * bars, "end": END_MS}
                cases = {
                    "default (k=5, tolerance 0.5 ATR, min_touches 2)": {},
                    "k=2, tolerance 0.5 ATR": {"k": 2},
                    "k=2, tolerance 0.1 ATR (many small clusters)": {"k": 2, "tolerance_atr": 0.1},
                }
                for name, over in cases.items():
                    body = {"instrument_id": iid, "tf": "1h", **window, **over}

                    def post(b: dict[str, Any] = body) -> dict[str, Any]:
                        r = client.post("/analysis/levels", json=b, headers=auth)
                        assert r.status_code == 200, r.text
                        d = r.json()
                        return {"levels": len(d["levels"]), "pivots": d["pivots"]}

                    calls.update(n=0, seconds=0.0)
                    res = _time(post, runs)
                    res["level_history_calls_per_request"] = calls["n"] // runs
                    res["level_history_mean_s"] = round(calls["seconds"] / runs, 3)
                    result["levels"][name] = res

                pattern_cases = {
                    "default (k=5, all kinds, horizon 20)": {},
                    "k=2, all kinds, horizon 20": {"k": 2},
                }
                for name, over in pattern_cases.items():
                    pbody = {"instrument_id": iid, "tf": "1h", **window, **over}

                    def post_patterns(b: dict[str, Any] = pbody) -> dict[str, Any]:
                        r = client.post("/analysis/patterns", json=b, headers=auth)
                        assert r.status_code == 200, r.text
                        d = r.json()
                        return {
                            "detections_returned": len(d["detections"]),
                            "history_counts": {h["kind"]: h["count"] for h in d["history"]},
                        }

                    result["patterns"][name] = _time(post_patterns, runs)

                def post_mtf() -> dict[str, Any]:
                    r = client.post("/analysis/mtf", json={"instrument_id": iid}, headers=auth)
                    assert r.status_code == 200, r.text
                    return {"timeframes": [t["tf"] for t in r.json()["timeframes"]]}

                result["mtf"] = _time(post_mtf, runs)
            levels_mod.level_history = original  # type: ignore[assignment]
            result["bars_per_timeframe"] = bars
            result["timeframes_seeded"] = list(TFS)
        finally:
            ctx.close()
    result.update(
        machine=f"{ctx.hardware.chip}, {ctx.hardware.memsize_bytes // 2**30} GB",
        macos=platform.mac_ver()[0],
        commit=_git("rev-parse", "--short", "HEAD"),
        dirty=bool(_git("status", "--porcelain", "--", "..")),
        finished_at=datetime.now(UTC).isoformat(timespec="seconds"),
    )
    return result


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0] if __doc__ else None)
    parser.add_argument("--bars", type=int, default=20_000)
    parser.add_argument("--runs", type=int, default=5)
    parser.add_argument("--out", type=Path, default=OUT_DIR / "structure_latency.json")
    args = parser.parse_args()
    result = run(args.bars, args.runs)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(result, indent=2) + "\n")
    print(json.dumps(result, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
