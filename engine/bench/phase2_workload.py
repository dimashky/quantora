"""Phase 2 workload benchmark: the research scanner next to the chart and stats workloads.

    cd engine && uv run python bench/phase2_workload.py --profile economy

Builds, in a temporary data folder (deleted afterwards), a synthetic library through the real
stores: by default 500 instruments with 5 years of 1D bars (about 30% crypto, the rest equity,
about one in ten with no volume, flagged `missing_volume`), the first 50 of them also with 2
years of 1h bars, and one crypto instrument with 5 years of 1m bars for the chart workload.
Bars are random walks from a fixed seed; the equity calendar is "weekdays only" and is not the
real exchange calendar. Then, in process through the real app (no network call, never your real
Quantora data), it measures on one profile:

  (a) a full-universe scan (all instruments, 1D, a benchmark, so the correlation features run),
      cold and again after one bar was appended to every instrument;
  (b) the chart workload: 8 indicators over the 5-year 1m series (the 2A bench's request),
      cold cache, as the app asks for it (`POST /analysis/series`, a task when it is large);
  (c) stats, levels, patterns, MTF and a 6-instrument correlation, as requests;
  (d) combined: the scan task running while (b) and (c) are requested.

`phys_footprint` of this process (never RSS) is sampled every 250 ms. Reported per scenario:
wall time, peak footprint, scan batch sizes (smallest and largest batch taken), memory-pressure
states seen, task notes about holds, the analysis cache against its cap, and each (c) request's
latency alone and while the scan and chart tasks ran (the starvation multiple). Exits non-zero
only when the peak footprint passes the profile's engine budget; slowdowns and cache findings
are informational numbers, not failures.
"""

import argparse
import json
import os
import platform
import statistics
import tempfile
import time
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import numpy as np
import pyarrow as pa
from analysis_compute import (
    DONE,
    HEAVIEST_8,
    MB,
    OUT_DIR,
    Sampler,
    _git,
    _synthesise,
)
from fastapi.testclient import TestClient

from quantora_engine.analysis import scan_task
from quantora_engine.analysis.service import MAX_WINDOW_BARS
from quantora_engine.api.app import create_app
from quantora_engine.context import EngineContext
from quantora_engine.core.paths import ENV_VAR, DataPaths
from quantora_engine.core.secrets import SecretStore
from quantora_engine.data.bars import merge_bars
from quantora_engine.data.providers.base import TF_MS
from quantora_engine.data.quality import Issue, record_issues
from quantora_engine.data.symbols import SymbolRef
from quantora_engine.hardware.footprint import phys_footprint
from quantora_engine.resources.profiles import PROFILES

END_MS = 1_735_689_600_000  # 2025-01-01 00:00 UTC (a Wednesday): runs are repeatable
TOKEN = "bench-token-0123456789abcdef0123456789abcdef"
PORT = 48125
DAY = TF_MS["1D"]
HOUR = TF_MS["1h"]
SCAN_SOURCE_EQUITY = "alpaca"
SCAN_SOURCE_CRYPTO = "binance"
ROUNDS_MIN = 2  # at least this many (c) rounds in a combined run, however short the tasks


def _timeline(tf: str, n: int, equity: bool) -> np.ndarray:
    """`n` bar open times ending before END_MS: every day (crypto) or weekdays (equity), and for
    1h the 24 hours (crypto) or 7 hours from 14:00 UTC (equity)."""
    out: list[np.ndarray] = []
    step = DAY if tf == "1D" else HOUR
    per_day = 1 if tf == "1D" else (7 if equity else 24)
    day = (END_MS // DAY) - 1
    have = 0
    while have < n:
        day_ms = day * DAY
        weekday = (day + 3) % 7  # 1970-01-01 was a Thursday; 0 = Monday
        if not (equity and weekday >= 5):
            if tf == "1D":
                out.append(np.array([day_ms], dtype=np.int64))
            else:
                hours = np.arange(per_day, dtype=np.int64) + (14 if equity else 0)
                out.append(day_ms + hours * step)
            have += per_day
        day -= 1
    return np.sort(np.concatenate(out))[-n:]


def _bars(ts: np.ndarray, seed: int, tf: str) -> pa.Table:
    rng = np.random.default_rng(seed)
    n = len(ts)
    vol = 0.02 if tf == "1D" else 0.006
    close = 100.0 * np.exp(np.cumsum(rng.normal(0.0, vol, n)))
    open_ = np.concatenate([[100.0], close[:-1]])
    wick = np.abs(rng.normal(0.0, vol / 2, (2, n)))
    return pa.table(
        {
            "ts": pa.array(ts, pa.int64()).cast(pa.timestamp("ms", tz="UTC")),
            "open": open_,
            "high": np.maximum(open_, close) * (1.0 + wick[0]),
            "low": np.minimum(open_, close) * (1.0 - wick[1]),
            "close": close,
            "volume": rng.lognormal(10.0, 0.8, n),
            "session": ["regular"] * n,
        }
    )


def _add(ctx: EngineContext, symbol: str, crypto: bool) -> int:
    ref = SymbolRef(
        provider="binance" if crypto else "alpaca",
        provider_symbol=symbol,
        symbol=symbol,
        asset_class="crypto" if crypto else "equity",
        tz="UTC" if crypto else "America/New_York",
    )
    return ctx.instruments.add(ref).id


def _put(ctx: EngineContext, iid: int, tf: str, source: str, page: pa.Table, scope: str) -> None:
    merge_bars(ctx.market_db, iid, tf, source, page)
    ctx.coverage.upsert_from_bars(iid, tf, source, volume_scope=scope, turnover_kind="none")


def build_library(
    ctx: EngineContext, n_inst: int, daily_years: int, hourly_n: int, hourly_years: int
) -> dict[str, Any]:
    """Seed the 1D (and some 1h) library; returns what was made."""
    ids: list[int] = []
    crypto_n = missing_n = 0
    rows = 0
    for k in range(n_inst):
        crypto = k % 10 in (0, 3, 6)  # 30%
        no_volume = k % 10 == 9  # 10%
        iid = _add(ctx, f"{'C' if crypto else 'E'}{k:04d}", crypto)
        ids.append(iid)
        crypto_n += int(crypto)
        missing_n += int(no_volume)
        source = SCAN_SOURCE_CRYPTO if crypto else SCAN_SOURCE_EQUITY
        scope = "single_venue" if crypto else "consolidated"
        plan = [("1D", _timeline("1D", daily_years * (365 if crypto else 252), not crypto))]
        if k < hourly_n:
            per_year = 365 * 24 if crypto else 252 * 7
            plan.append(("1h", _timeline("1h", hourly_years * per_year, not crypto)))
        for j, (tf, ts) in enumerate(plan):
            page = _bars(ts, 1000 + 7 * k + j, tf)
            if no_volume:
                page = page.set_column(5, "volume", pa.array(np.zeros(len(ts))))
            _put(ctx, iid, tf, source, page, scope)
            rows += len(ts)
            if no_volume:
                record_issues(
                    ctx.market_db, iid, tf, source,
                    [Issue("missing_volume", int(ts[0]), int(ts[-1]), "No volume reported.")],
                )  # fmt: skip
    return {
        "instruments": n_inst,
        "crypto": crypto_n,
        "equity": n_inst - crypto_n,
        "without_volume": missing_n,
        "with_1h": min(hourly_n, n_inst),
        "rows": rows,
        "ids": ids,
    }


def append_bar(ctx: EngineContext, ids: list[int]) -> None:
    """One more 1D bar (the day after each instrument's last) for every instrument."""
    for k, iid in enumerate(ids):
        crypto = k % 10 in (0, 3, 6)
        source = SCAN_SOURCE_CRYPTO if crypto else SCAN_SOURCE_EQUITY
        with ctx.market_db.cursor() as cur:
            last = cur.execute(
                "SELECT epoch_ms(max(ts)), arg_max(close, ts) FROM bars "
                "WHERE instrument_id = ? AND timeframe = '1D' AND source = ?",
                [iid, source],
            ).fetchall()[0]
        ts = int(last[0]) + DAY
        page = _bars(np.array([ts], dtype=np.int64), 5000 + k, "1D")
        page = page.set_column(1, "open", pa.array([float(last[1])]))
        merge_bars(ctx.market_db, iid, "1D", source, page)
        ctx.coverage.upsert_from_bars(
            iid, "1D", source,
            volume_scope="single_venue" if crypto else "consolidated", turnover_kind="none",
        )  # fmt: skip


class Probe(Sampler):
    """The footprint sampler, which also notes every memory-pressure state it sees."""

    def __init__(self, ctx: EngineContext) -> None:
        super().__init__()
        self._ctx = ctx
        self.states: Counter[str] = Counter()

    def sample(self) -> None:
        super().sample()
        self.states[str(self._ctx.rm.state.value)] += 1


def _stats(secs: list[float]) -> dict[str, Any]:
    if not secs:
        return {"n": 0}
    return {
        "n": len(secs),
        "min_s": round(min(secs), 3),
        "median_s": round(statistics.median(secs), 3),
        "max_s": round(max(secs), 3),
    }


class Driver:
    """Synchronous API calls plus polling, run from the main thread against the TestClient."""

    def __init__(self, ctx: EngineContext, client: TestClient, ids: list[int], chart_id: int):
        self.ctx = ctx
        self.client = client
        self.auth = {"Authorization": f"Bearer {TOKEN}"}
        self.ids = ids
        self.chart_id = chart_id
        self.day_window = {"start": END_MS - 1400 * DAY, "end": END_MS + 2 * DAY}
        self.batches: list[int] = []

    def post(self, path: str, body: dict[str, Any], ok: tuple[int, ...] = (200,)) -> Any:
        r = self.client.post(path, json=body, headers=self.auth)
        assert r.status_code in ok, f"{path}: {r.status_code} {r.text[:300]}"
        return r

    def task(self, task_id: str) -> dict[str, Any]:
        r = self.client.get(f"/tasks/{task_id}", headers=self.auth)
        assert r.status_code == 200, r.text
        return r.json()  # type: ignore[no-any-return]

    def wait(self, task_id: str, poll_s: float = 0.1) -> dict[str, Any]:
        while (t := self.task(task_id))["state"] not in DONE:
            time.sleep(poll_s)
        return t

    # -- (a) -----------------------------------------------------------------------------
    def scan_body(self) -> dict[str, Any]:
        return {
            "universe": {"kind": "all"},
            "tf": "1D",
            "adjust": "split",
            "sessions": "all",
            "conditions": [
                {"feature": "ret_20", "op": ">", "value": -1000},
                {"feature": "atr_pct", "op": ">", "value": 0},
            ],
            "sort": "abs_corr_change",
            "benchmark_id": self.ids[0],
        }

    def start_scan(self) -> str:
        return str(self.post("/analysis/scan", self.scan_body(), (202,)).json()["task_id"])

    def scan_result(self, task: dict[str, Any]) -> dict[str, Any]:
        assert task["state"] == "completed", task
        run_id = task["result"]["run_id"]
        detail = self.client.get(f"/analysis/scan/runs/{run_id}", headers=self.auth).json()
        started, finished = task["started_at"], task["finished_at"]
        return {
            "seconds": round((finished - started) / 1000, 2),
            "scanned": task["result"]["scanned"],
            "matched": task["result"]["matched"],
            "skipped": task["result"]["skipped"],
            "hits_kept": len(detail["hits"]),
            "notes": task["notes"],
        }

    # -- (b) -----------------------------------------------------------------------------
    def chart_body(self) -> dict[str, Any]:
        step = TF_MS["1m"]
        end = END_MS - step
        return {
            "instrument_id": self.chart_id,
            "tf": "1m",
            "adjust": "split",
            "sessions": "all",
            "start": end - step * (MAX_WINDOW_BARS - 1),
            "end": end,
            "specs": [{"id": i} for i in HEAVIEST_8],
        }

    def clear_cache(self) -> None:
        r = self.client.post("/analysis/cache/clear", headers=self.auth)
        assert r.status_code == 200, r.text

    def start_chart(self) -> tuple[float, str | None]:
        """POST the chart request; (start time, task id or None when it answered inline)."""
        t0 = time.monotonic()
        r = self.post("/analysis/series", self.chart_body(), (200, 202))
        return t0, (r.json()["task_id"] if r.status_code == 202 else None)

    def finish_chart(self, t0: float, task_id: str | None) -> dict[str, Any]:
        state = "inline"
        if task_id is not None:
            task = self.wait(task_id)
            state = task["state"]
            assert state == "completed", task
            r = self.post("/analysis/series", self.chart_body(), (200, 202))
            assert r.status_code == 200, "the chart request still needed a task after its task"
        return {"seconds": round(time.monotonic() - t0, 2), "via": state}

    # -- (c) -----------------------------------------------------------------------------
    def requests(self) -> dict[str, Any]:
        base = self.ids[0]
        mtf_id = self.ids[1]  # an equity with 1h and 1D
        w = self.day_window
        return {
            "stats": ("/analysis/stats", {"instrument_id": base, "tf": "1D", **w}),
            "levels": ("/analysis/levels", {"instrument_id": base, "tf": "1D", **w}),
            "patterns": ("/analysis/patterns", {"instrument_id": base, "tf": "1D", **w}),
            "mtf": ("/analysis/mtf", {"instrument_id": mtf_id}),
            "correlation": (
                "/analysis/correlation",
                {"instrument_ids": self.ids[:6], "tf": "1D", **w},
            ),
        }

    def one_round(self) -> dict[str, float]:
        out: dict[str, float] = {}
        for name, (path, body) in self.requests().items():
            t = time.perf_counter()
            self.post(path, body)
            out[name] = time.perf_counter() - t
        return out

    # -- scan instrumentation ----------------------------------------------------------
    def instrument_batches(self) -> Any:
        original = scan_task._scan_batch
        sizes = self.batches

        def counted(ectx: Any, cfg: Any, chunk: list[int], *a: Any, **kw: Any) -> Any:
            sizes.append(len(chunk))
            return original(ectx, cfg, chunk, *a, **kw)

        scan_task._scan_batch = counted
        return original


def _batch_stats(sizes: list[int]) -> dict[str, Any]:
    if not sizes:
        return {"batches": 0}
    return {"batches": len(sizes), "min": min(sizes), "max": max(sizes)}


def _cache_state(ctx: EngineContext, profile_cap_mb: int) -> dict[str, Any]:
    size = ctx.analysis_cache.size_bytes()
    return {
        "bytes": size,
        "mb": round(size / MB, 1),
        "cap_mb": profile_cap_mb,
        "within_cap": size <= profile_cap_mb * MB,
    }


def run(args: argparse.Namespace) -> dict[str, Any]:
    with tempfile.TemporaryDirectory(prefix="quantora-bench-") as tmp:
        os.environ[ENV_VAR] = tmp  # a temporary folder, never the real data
        ctx = EngineContext.create(DataPaths.from_env(), SecretStore())
        sampler = Probe(ctx)
        app = create_app(ctx, TOKEN, lambda: PORT)
        result: dict[str, Any] = {}
        try:
            with TestClient(app, base_url=f"http://127.0.0.1:{PORT}") as client:
                profile = client.portal.call(ctx.apply_profile, args.profile)  # type: ignore[union-attr]
                baseline = phys_footprint(os.getpid()) or 0
                sampler.start()

                t = time.monotonic()
                lib = build_library(
                    ctx, args.instruments, args.daily_years, args.hourly_instruments,
                    args.hourly_years,
                )  # fmt: skip
                ids: list[int] = lib.pop("ids")
                chart_id = _add(ctx, "BENCHCHART", True)
                step = TF_MS["1m"]
                _synthesise(
                    ctx, chart_id, "1m", END_MS - step * args.chart_bars, args.chart_bars, 7, 100.0
                )
                synth = {
                    "seconds": round(time.monotonic() - t, 1),
                    "peak_footprint_mb": round(sampler.phase_peak() / MB, 1),
                    "chart_bars": args.chart_bars,
                    **lib,
                }

                d = Driver(ctx, client, ids, chart_id)
                d.instrument_batches()
                scenarios: dict[str, Any] = {}

                # (a) scan, cold, then after one appended bar
                d.batches.clear()
                task = d.wait(d.start_scan())
                a_cold = d.scan_result(task)
                a_cold.update(batch_sizes=_batch_stats(d.batches))
                a_cold["peak_footprint_mb"] = round(sampler.phase_peak() / MB, 1)
                t = time.monotonic()
                append_bar(ctx, ids)
                append_s = round(time.monotonic() - t, 1)
                sampler.phase_peak()
                d.batches.clear()
                task = d.wait(d.start_scan())
                a_app = d.scan_result(task)
                a_app.update(batch_sizes=_batch_stats(d.batches), append_bar_seconds=append_s)
                a_app["peak_footprint_mb"] = round(sampler.phase_peak() / MB, 1)
                scenarios["a_scan_cold"] = a_cold
                scenarios["a_scan_after_appended_bar"] = a_app

                # (b) chart workload alone, cold cache
                d.clear_cache()
                b_runs = []
                for _ in range(args.chart_runs):
                    d.clear_cache()
                    t0, tid = d.start_chart()
                    b_runs.append(d.finish_chart(t0, tid))
                b_peak = round(sampler.phase_peak() / MB, 1)
                scenarios["b_chart_solo"] = {
                    "runs": b_runs,
                    "median_seconds": round(statistics.median(r["seconds"] for r in b_runs), 2),
                    "cache": _cache_state(ctx, profile.analysis_cache_mb),
                    "peak_footprint_mb": b_peak,
                }

                # (c) requests alone
                solo: dict[str, list[float]] = {}
                d.one_round()  # warm-up: the first call builds the calendar and imports
                sampler.phase_peak()
                for _ in range(args.request_runs):
                    for k, v in d.one_round().items():
                        solo.setdefault(k, []).append(v)
                scenarios["c_requests_solo"] = {
                    **{k: _stats(v) for k, v in solo.items()},
                    "peak_footprint_mb": round(sampler.phase_peak() / MB, 1),
                }

                # (d) scan task + chart workload + requests, together
                d.clear_cache()
                d.batches.clear()
                t_start = time.monotonic()
                scan_id = d.start_scan()
                t_chart, chart_tid = d.start_chart()
                both: dict[str, list[float]] = {}
                during_scan: dict[str, list[float]] = {}
                rounds = 0
                scan_done = chart_done = False
                scan_secs = chart_secs = None
                scan_task_rec: dict[str, Any] = {}
                while not (scan_done and chart_done) or rounds < ROUNDS_MIN:
                    states = {
                        "scan": d.task(scan_id)["state"] not in DONE,
                        "chart": chart_tid is not None and d.task(chart_tid)["state"] not in DONE,
                    }
                    sample = d.one_round()
                    rounds += 1
                    if states["scan"] and states["chart"]:
                        for k, v in sample.items():
                            both.setdefault(k, []).append(v)
                    elif states["scan"]:
                        for k, v in sample.items():
                            during_scan.setdefault(k, []).append(v)
                    if not scan_done and d.task(scan_id)["state"] in DONE:
                        scan_done = True
                        scan_task_rec = d.task(scan_id)
                        scan_secs = round(time.monotonic() - t_start, 2)
                    if not chart_done and (chart_tid is None or d.task(chart_tid)["state"] in DONE):
                        chart_done = True
                        chart_secs = round(time.monotonic() - t_chart, 2)
                    if rounds > 10_000:
                        raise RuntimeError("the combined run did not finish")
                chart = d.finish_chart(t_chart, chart_tid)
                scan_summary = d.scan_result(scan_task_rec)
                combined_peak = round(sampler.phase_peak() / MB, 1)
                chart_rec = d.task(chart_tid) if chart_tid else {"notes": []}
                multiples = {
                    k: round(statistics.median(v) / solo_med, 2)
                    for k, v in both.items()
                    if (solo_med := statistics.median(solo[k])) > 0
                }
                scenarios["d_combined"] = {
                    "scan_seconds_wall": scan_secs,
                    "chart_task_seconds_wall": chart_secs,
                    "chart_total_seconds": chart["seconds"],
                    "rounds": rounds,
                    "requests_while_scan_and_chart_ran": {k: _stats(v) for k, v in both.items()},
                    "requests_while_only_scan_ran": {k: _stats(v) for k, v in during_scan.items()},
                    "starvation_multiple_median_vs_solo": multiples,
                    "worst_multiple_max_vs_solo_median": {
                        k: round(max(v) / statistics.median(solo[k]), 2)
                        for k, v in both.items()
                        if statistics.median(solo[k]) > 0
                    },
                    "scan": scan_summary,
                    "scan_batch_sizes": _batch_stats(d.batches),
                    "chart_task_notes": chart_rec["notes"],
                    "cache": _cache_state(ctx, profile.analysis_cache_mb),
                    "peak_footprint_mb": combined_peak,
                }
                sampler.finish()
                scan_full = scenarios["a_scan_cold"]
                result = {
                    "machine": f"{ctx.hardware.chip}, {ctx.hardware.memsize_bytes // 2**30} GB",
                    "macos": platform.mac_ver()[0],
                    "profile": profile.name,
                    "engine_budget_mb": profile.engine_budget_mb,
                    "cache_cap_mb": profile.analysis_cache_mb,
                    "bg_concurrency": profile.bg_concurrency,
                    "commit": _git("rev-parse", "--short", "HEAD"),
                    "dirty": bool(_git("status", "--porcelain", "--", "..")),
                    "library": synth,
                    "baseline_footprint_mb": round(baseline / MB, 1),
                    "scenarios": scenarios,
                    "pressure_states_seen": dict(sampler.states),
                    "scan_hits_cap_reached": scan_full["hits_kept"] < scan_full["matched"],
                    "samples": sampler.samples,
                    "sample_interval_ms": int(0.25 * 1000),
                }
                peak = sampler.peak
                result["peak_footprint_mb"] = round(peak / MB, 1)
                result["within_budget"] = peak / MB <= profile.engine_budget_mb
                result["ok"] = result["within_budget"]
                result["finished_at"] = datetime.now(UTC).isoformat(timespec="seconds")
        finally:
            ctx.close()
    return result


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0] if __doc__ else None)
    parser.add_argument("--profile", choices=sorted(PROFILES), default="economy")
    parser.add_argument("--instruments", type=int, default=500)
    parser.add_argument("--daily-years", type=int, default=5)
    parser.add_argument("--hourly-instruments", type=int, default=50)
    parser.add_argument("--hourly-years", type=int, default=2)
    parser.add_argument("--chart-bars", type=int, default=2_600_000)
    parser.add_argument("--chart-runs", type=int, default=2, help="cold chart runs alone")
    parser.add_argument("--request-runs", type=int, default=5, help="rounds of (c) alone")
    parser.add_argument("--out", type=Path, default=None)
    args = parser.parse_args()
    result = run(args)
    out = args.out or OUT_DIR / f"phase2_workload_{args.profile}.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(result, indent=2) + "\n")
    print(json.dumps(result, indent=2))
    sc = result["scenarios"]
    print(
        f"\nHARDWARE.md line: {result['machine']}, macOS {result['macos']}, {result['profile']}, "
        f"commit {result['commit']}: {result['library']['instruments']} instruments; scan cold "
        f"{sc['a_scan_cold']['seconds']} s, after an appended bar "
        f"{sc['a_scan_after_appended_bar']['seconds']} s; chart alone "
        f"{sc['b_chart_solo']['median_seconds']} s; combined: scan "
        f"{sc['d_combined']['scan_seconds_wall']} s, chart "
        f"{sc['d_combined']['chart_total_seconds']}"
        f" s; peak footprint {result['peak_footprint_mb']} MB (budget "
        f"{result['engine_budget_mb']})."
    )
    if not result["ok"]:
        print("FAIL: peak footprint over the engine budget.")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
