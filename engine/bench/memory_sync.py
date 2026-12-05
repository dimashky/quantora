"""Memory benchmark: a real multi-year sync through the engine, in sync network mode.

    cd engine && uv run python bench/memory_sync.py --profile economy --symbol BTCUSDT \
        --tf 1m --years 5

Uses a temporary data folder (deleted afterwards), never your real Quantora data. Public
Binance endpoints only, no key. Samples the engine's `phys_footprint` every 250 ms and
DuckDB's own memory use (`duckdb_memory()`), then writes a JSON result and prints a line for
docs/HARDWARE.md. The expected peak footprint is at most the profile's engine budget.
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

from quantora_engine.context import EngineContext
from quantora_engine.core.paths import ENV_VAR, DataPaths
from quantora_engine.core.secrets import SecretStore
from quantora_engine.data import sync
from quantora_engine.data.symbols import SymbolRef
from quantora_engine.hardware.footprint import phys_footprint
from quantora_engine.resources.profiles import PROFILES

MB = 2**20
SAMPLE_S = 0.25
DAY_MS = 86_400_000
DONE = ("completed", "failed", "cancelled", "interrupted")
OUT_DIR = Path(__file__).parent / "results"


class Sampler(threading.Thread):
    """Tracks the peak footprint of this process and DuckDB's peak memory."""

    def __init__(self, ctx: EngineContext) -> None:
        super().__init__(daemon=True)
        self._ctx = ctx
        self._stop_event = threading.Event()
        self.peak_footprint = 0
        self.peak_duckdb = 0
        self.samples = 0

    def run(self) -> None:
        while not self._stop_event.wait(SAMPLE_S):
            self.sample()

    def sample(self) -> None:
        footprint = phys_footprint(os.getpid()) or 0
        with self._ctx.market_db.cursor() as cur:
            row = cur.execute("SELECT COALESCE(SUM(memory_usage_bytes), 0) FROM duckdb_memory()")
            duck = int(row.fetchone()[0])  # type: ignore[index]
        self.peak_footprint = max(self.peak_footprint, footprint)
        self.peak_duckdb = max(self.peak_duckdb, duck)
        self.samples += 1

    def finish(self) -> None:
        self._stop_event.set()
        self.join()
        self.sample()


def _git(*args: str) -> str:
    out = subprocess.run(
        ["git", *args], capture_output=True, text=True, cwd=Path(__file__).parent, check=False
    )
    return out.stdout.strip()


async def run(args: argparse.Namespace) -> dict[str, Any]:
    with tempfile.TemporaryDirectory(prefix="quantora-bench-") as tmp:
        os.environ[ENV_VAR] = tmp
        ctx = EngineContext.create(DataPaths.from_env(), SecretStore())
        try:
            ctx.set_network_mode("sync")
            profile = await ctx.apply_profile(args.profile)
            ref = SymbolRef(
                provider="binance",
                provider_symbol=args.symbol,
                symbol=args.symbol,
                asset_class="crypto",
                tz="UTC",
            )
            iid = ctx.instruments.add(ref).id
            start_ms = int(time.time() * 1000) - int(args.years * 365.25 * DAY_MS)
            sampler = Sampler(ctx)
            baseline = phys_footprint(os.getpid()) or 0
            sampler.start()
            began = time.monotonic()
            (task_id,) = sync.submit_syncs(ctx, [(iid, args.tf)], start_ms=start_ms)
            deadline = began + args.timeout_min * 60
            while (rec := ctx.queue.get(task_id)).state not in DONE:
                if time.monotonic() > deadline:
                    ctx.queue.cancel(task_id)
                    break
                await asyncio.sleep(0.5)
            while ctx.queue.get(task_id).state not in DONE:
                await asyncio.sleep(0.2)
            duration = time.monotonic() - began
            sampler.finish()
            rec = ctx.queue.get(task_id)
            with ctx.market_db.cursor() as cur:
                row = cur.execute(
                    "SELECT COUNT(*) FROM bars WHERE instrument_id = ? AND timeframe = ?",
                    [iid, args.tf],
                ).fetchone()
            rows = int(row[0]) if row else 0
            result = {
                "machine": f"{ctx.hardware.chip}, {ctx.hardware.memsize_bytes // 2**30} GB",
                "macos": platform.mac_ver()[0],
                "profile": profile.name,
                "engine_budget_mb": profile.engine_budget_mb,
                "commit": _git("rev-parse", "--short", "HEAD"),
                "dirty": bool(_git("status", "--porcelain", "--", "..")),
                "symbol": args.symbol,
                "timeframe": args.tf,
                "years": args.years,
                "task_state": rec.state,
                "task_error": rec.error.message if rec.error else None,
                "rows": rows,
                "duration_s": round(duration, 1),
                "baseline_footprint_mb": round(baseline / MB, 1),
                "peak_footprint_mb": round(sampler.peak_footprint / MB, 1),
                "peak_duckdb_mb": round(sampler.peak_duckdb / MB, 1),
                "samples": sampler.samples,
                "sample_interval_ms": int(SAMPLE_S * 1000),
                "within_budget": sampler.peak_footprint / MB <= profile.engine_budget_mb,
                "finished_at": datetime.now(UTC).isoformat(timespec="seconds"),
            }
        finally:
            await ctx.queue.shutdown(timeout_s=1)
            await ctx.gateway.aclose()
            ctx.bus.close()
            ctx.close()
    return result


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0] if __doc__ else None)
    parser.add_argument("--profile", choices=sorted(PROFILES), default="economy")
    parser.add_argument("--symbol", default="BTCUSDT")
    parser.add_argument("--tf", default="1m")
    parser.add_argument("--years", type=float, default=5)
    parser.add_argument("--timeout-min", type=float, default=30)
    parser.add_argument("--out", type=Path, default=None)
    args = parser.parse_args()
    result = asyncio.run(run(args))
    out = args.out or OUT_DIR / f"memory_sync_{args.profile}.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(result, indent=2) + "\n")
    print(json.dumps(result, indent=2))
    print(
        f"\nHARDWARE.md line: {result['machine']}, macOS {result['macos']}, {result['profile']}, "
        f"commit {result['commit']}: {result['rows']:,} rows in {result['duration_s']} s, "
        f"peak footprint {result['peak_footprint_mb']} MB (budget {result['engine_budget_mb']}), "
        f"DuckDB peak {result['peak_duckdb_mb']} MB."
    )


if __name__ == "__main__":
    main()
