"""Analysis benchmark: the 8 heaviest distinct indicators over a long synthetic 1m series.

    cd engine && uv run python bench/analysis_compute.py --profile economy --bars 2600000 --tf 1m

Synthesises bars into a temporary data folder (deleted afterwards) through the real stores,
then runs the indicators over the whole series three times: cold (empty cache), warm (all
cached) and after 100 more bars arrive. Makes no network call and never touches your real
Quantora data. Samples the process's `phys_footprint` every 250 ms and prints one line for
docs/HARDWARE.md. Exits non-zero only when the peak footprint passes the profile's engine
budget. Cache pressure is reported, not failed on: `cache_within_cap` and `cache_thrash` say
whether the cache held everything, because the cap decides recompute time, never correctness.

The default is the 8 distinct indicators with the most output columns (24 columns, one request),
the heaviest set the app can ask for without repeating an indicator. `--indicators all` is a
stress run of every indicator the timeframe allows (25 on crypto 1m, which refuses
`relvol_tod`) in four requests (more columns than the Economy cache holds), and
`--indicators a,b,c` runs that subset in requests of at most 8. Eight instances of one
multi-output indicator with different parameters can be heavier than either (8 Ichimoku is 40
columns). Each cold or append run is a `compute_analysis` task, as the app would run it.
"""

import argparse
import asyncio
import json
import os
import platform
import subprocess
import tempfile
import threading
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import numpy as np
import pyarrow as pa

from quantora_engine.analysis import chunks
from quantora_engine.analysis.annualise import bars_per_day
from quantora_engine.analysis.registry import MAX_SLOTS_PER_DAY, REGISTRY, Spec, validate_specs
from quantora_engine.analysis.service import MAX_WINDOW_BARS, PlanOutdated, SeriesRequest
from quantora_engine.analysis.task import interactive_ceiling_rows, submit_compute
from quantora_engine.context import EngineContext
from quantora_engine.core.paths import ENV_VAR, DataPaths
from quantora_engine.core.secrets import SecretStore
from quantora_engine.data.bars import merge_bars
from quantora_engine.data.providers.base import TF_MS
from quantora_engine.data.symbols import SymbolRef
from quantora_engine.hardware.footprint import phys_footprint
from quantora_engine.resources.profiles import PROFILES

MB = 2**20
SAMPLE_S = 0.25
PAGE_ROWS = 100_000
SOURCE = "binance"
END_MS = 1_735_689_600_000  # 2025-01-01 00:00 UTC: the series ends here, so runs are repeatable
DONE = ("completed", "failed", "cancelled", "interrupted")
OUT_DIR = Path(__file__).parent / "results"
HEAVIEST_8 = ["ichimoku", "swing", "adx", "keltner", "bbands", "macd", "supertrend", "stoch"]
GROUPS: list[list[str]] = [
    ["sma", "ema", "bbands", "rsi", "macd", "atr", "obv", "vwap"],
    ["relvol", "stoch", "willr", "roc", "cci", "cmf", "mfi", "hv"],
    ["adx", "supertrend", "keltner", "ad", "stochrsi", "ichimoku"],
    ["relvol_tod", "pv_flow", "breakout", "swing"],
]


class Sampler(threading.Thread):
    """Tracks the peak footprint of this process, overall and since the last `phase_peak`."""

    def __init__(self) -> None:
        super().__init__(daemon=True)
        self._stop_event = threading.Event()
        self._lock = threading.Lock()
        self.peak = 0
        self._phase = 0
        self.samples = 0

    def run(self) -> None:
        while not self._stop_event.wait(SAMPLE_S):
            self.sample()

    def sample(self) -> None:
        fp = phys_footprint(os.getpid()) or 0
        with self._lock:
            self.peak = max(self.peak, fp)
            self._phase = max(self._phase, fp)
            self.samples += 1

    def phase_peak(self) -> int:
        """The peak since the last call (taking one more sample first), then start over."""
        self.sample()
        with self._lock:
            peak, self._phase = self._phase, 0
        return peak

    def finish(self) -> None:
        self._stop_event.set()
        self.join()
        self.sample()


def _git(*args: str) -> str:
    out = subprocess.run(
        ["git", *args], capture_output=True, text=True, cwd=Path(__file__).parent, check=False
    )
    return out.stdout.strip()


def _page(rng: np.random.Generator, ts: np.ndarray, last_close: float) -> tuple[pa.Table, float]:
    """A random-walk page of 1m crypto bars, volume always present."""
    n = len(ts)
    close = last_close * np.exp(np.cumsum(rng.normal(0.0, 0.0005, n)))
    open_ = np.concatenate([[last_close], close[:-1]])
    wick = np.abs(rng.normal(0.0, 0.0003, (2, n)))
    high = np.maximum(open_, close) * (1.0 + wick[0])
    low = np.minimum(open_, close) * (1.0 - wick[1])
    volume = rng.lognormal(3.0, 0.8, n)
    table = pa.table(
        {
            "ts": pa.array(ts, pa.int64()).cast(pa.timestamp("ms", tz="UTC")),
            "open": open_,
            "high": high,
            "low": low,
            "close": close,
            "volume": volume,
            "session": ["na"] * n,
        }
    )
    return table, float(close[-1])


def _synthesise(
    ctx: EngineContext, iid: int, tf: str, first_ts: int, n: int, seed: int, start_close: float
) -> float:
    """Merge `n` bars from `first_ts` in pages; returns the last close."""
    step = TF_MS[tf]
    rng = np.random.default_rng(seed)
    close = start_close
    for lo in range(0, n, PAGE_ROWS):
        ts = first_ts + step * np.arange(lo, min(lo + PAGE_ROWS, n), dtype=np.int64)
        page, close = _page(rng, ts, close)
        merge_bars(ctx.market_db, iid, tf, SOURCE, page)
    ctx.coverage.upsert_from_bars(
        iid, tf, SOURCE, volume_scope="single_venue", turnover_kind="none"
    )
    return close


def _requests(
    groups: list[list[str]], tf: str, iid: int, start: int, end: int
) -> list[SeriesRequest]:
    return [
        SeriesRequest(
            iid,
            tf,
            SOURCE,
            "split",
            "all",
            start,
            end,
            tuple(validate_specs([Spec(id=i) for i in ids], tf=tf, asset_class="crypto")),
        )  # fmt: skip
        for ids in groups
    ]


async def _run_tasks(ctx: EngineContext, reqs: list[SeriesRequest]) -> dict[str, Any]:
    """Compute each request as a `compute_analysis` task, one after the other."""
    began = time.monotonic()
    chunks_done = 0
    for r in reqs:
        task_id = submit_compute(ctx, r)
        while (rec := ctx.queue.get(task_id)).state not in DONE:
            await asyncio.sleep(0.05)
        if rec.state != "completed":
            msg = rec.error.message if rec.error else rec.state
            raise RuntimeError(f"compute_analysis {rec.state}: {msg}")
        chunks_done += int((rec.result or {}).get("chunks", 0))
    return {"seconds": round(time.monotonic() - began, 2), "chunks_computed": chunks_done}


def _read_all(ctx: EngineContext, reqs: list[SeriesRequest]) -> dict[str, Any]:
    """Plan and read every request's window; nothing must be left to compute."""
    t = time.monotonic()
    stale = 0
    rows = 0
    plans = []
    for r in reqs:
        plan = ctx.analysis.plan(r)
        stale += plan.stale_chunks
        plans.append(plan)
    plan_s = time.monotonic() - t
    t = time.monotonic()
    for plan in plans:
        if plan.stale_chunks == 0:
            table, _ = ctx.analysis.read(plan, provisional=False, notes=[])
            rows = max(rows, table.num_rows)
    return {
        "stale_chunks": stale,
        "plan_seconds": round(plan_s, 3),
        "read_seconds": round(time.monotonic() - t, 3),
        "window_rows": rows,
    }


def _scan_cost(ctx: EngineContext, req: SeriesRequest) -> dict[str, Any]:
    """The cost `read` pays for an output that never becomes valid: it loads every chunk of
    the series before the window to look for the first non-null value (ledger, Task 7)."""
    plan = ctx.analysis.plan(req)
    sp = plan.specs[0]
    t = time.monotonic()
    try:
        for i in range(len(plan.chunks)):
            ctx.analysis._chunk_values(plan, sp, i)
    except PlanOutdated:  # the cache evicted a chunk of this request: nothing to time
        return {"spec": sp.spec.key, "chunks": len(plan.chunks), "seconds": None}
    seconds = round(time.monotonic() - t, 2)
    return {"spec": sp.spec.key, "chunks": len(plan.chunks), "seconds": seconds}


def _groups(indicators: str | None, tf: str) -> list[list[str]]:
    """The 8 heaviest by default, `all` for every indicator in four requests, else a
    comma-separated subset in requests of at most 8. `relvol_tod` is skipped (with a note) on a
    timeframe the engine refuses it on for 24/7 markets: this bench's data is crypto."""
    if indicators is None:
        return [HEAVIEST_8]
    ids = [i for g in GROUPS for i in g] if indicators == "all" else indicators.split(",")
    unknown = [i for i in ids if i not in REGISTRY]
    if unknown or len(set(ids)) != len(ids):
        raise SystemExit(f"unknown or repeated indicator ids: {unknown or ids}")
    per_day = bars_per_day(tf, "crypto") or 0
    if "relvol_tod" in ids and per_day > MAX_SLOTS_PER_DAY:
        print(f"note: relvol_tod skipped, crypto {tf} has {per_day} bars a day (limit 500)")
        ids = [i for i in ids if i != "relvol_tod"]
    if indicators == "all":
        return [[i for i in g if i in ids] for g in GROUPS if any(i in ids for i in g)]
    return [ids[i : i + 8] for i in range(0, len(ids), 8)]


def _cache_bytes(ctx: EngineContext) -> tuple[int, int]:
    """(logical bytes the cap counts, bytes of the cache file on disk)."""
    ctx.market_db.checkpoint()
    disk = sum(p.stat().st_size for p in ctx.paths.cache.glob("analysis.duckdb*"))
    return ctx.analysis_cache.size_bytes(), disk


async def run(args: argparse.Namespace) -> dict[str, Any]:
    groups = _groups(args.indicators, args.tf)
    with tempfile.TemporaryDirectory(prefix="quantora-bench-") as tmp:
        os.environ[ENV_VAR] = tmp  # a temporary folder, never the real data
        ctx = EngineContext.create(DataPaths.from_env(), SecretStore())
        sampler = Sampler()
        try:
            profile = await ctx.apply_profile(args.profile)
            ref = SymbolRef(
                provider="binance",
                provider_symbol="BENCHUSDT",
                symbol="BENCHUSDT",
                asset_class="crypto",
                tz="UTC",
            )
            iid = ctx.instruments.add(ref).id
            step = TF_MS[args.tf]
            first = END_MS - step * args.bars
            baseline = phys_footprint(os.getpid()) or 0
            sampler.start()

            t = time.monotonic()
            last_close = await asyncio.to_thread(
                _synthesise, ctx, iid, args.tf, first, args.bars, 7, 100.0
            )
            synth_s = time.monotonic() - t
            synth_peak = sampler.phase_peak()

            last_ts = first + step * (args.bars - 1)
            window = min(args.bars, MAX_WINDOW_BARS)
            reqs = _requests(groups, args.tf, iid, last_ts - step * (window - 1), last_ts)
            n_chunks = len(ctx.analysis.plan(reqs[0]).chunks)
            ceiling = interactive_ceiling_rows(profile)

            cold = await _run_tasks(ctx, reqs)
            cold_read = await asyncio.to_thread(_read_all, ctx, reqs)
            cold["stale_chunks_after"] = cold_read["stale_chunks"]
            cold["read_seconds"] = cold_read["read_seconds"]
            cold["peak_footprint_mb"] = round(sampler.phase_peak() / MB, 1)
            cache_cold, disk_cold = await asyncio.to_thread(_cache_bytes, ctx)

            warm = await asyncio.to_thread(_read_all, ctx, reqs)
            warm_task = await _run_tasks(ctx, reqs)  # all cached: computes nothing
            warm["task_seconds"] = warm_task["seconds"]
            warm["task_chunks_computed"] = warm_task["chunks_computed"]
            warm["peak_footprint_mb"] = round(sampler.phase_peak() / MB, 1)

            scan = await asyncio.to_thread(_scan_cost, ctx, reqs[0])
            sampler.phase_peak()

            n_new = args.append
            await asyncio.to_thread(
                _synthesise, ctx, iid, args.tf, last_ts + step, n_new, 11, last_close
            )
            new_last = last_ts + step * n_new
            reqs = _requests(groups, args.tf, iid, new_last - step * (window - 1), new_last)
            stale_before = (await asyncio.to_thread(_read_all, ctx, reqs))["stale_chunks"]
            append = await _run_tasks(ctx, reqs)
            after = await asyncio.to_thread(_read_all, ctx, reqs)
            append.update(
                stale_chunks=stale_before,
                stale_chunks_after=after["stale_chunks"],
                read_seconds=after["read_seconds"],
                peak_footprint_mb=round(sampler.phase_peak() / MB, 1),
            )
            cache_bytes, disk_bytes = await asyncio.to_thread(_cache_bytes, ctx)
            sampler.finish()

            cap = profile.analysis_cache_mb * MB
            peak_mb = round(sampler.peak / MB, 1)
            within_budget = sampler.peak / MB <= profile.engine_budget_mb
            cache_within_cap = cache_bytes <= cap
            thrash = (
                cold["stale_chunks_after"] > 0
                or warm["stale_chunks"] > 0
                or append["stale_chunks_after"] > 0
            )  # the cache could not hold what was computed: informational
            result: dict[str, Any] = {
                "machine": f"{ctx.hardware.chip}, {ctx.hardware.memsize_bytes // 2**30} GB",
                "macos": platform.mac_ver()[0],
                "profile": profile.name,
                "engine_budget_mb": profile.engine_budget_mb,
                "cache_cap_mb": profile.analysis_cache_mb,
                "commit": _git("rev-parse", "--short", "HEAD"),
                "dirty": bool(_git("status", "--porcelain", "--", "..")),
                "timeframe": args.tf,
                "bars": args.bars,
                "bars_appended": n_new,
                "chunks": n_chunks,
                "chunk_bars": chunks.CHUNK_BARS,
                "indicators": [i for g in groups for i in g],
                "outputs": sum(len(REGISTRY[i].outputs) for g in groups for i in g),
                "window_bars": window,
                "interactive_ceiling_rows": ceiling,
                "synthesise_seconds": round(synth_s, 1),
                "synthesise_peak_footprint_mb": round(synth_peak / MB, 1),
                "cold": cold,
                "warm": warm,
                "append": append,
                "first_valid_scan": scan,
                "baseline_footprint_mb": round(baseline / MB, 1),
                "peak_footprint_mb": peak_mb,
                "samples": sampler.samples,
                "sample_interval_ms": int(SAMPLE_S * 1000),
                "cache_bytes_after_cold": cache_cold,
                "cache_disk_bytes_after_cold": disk_cold,
                "cache_bytes": cache_bytes,
                "cache_disk_bytes": disk_bytes,
                "within_budget": within_budget,
                "cache_within_cap": cache_within_cap,
                "cache_thrash": thrash,
                "ok": within_budget,
                "finished_at": datetime.now(UTC).isoformat(timespec="seconds"),
            }
        finally:
            await ctx.queue.shutdown(timeout_s=1)
            await ctx.gateway.aclose()
            ctx.bus.close()
            ctx.close()
    return result


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0] if __doc__ else None)
    parser.add_argument("--profile", choices=sorted(PROFILES), default="economy")
    parser.add_argument("--bars", type=int, default=2_600_000)
    parser.add_argument("--tf", default="1m", choices=sorted(TF_MS))
    parser.add_argument("--append", type=int, default=100)
    parser.add_argument(
        "--indicators",
        default=None,
        help="`all` (all 25, stress) or comma-separated ids; default: the 8 heaviest",
    )
    parser.add_argument("--out", type=Path, default=None)
    args = parser.parse_args()
    result = asyncio.run(run(args))
    out = args.out or OUT_DIR / f"analysis_compute_{args.profile}.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(result, indent=2) + "\n")
    print(json.dumps(result, indent=2))
    cold, warm, append = result["cold"], result["warm"], result["append"]
    print(
        f"\nHARDWARE.md line: {result['machine']}, macOS {result['macos']}, {result['profile']}, "
        f"commit {result['commit']}: {result['bars']:,} {result['timeframe']} bars, "
        f"{len(result['indicators'])} indicators ({result['outputs']} outputs): "
        f"cold {cold['seconds']} s, warm read {warm['plan_seconds'] + warm['read_seconds']:.2f} s, "
        f"+{result['bars_appended']} bars {append['seconds']} s; "
        f"peak footprint {result['peak_footprint_mb']} MB (budget {result['engine_budget_mb']}); "
        f"cache {result['cache_bytes'] / MB:.1f} MB (cap {result['cache_cap_mb']})."
    )
    if result["cache_thrash"] or not result["cache_within_cap"]:
        print(
            "NOTE: the cache could not hold every chunk (cap "
            f"{result['cache_cap_mb']} MiB): chunks were evicted and recomputed. Informational."
        )
    if not result["ok"]:
        print("FAIL: peak footprint over the engine budget.")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
