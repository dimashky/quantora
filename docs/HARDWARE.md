# Hardware

Results from `engine/bench/` are recorded here with machine, macOS version, profile and commit.

## Measurements
- Economy profile, 5 years of BTCUSDT 1m (`engine/bench/memory_sync.py`, result in `engine/bench/results/memory_sync_economy.json`): measured on this Mac (Apple M3 Pro, 18 GB, macOS 27.2.1, commit f5e0418, **not** a 16 GB machine; 16 GB still pending). 2,629,719 rows in 673.8 s. Peak `phys_footprint` 264.0 MB (budget 2,560 MB), DuckDB peak 91.2 MB (limit 1,024 MB). Sampled every 250 ms.
- **Approximated 16 GB** (M7 checks 4 and 6, result in `engine/bench/results/memory_sync_economy_ballast2.json`): the same sync on Economy while `engine/bench/ballast.py --gb 2` held 2 GB of re-touched random bytes, so the 18 GB Mac had about 16 GB left. Commit 62b93da (newest-first sync), 2026-12-05. 2,629,719 rows in 729.7 s. Peak `phys_footprint` 302.0 MB (budget 2,560 MB), DuckDB peak 97.2 MB (limit 1,024 MB), baseline 72.4 MB. Within budget. This is an approximation, not a run on a 16 GB machine.
- **Analysis engine** (`engine/bench/analysis_compute.py`, result at that commit in `engine/bench/results/analysis_compute_economy.json`, since replaced by the 22-indicator run below; see git history): Economy profile on this Mac (Apple M3 Pro, 18 GB, macOS 27.2.1, commit 51bbae2, **not** a 16 GB machine), offline, in a tmp data folder. 2,600,000 synthetic BTC-like 1m bars (636 chunks of 4,096), all nine indicators (14 output columns) in two requests (the first eight, then relvol), run as `compute_analysis` tasks. Sampled every 250 ms.

| Step | Time | Peak `phys_footprint` |
|---|---|---|
| Synthesise and store the bars | 2.9 s | 137.9 MB (baseline 73.6 MB) |
| Cold: compute every chunk | 31.44 s (1,272 chunks: 636 per request) | 329.8 MB |
| Cold: read the last 20,000 bars | 0.50 s | |
| Warm: plan (0 stale) / task finds nothing to do / read the window | 0.13 s / 0.20 s / 0.44 s | 330.0 MB |
| After 100 appended bars: task (1 chunk per request) / read the window | 0.51 s (2 chunks: 1 per request) / 0.43 s | 412.4 MB |

  Peak over the whole run 412.4 MB (Economy budget 2,560 MB). Cache after the cold run: 294.9 MB stored (281.3 MiB; cap 512 MiB), 428 MB on disk (408 MiB, 45% above the cap's count because `payload` is stored uncompressed; at the 512 MiB cap the file would be about 742 MiB); the cache file grew by 0.3 MB after the append. Interactive ceiling kept at 50,000 rows (ruling R4).
- **Cached reads** (same run): reading a 20,000-bar window of cached values (two requests, 14 outputs) takes 0.44 s warm and 0.43 s after the append (the table above). The scan `read` does for an output that never becomes valid (it loads every earlier chunk) takes 3.53 s for one such output over 636 chunks (about 5.5 ms a chunk). Cause of the slowness, found by profiling: fetching a chunk from the ZSTD-compressed `payload` column cost about 46 ms on this cache; the column is now stored uncompressed (the per-chunk scan cost fell from about 71 ms to about 5.5 ms, about 13 times; on a synthetic table the fetch alone went from 4.8 ms to 0.19 ms, about 25 times). The numbers from before the fix are kept in ruling R4 only. Ordinary outputs find their first value in chunk 0, so the scan only matters for an output that is never valid.
- **Analysis engine, all 22 indicators (Phase 2B.1)** (`engine/bench/analysis_compute.py`, results in `engine/bench/results/analysis_compute_economy.json` and `analysis_compute_economy_8.json`): the same machine and setup as above (Economy, Apple M3 Pro, 18 GB, macOS 27.2.1, commit bc41cf1 plus the uncommitted bench change, so the files say `dirty`, **not** a 16 GB machine), 2,600,000 synthetic 1m bars (636 chunks of 4,096), run as `compute_analysis` tasks. Memory and speed are fine; the cache is not big enough for every indicator at once (ruling B7 in `docs/superpowers/rulings/2026-12-06-phase2b-engine-rulings.md`).

| Run | All 22 (39 outputs, three requests) | The 8 heaviest by output count (23 outputs, one request) |
|---|---|---|
| Peak `phys_footprint`, whole run (Economy budget 2,560 MB) | 1,173.9 MB (baseline 74.4 MB) | 898.3 MB |
| Cold: compute every chunk | 90.13 s (1,908 chunks) | 42.63 s (636 chunks) |
| Stale chunks after the cold run | **1,272 of 1,908** (evicted by the cache cap) | 0 |
| Cache after cold, counted / on disk (cap 512 MiB) | 477.9 MiB / 1,144.6 MiB | 461.5 MiB / 714.9 MiB |
| Warm: plan / task / read the last 20,000 bars | 0.23 s / **79.58 s (1,876 chunks recomputed)** / 0.21 s | 0.11 s / 0.15 s (nothing to do) / 0.50 s |
| After 100 appended bars: task | 97.53 s (the evicted chunks were recomputed) | 0.36 s (1 chunk) |
| Scan for an output that never becomes valid | not measurable (chunks evicted) | 10.18 s for `ichimoku` over 636 chunks (16 ms per chunk, five outputs) |

The eight are `ichimoku, adx, keltner, bbands, macd, supertrend, stoch, ad`. That is the largest working set the app can ask for at once (a request and the chart hold at most 8 instances, and a request's cache cost grows with its output columns). Reading: **every indicator over a 5-year 1m series needs about 780 MiB of cache** (39 outputs at 20.8 MB per output column), more than the Economy cap of 512 MiB, so the 22-indicator benchmark thrashes: the least recently used chunks are evicted as the last request is stored, and everything evicted is recomputed on the next view. The 22-indicator run therefore exits non-zero (`FAIL: chunks left stale`) by design of the criteria, which are unchanged. Eight instances fit (461.5 of 512 MiB counted). Memory is not the limit: 1.17 GB at the very worst, 46% of the budget.

## Memory pressure (M7 check 5)
On the reference machine (2026-12-05, commit 62b93da), Economy with a background 1m sync and re-touched ballast added in steps: **elevated** at 7 GB of ballast (level 2, compressed Δ 3.8 GB/60 s), **critical** at 8 GB (swap Δ 1.26 GB/60 s). 6 GB added at once went straight to critical (swap Δ 3.8 GB). Pageouts stayed at 0/s. Critical cleared about a minute later even with the ballast still held, once macOS had finished swapping. No threshold changed. Details in `docs/VERIFICATION.md`, check 5.

## App shell (debug build)
Measured on the reference machine (Apple M3 Pro, 18 GB, macOS 27.2.1) on 2026-12-04, commit 2e58767, with `pnpm -C app tauri build --debug` (about 20 s after the frontend build; the bundle is 36 MB). Each run started the binary inside `Quantora.app` directly with `QUANTORA_DATA_DIR` set to a dev folder (`.dev-data-tauri`, or a scratch copy of `.dev-data` for the chart runs), offline. The engine's log in that folder confirmed it was used.

**How it is measured.** The UI marks four milestones once per launch (`app/src/shell/launchTiming.ts`): `shell-visible` (the first frame with the shell painted), `engine-ready`, `asset-open` and `chart-ready` (the price chart has painted its bars and takes the pointer). Each is a performance measure from page start, and the shell prints it to stderr together with the time since the shell process started. The times below are the stderr "after app start" figures, so they include starting the webview.

The app opens on the Dashboard. To time launch-to-chart without someone clicking, a throwaway build that opens on the Asset screen was used (one line changed and reverted, not committed), against a copy of the seeded `.dev-data` (BTCUSDT 1D bars). That run is also the check that the bar decoder worker loads under the real CSP: it has no main-thread fallback, so a chart with bars means the worker ran.

| Milestone (after app start) | Budget | First launch after the build | Later launches |
|---|---|---|---|
| Shell visible | 1 s | 1.21 s | 0.48 s, 0.49 s, 0.51 s, 0.53 s, 0.56 s |
| Engine ready | | 1.97 s | 1.14 s to 1.54 s |
| Chart interactive (Asset screen at start) | 3 s | | 1.88 s, 1.61 s, 1.69 s |

The first launch right after a build ran past the 1 s shell budget (1.21 s), most likely because macOS checks a freshly built binary on its first run. Every later launch met both budgets.

In the dev-web harness (Chromium, Vite dev server, engine already running), a reload with the Asset screen opened at once gave shell visible at 62 ms and chart ready at 548 ms from page start (`make e2e`, "launch timing marks are recorded and readable").

**Memory at idle** (`footprint`, about 8 to 10 s after launch): engine 103 to 108 MB with no data, 111 MB with a chart of daily bars open, shell process 28 to 29 MB. The webview runs in separate WebKit processes: content 77 to 106 MB, GPU 17 to 118 MB, networking about 7 MB.

**Offline network check.** With network mode offline, `lsof -i -P -n -a -p <app>,<engine>` showed only loopback. The shell process itself has no sockets; the webview's traffic goes through a `com.apple.WebKit.Networking` process (parent launchd, identified as the one started with the app), which held only loopback connections to the engine. From the Asset-first run:

```
COMMAND   PID   NAME
Python  18818   TCP 127.0.0.1:50622 (LISTEN)
Python  18818   TCP 127.0.0.1:50622->127.0.0.1:50623 (ESTABLISHED)
com.apple 18817 TCP 127.0.0.1:50623->127.0.0.1:50622 (ESTABLISHED)   [WebKit.Networking]
```

The first run (where the Asset screen was opened by hand) had the same picture with four engine connections, all `127.0.0.1:50500<->127.0.0.1:5050x`. No non-loopback socket appeared in any run.

## Reference machine
| Fact | Value |
|---|---|
| Chip / memory | Apple M3 Pro, 18 GB (the spec's "Balanced" tier) |
| Memory pressure in everyday use | Level 2 (warn), about 0.8 GB swap |

## Tier status
| Tier | Status |
|---|---|
| Economy (16 GB) | Approximated on the 18 GB Mac by holding 2 GB of re-touched ballast (within budget); a real 16 GB machine is still pending |
| Balanced (< 24 GB) | Measured on the reference machine (M7) |
| Performance (>= 24 GB) | Unverified. Not tested on real hardware |

The measurement: sync about 5 years of BTCUSDT 1m bars (about 2.6M rows) on Economy, with peak engine `phys_footprint` at or below 2.5 GB and DuckDB at or below 1 GB. Results are labelled "approximated" until run on a real 16 GB machine.
