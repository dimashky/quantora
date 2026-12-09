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
- **Analysis engine, Phase 2B.1** (`engine/bench/analysis_compute.py`; results in `engine/bench/results/analysis_compute_economy.json` (default; the file as of commit c97f1aa, since overwritten by the 2C rerun) and `analysis_compute_economy_all22.json` (stress)): Economy on this Mac (Apple M3 Pro, 18 GB, macOS 27.2.1, **not** a 16 GB machine), offline, tmp data folder, 2,600,000 synthetic 1m bars (636 chunks of 4,096), run as `compute_analysis` tasks. The default run was made at commit c97f1aa with the engine tree clean (the JSON's `dirty` flag is clear); the stress file says `dirty` because the default result file was already modified when it ran. The 2A.1 nine-indicator numbers above are in the result file of commit 51bbae2.

| Run | Default: the 8 heaviest distinct indicators (23 output columns, one request) | `--indicators all`: stress, all 22 (39 columns, three requests) |
|---|---|---|
| Peak `phys_footprint`, whole run (Economy budget 2,560 MB) | 440.2 MB (baseline 74.7 MB) | 768.1 MB (a first run, with a different code state, peaked at 1,173.9 MB) |
| Cold: compute every chunk | 35.69 s (636 chunks) | 74.88 s (1,908 chunks) |
| Stale chunks after the cold run | 0 | **1,272 of 1,908** (evicted by the cap) |
| Cache after cold, counted / on disk (cap 512 MiB) | 461.5 MiB / 714.9 MiB | 477.9 MiB / 1,144.6 MiB |
| Warm: plan / task / read the last 20,000 bars | 0.08 s / 0.10 s (nothing to do) / 0.31 s | 0.22 s / **81.34 s (1,876 chunks recomputed)** / 0.17 s |
| After 100 appended bars: task | 0.36 s (1 chunk) | 77.68 s (the evicted chunks were recomputed) |
| Scan for an output that never becomes valid | 6.23 s for `ichimoku` over 636 chunks (10 ms per chunk, five outputs) | not measurable (chunks evicted) |

The eight are `ichimoku, adx, keltner, bbands, macd, supertrend, stoch, ad`. Reading: the cache cap counts about 21 MB per output column of a 5-year 1m series, so **the Economy cache (512 MiB) holds about 25 output columns of such a series**; more than that evicts. The UI cap is 8 *instances*, not 8 distinct indicators, so 8 instances of multi-output indicators with different parameters can exceed it (8 Ichimoku is 40 columns, about 840 MB; this was computed from the column size, not run) and so can all 22 at once (about 780 MiB). Correctness is unaffected: every chunk is checked against its chain key, and chunks evicted from a window are recomputed. Only time is lost: each request over the interactive ceiling becomes a task of about 80 s. The 1 GiB and 2 GiB profiles hold more. The informational criteria of the benchmark: only a peak footprint over the budget fails it (ruling B9). Memory is not the limit.

- **Analysis engine, Phase 2C** (`engine/bench/analysis_compute.py`; results in `analysis_compute_economy.json` (default, rerun), `analysis_compute_economy_relvol_tod.json`, `analysis_compute_economy_phase2c.json` (the three new ids) and `analysis_compute_economy_all25.json` (stress)): same machine, profile and data as 2B.1 (2,600,000 synthetic 1m bars, 636 chunks), offline, tmp data folder. The `relvol_tod`, `phase2c` and `all25` runs were made before the engine refused `relvol_tod` on crypto 1m (ruling C10), so they include it; the default was rerun after. The JSONs say `dirty` for all but the default because the default result file was already modified.

| Run | Outputs | Cold | Warm read (20k bars) | +100 bars | Peak `phys_footprint` (budget 2,560 MiB) | Cache counted (cap 512 MiB) |
|---|---|---|---|---|---|---|
| Default, the 8 heaviest (unchanged set; rerun at commit af56dc6, clean tree) | 23 | 35.99 s | 0.38 s | 0.35 s | 972.5 MiB (earlier runs of the same set: 888.0, 629.8 and 440.2 MiB) | 461.5 MiB |
| `relvol_tod` alone (run before the engine refused it on crypto 1m) | 1 | 47.97 s | 2.38 s | 1.14 s | 737.5 MiB | 426.6 MiB |
| `relvol_tod, pv_flow, breakout` (run before C10) | 5 | 73.19 s | 3.14 s | 1.43 s | 897.1 MiB | 508.1 MiB |
| `--indicators all` (25 ids, 4 requests, stress; run before C10) | 44 | 128.69 s | 130.38 s task (2,544 of 2,544 chunks stale) | 136.65 s | 1,324.1 MiB | 495.0 MiB |

Reading: **`relvol_tod` is slow and its cache blobs are large.** Its state holds up to n volumes per time-of-day slot (1,440 slots on 1m crypto), about 0.7 MiB per chunk at n = 20, so one column takes about 427 MiB of the Economy cache (an ordinary column takes about 20 MiB) and a cold run takes 48 s; scanning for the first value of a never-valid output reads every chunk's state and took 116 s, and every request that asks for such an output pays that scan. For this reason the engine now refuses `relvol_tod` on a 24/7 market when a day holds more than 500 bars (crypto 1m; ruling C10); those runs were made before that rule, and the bench now skips `relvol_tod` on crypto 1m with a printed note. `pv_flow` and `breakout` are cheap (the three together cost 25 s more than `relvol_tod` alone). The default run is unchanged in time; its peak footprint varied between runs (440, 630, 888 and 972 MiB) and the cause was not investigated: the new ids do not run in that set, but `_read`, `KernelInput` and `_relvol_values` did change since 2B. All runs stay far under the 2,560 MiB budget. With all 25 indicators the Economy cache keeps nothing, so every request recomputes as a task of about 130 s (correctness unaffected). See `docs/KNOWN_LIMITATIONS.md` and ruling C9.

- **Analysis engine, Phase 2D.1** (`engine/bench/analysis_compute.py`, result in `analysis_compute_economy.json`, rerun at commit ca74a9b on a clean engine tree; `engine/bench/structure_latency.py`, result in `structure_latency.json`, rerun at commit 90d2cb2 from a clean tree; the earlier run at 4c9a458 recorded `"dirty": true` because the script's dirty check covers the whole repo and app work was in progress, not the engine): same machine (Apple M3 Pro, 18 GB, macOS 27.2.1, **not** a 16 GB machine), Economy, offline, tmp data folder. The `_mb` fields in the result files are MiB; values below are MiB.
  - **Default set changed.** `swing` has three output columns, so the 8 heaviest distinct indicators by columns are now `ichimoku, swing, adx, keltner, bbands, macd, supertrend, stoch` (24 columns; `ad` left the set). Because the set changed, the numbers are not directly comparable with the 2C row. 2,600,000 synthetic 1m bars, 636 chunks: cold 31.54 s (0 stale after), warm plan / task / read of 20,000 bars 0.09 s / 0.15 s (nothing to do) / 0.22 s, 100 appended bars 0.36 s (1 chunk), scan for an output that never becomes valid 6.8 s (`ichimoku`, 636 chunks). Peak `phys_footprint` 747.1 MiB (Economy budget 2,560 MiB; baseline 71.0 MiB), cache 481.7 MiB counted of 512, 784.2 MiB on disk; no eviction. Peaks of earlier runs of the previous set varied between 440 and 972 MiB (see the 2B.1 and 2C rows), so this peak is one sample, not a trend.
  - **Levels and MTF latency**, in-process through the real app, 20,000 random-walk bars on each of 5m, 1h and 1D, five requests per case (min / median / max):

| Request | Min / median / max | Notes |
|---|---|---|
| `POST /analysis/levels`, defaults (k=5, 0.5 ATR, min_touches 2) | 0.027 / 0.039 / 0.088 s | 2,375 pivots, `level_history` 12 calls, about 0.002 s each |
| `POST /analysis/levels`, k=2, 0.5 ATR | 0.030 / 0.031 / 0.031 s | 5,324 pivots, 12 history calls |
| `POST /analysis/levels`, k=2, 0.1 ATR (many small clusters, the worst case tried) | 0.029 / 0.029 / 0.045 s | 5,324 pivots, 12 history calls |
| `POST /analysis/mtf` (three timeframes, 400 bars each) | 0.031 / 0.032 / 0.033 s | |

  `level_history` is a Python loop over every bar after a level's second pivot. Since 89c76a7 levels are ranked and capped first, so it runs for at most the 12 kept levels, however many clusters there are. The first run of this script (commit 4c9a458, before that change, history for every cluster: 0.20 s at the defaults and 0.79 s in the worst case, up to 694 history calls) is superseded by the numbers above; those older numbers are upper bounds. Random-walk data; real series with clearer levels give fewer clusters. No case reached 1 s, so no limitation is recorded for the latency itself.

  - **Patterns latency (Phase 2D.2)**, same script and data (`structure_latency.json`, rerun at commit bfafd76 from a clean tree after the double bottom fix; the first run at 73bd953 counted 122 double bottoms at k=5 because of that bug and took 0.181 / 0.226 / 0.335 s), 20,000 1h random-walk bars, all six kinds, horizon 20, five requests per case (min / median / max). Memory was not measured for this request (it runs under an interactive lease estimate, no benchmark of its footprint was made):

| Request | Min / median / max | Returned |
|---|---|---|
| `POST /analysis/patterns`, defaults (k=5) | 0.149 / 0.150 / 0.166 s | 40 detections; history counts double top 132, double bottom 120, head and shoulders 11, inverse 21, range 66, channel 206 |
| `POST /analysis/patterns`, k=2 | 0.131 / 0.132 / 0.165 s | 40 detections; 85, 80, 20, 14, 212, 206 |

  Random-walk data; no case reached 1 s. The engine suite takes the same input shape in the tests.

  **Phase 2D.3 (13 kinds, stricter channel)**, rerun at commit 75e0d33 on a clean tree, same data and script: `POST /analysis/patterns` defaults (k=5) 0.234 / 0.236 / 0.251 s, k=2 0.230 / 0.235 / 0.261 s. About 0.09 s more than the 2D.2 figures above for the seven new kinds (one pivot scan) and the channel's extra residual tests; the other rows of the same run (levels, MTF) moved by about 0.005 s, so the machine was not slower. History counts at k=5: double top 132, double bottom 120, head and shoulders 11, inverse 21, range 66, channel 24, ascending triangle 1, descending 5, symmetrical 8, rising wedge 8, falling wedge 9, flag 5, pennant 2. No case reached 1 s.

  - **Relationships latency (Phase 2E)** (`engine/bench/relationships_latency.py`, result in `engine/bench/results/relationships_latency.json`, run at commit 3550ca9 from a clean tree with no test run active): same machine (Apple M3 Pro, 18 GB, macOS 27.2.1), offline, tmp data folder, 20,000 1h random-walk bars per instrument seeded through the real stores, in-process through the real app, five requests per case (min / median / max). Memory was not measured for these requests.

| Request | Min / median / max | Returned |
|---|---|---|
| `POST /analysis/correlation`, 3 instruments | 0.062 / 0.068 / 0.210 s | 19,999 aligned returns, 400 rolling points |
| `POST /analysis/correlation`, 12 instruments (the cap) | 0.356 / 0.381 / 0.401 s | 19,999 aligned returns, 400 rolling points |
| `POST /analysis/regimes`, 1 instrument | 0.070 / 0.071 / 0.086 s | 200 trend, volatility and momentum segments, 148 drawdown segments |

  Random-walk data with identical bar times, so every bar aligns; no case reached 1 s.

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

- **Phase 2 workload, Phase 2F** (`engine/bench/phase2_workload.py`; results in `engine/bench/results/phase2_workload_economy.json` (run 1), `phase2_workload_economy_run2.json`, `phase2_workload_economy_run3.json` and `phase2_workload_balanced.json`): Apple M3 Pro, 18 GB, macOS 27.2.1, **not** a 16 GB machine, offline, tmp data folder, in process through the real app, `phys_footprint` sampled every 250 ms. Command: `cd engine && uv run python bench/phase2_workload.py --profile economy` (about 2.5 min; `--profile balanced` likewise). Library: 500 synthetic instruments (150 crypto, 350 equity, 50 with no volume and flagged `missing_volume`) with 5 years of 1D bars, the first 50 also with 2 years of 1h bars, plus one crypto instrument with 2,600,000 1m bars for the chart workload; random walks from fixed seeds, the equity calendar is weekdays only (not the real exchange calendar), so values are not realistic prices. The scan: universe all, 1D, benchmark set, sorted by `abs_corr_change` (so the correlation features run), two conditions every instrument passes (500 matches, 500 kept). Chart workload: the 8 heaviest indicators on a 20,000-bar window of the 1m series, cache cleared before each run. Requests: stats, levels, patterns (1D, 5 years), MTF (one instrument) and correlation over 6 instruments. Run 1 was made at commit 5303227 on a clean engine tree with no vitest or playwright run active. Runs 2 and 3 and the Balanced run were made at d3d8998 on a clean engine tree after an app test run had ended (checked before and after each: none active); an earlier set of runs made while a Playwright test run was active was discarded, not used. Every figure is MiB or seconds.
  - Scan: 500 of 500 scanned, 63 batches of 8 (the last of 4), never fewer than 8 and never more than 8 on Economy. Cold scan 4.7 / 4.8 / 4.8 s (runs 1 to 3), and 4.5 / 5.1 / 5.1 s after one bar was appended to every instrument (no cache is involved, so the two are the same work). Peak footprint during the scan 198 / 371 / 264 (cold) and 201 / 374 / 286 (appended) against a baseline of about 75 and a 2,560 budget. On Balanced: 5.3 s cold, 8.0 s appended, peak 371 / 425. The Balanced appended-bar scan ran while the system reported `elevated` pressure and halved its batches as designed: 113 batches, the smallest 4 (not counting the last), against 63 batches of 8 cold, and the task carries the note "batches halved due to memory pressure". Smaller batches (and so about twice the checkpoints) are consistent with the 2.7 s difference; that they are its whole cause was not shown.
  - Chart workload alone, cold: 31.3 and 31.6 s (run 1), 32.6 and 33.1 (run 2), 32.5 and 32.7 (run 3); Balanced 34.4 and 32.4 s. The analysis cache held 481.7 of 512 MiB (Balanced: of 1,024), so nothing was evicted. Peak footprint of this scenario varied between runs: 483, 985 and 919 (Economy), 1,088 (Balanced). The cause of the variation was not investigated.
  - Requests alone (median of five rounds per run): stats 12 ms, levels 12 to 14 ms, patterns 19 to 21 ms, MTF 17 to 20 ms, correlation (6 instruments) 59 to 66 ms.
  - Combined (scan task, chart task and requests together), Economy: scan 6.1 / 6.1 / 6.2 s wall (against 4.7 to 4.8 alone); chart 46.1 / 42.5 / 50.4 s from request to answer (against 31.4 to 33 alone); peak footprint 612 / 925 / 1,101 (budget 2,560). Under Economy's one background slot the chart task showed `waiting_resources` for the whole scan and `running` afterwards. Requests answered by the engine during the scan (33 or 34 rounds of five) took a median of 1.04 to 1.28 times their solo time, and during the chart task (about 215 rounds) 1.14 to 1.39 times; the single slowest request was 11.5 times its solo median (a levels request while the chart task ran, run 3); across the three runs the slowest single request of each kind was 1.6 to 11.5 times its solo median. In absolute terms the slowest request while the scan ran took 0.17 s (a correlation request, run 2; 0.06 s alone), and the slowest of the whole combined run 0.46 s (a correlation request while the chart task ran, run 3; 0.07 s alone). Why the combined chart time is 10 to 18 s above the solo time plus the scan's wall time was not investigated. On Balanced the scan and the chart task ran at the same time (two background slots): scan 7.1 s, chart 39.3 s, requests 1.2 to 1.5 times solo (median), the slowest 0.20 s while the scan ran and 0.41 s after it.
  - Pressure: the system reported `elevated` for 0, 212 and 0 of about 550 samples on Economy runs 1 to 3 and 287 of 568 on Balanced; `critical` never, so no hold occurred. The scan's batch size stayed at 8 on every Economy run, including run 2, so the 212 elevated samples were not during a scan batch; on Balanced the elevated spells fell during the appended-bar scan (whose batches halved, above) and during the combined run, where the note "batches halved due to memory pressure" is on the **chart** task, not on the scan (the scan's notes there are empty and its batches were all 8). The note is added to every background lease that is active when pressure leaves normal, so it records that elevated pressure was seen during the task rather than that a batch boundary fell inside it. `elevated` without a hold is the designed behaviour: holds happen only at `critical`. What raised the system's pressure state on the 18 GB machine was not investigated (it is the whole machine's state, not only this process's).
  - Pass criteria: peak within budget in every run (Economy at most 1,101 of 2,560; Balanced 1,088 of 3,072); the scan holds one instrument's 400 bars at a time (checked by a behavioural test, `test_scan_walks_batches_with_one_batch_resident`, which records the order of reads and computations; the memory of one batch was not measured); no request starved under the criterion below.
  - Starvation criterion (ruling made at the final review, after these runs): in every group of a combined run, each request kind's **median is at most 2 times its solo median**, and **no single request takes more than 1 s while a scan runs**. Judged from the committed JSON, it is met on every run: medians at most 1.28 times solo while the scan ran and 1.39 after it (Economy), 1.51 (Balanced, scan and chart together); the slowest request while a scan ran took 0.12 / 0.17 / 0.16 s (Economy runs 1 to 3) and 0.20 s (Balanced), and the slowest of any group 0.46 s. Single requests did reach 11.5 times their solo median, which the criterion allows because those requests take 12 to 70 ms alone. The criterion was written after the results were seen, so it was not chosen blind; the bench computes the multiples but does not print a verdict for it. This is an 18 GB Mac, so 16 GB is argued from the budget (the Economy engine budget of 2,560 MiB leaves the rest of 16 GB to macOS and the app) and remains an owner check in VERIFICATION.md.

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

## Phase 3A Kronos spike (partial)

Throwaway venv, torch 2.15.0, MPS built and available. CPU reference context 400 horizon 48 one sample, seed 7: two processes bit-identical, forecast about 6.3 s, cached load about 1.1–1.5 s. Peak phys_footprint 945473504 bytes on the cold process and 643319320 bytes warm at context 512 horizon 12. Horizon 120 was not measured in that spike. Phase 3B measured it on the same machine class; see below. That measurement is still an 18 GB Mac.

## Phase 3B Kronos measurements

Machine for every number in this section: Apple M3 Pro, 18 GB (19327352832 bytes), macOS 27.2.1. This is not a 16 GB machine. The 16 GB Economy claim stays budget-argued from the peaks below. The real 16 GB run remains an owner check. Weights were not downloaded. The cache was `QUANTORA_HF_CACHE=/tmp/quantora-phase3a-kronos-R7t7/hf/hub`. Spike 2 and spike 3 are commit `988d81d`. Spike 4a is commit `ab32ddd` (unchanged in `988d81d`). Spike 4b is commit `650aa6a`. Each JSON file's `machine.git_commit` is the dirty tree at run time (`git_dirty` true), not the commit that stored the file. Samples are not calibrated probabilities.

`engine/bench/results/phase3b/spike2_memory.json`: `status` `ok`, `quick` false, 38 cells, none timed out (`cell_timeout_s` 900). Every cell below is in that file. A cell that is not in the file is not claimed. The Economy gate is `peak_footprint_bytes * 1.25 <= 3072 * 1024 * 1024` (3072 MiB). Import and load in the table are seconds, rounded to 3 decimals from `import_s` and `load_s`. Peaks are the file's `peak_footprint_bytes`.

The file's own `economy_gate` object, context 512 horizon 120 batch 5, passed on CPU (peak 692553312 bytes, scaled 865691640) and on MPS (peak 2155366032 bytes, scaled 2694207540). Both sit under the 3221225472-byte limit. Catalog `peak_mb` is 2072, the ceiling in MiB of `mps-c512-h120-b1` peak 2172291040 bytes. The CPU peak at that same cell is 663914080 bytes and is not the catalog figure. Residency is `ceil(2072 * 1.25)` = 2590 MiB, inside Economy's 3072 MiB. That residency is the budget argument on this 18 GB Mac.

Four MPS cells are over a profile budget after the 1.25 factor. `mps-c128-h120-b10` peak 7801096808 bytes and `mps-c128-h120-b5` peak 5234117176 bytes exceed Performance's 6144 MiB (and fail Economy). `mps-c128-h48-b10` peak 3454699416 bytes exceeds Balanced's 4096 MiB (and fails Economy; it fits Performance). `mps-c512-h120-b25` peak 3779086088 bytes exceeds Balanced and fits Performance (and fails Economy). Every other cell in the table passed Economy. `SAMPLE_BATCH` is 1 on economy, balanced and performance because of those short-context MPS peaks. That is a memory cap.

| Cell | Backend | Context | Horizon | Batch | Import s | Load s | Peak footprint (bytes) | Economy gate |
|---|---|---:|---:|---:|---:|---:|---:|---|
| `cpu-c128-h1-b1` | cpu | 128 | 1 | 1 | 0.543 | 1.116 | 639616584 | passed |
| `cpu-c128-h1-b5` | cpu | 128 | 1 | 5 | 0.564 | 1.120 | 655869512 | passed |
| `cpu-c128-h1-b10` | cpu | 128 | 1 | 10 | 0.538 | 1.118 | 674301632 | passed |
| `cpu-c128-h48-b1` | cpu | 128 | 48 | 1 | 0.534 | 1.116 | 651265752 | passed |
| `cpu-c128-h48-b5` | cpu | 128 | 48 | 5 | 0.533 | 1.118 | 659899880 | passed |
| `cpu-c128-h48-b10` | cpu | 128 | 48 | 10 | 0.532 | 1.118 | 702302224 | passed |
| `cpu-c128-h120-b1` | cpu | 128 | 120 | 1 | 0.540 | 1.113 | 656836408 | passed |
| `cpu-c128-h120-b5` | cpu | 128 | 120 | 5 | 0.535 | 1.122 | 670353184 | passed |
| `cpu-c128-h120-b10` | cpu | 128 | 120 | 10 | 0.541 | 1.120 | 682411808 | passed |
| `cpu-c512-h1-b1` | cpu | 512 | 1 | 1 | 0.538 | 1.118 | 649430648 | passed |
| `cpu-c512-h1-b5` | cpu | 512 | 1 | 5 | 0.530 | 1.115 | 686147168 | passed |
| `cpu-c512-h1-b10` | cpu | 512 | 1 | 10 | 0.529 | 1.119 | 707872592 | passed |
| `cpu-c512-h48-b1` | cpu | 512 | 48 | 1 | 0.541 | 1.112 | 666470080 | passed |
| `cpu-c512-h48-b5` | cpu | 512 | 48 | 5 | 0.529 | 1.113 | 687081104 | passed |
| `cpu-c512-h48-b10` | cpu | 512 | 48 | 10 | 0.573 | 1.118 | 689735672 | passed |
| `cpu-c512-h120-b1` | cpu | 512 | 120 | 1 | 0.540 | 1.117 | 663914080 | passed |
| `cpu-c512-h120-b5` | cpu | 512 | 120 | 5 | 0.540 | 1.120 | 692553312 | passed |
| `cpu-c512-h120-b10` | cpu | 512 | 120 | 10 | 0.540 | 1.121 | 721864528 | passed |
| `cpu-c512-h120-b25` | cpu | 512 | 120 | 25 | 0.539 | 1.113 | 838731984 | passed |
| `mps-c128-h1-b1` | mps | 128 | 1 | 1 | 0.584 | 1.206 | 764560944 | passed |
| `mps-c128-h1-b5` | mps | 128 | 1 | 5 | 0.539 | 1.213 | 839222856 | passed |
| `mps-c128-h1-b10` | mps | 128 | 1 | 10 | 0.533 | 1.208 | 1914849008 | passed |
| `mps-c128-h48-b1` | mps | 128 | 48 | 1 | 0.533 | 1.212 | 1273071704 | passed |
| `mps-c128-h48-b5` | mps | 128 | 48 | 5 | 0.531 | 1.213 | 1958905704 | passed |
| `mps-c128-h48-b10` | mps | 128 | 48 | 10 | 0.536 | 1.204 | 3454699416 | failed |
| `mps-c128-h120-b1` | mps | 128 | 120 | 1 | 0.535 | 1.223 | 2028833216 | passed |
| `mps-c128-h120-b5` | mps | 128 | 120 | 5 | 0.535 | 1.219 | 5234117176 | failed |
| `mps-c128-h120-b10` | mps | 128 | 120 | 10 | 0.653 | 1.599 | 7801096808 | failed |
| `mps-c512-h1-b1` | mps | 512 | 1 | 1 | 0.684 | 1.931 | 1866991200 | passed |
| `mps-c512-h1-b5` | mps | 512 | 1 | 5 | 0.559 | 1.363 | 2143258160 | passed |
| `mps-c512-h1-b10` | mps | 512 | 1 | 10 | 0.565 | 1.314 | 2245609176 | passed |
| `mps-c512-h48-b1` | mps | 512 | 48 | 1 | 0.555 | 1.271 | 1988216632 | passed |
| `mps-c512-h48-b5` | mps | 512 | 48 | 5 | 0.551 | 1.252 | 2153563768 | passed |
| `mps-c512-h48-b10` | mps | 512 | 48 | 10 | 0.544 | 1.277 | 2256783064 | passed |
| `mps-c512-h120-b1` | mps | 512 | 120 | 1 | 0.541 | 1.230 | 2172291040 | passed |
| `mps-c512-h120-b5` | mps | 512 | 120 | 5 | 0.543 | 1.217 | 2155366032 | passed |
| `mps-c512-h120-b10` | mps | 512 | 120 | 10 | 0.588 | 1.220 | 2254898904 | passed |
| `mps-c512-h120-b25` | mps | 512 | 120 | 25 | 0.536 | 1.219 | 3779086088 | failed |

**One sample, and the fit.** `engine/bench/results/phase3b/spike3_contract.json` key `g_cost`, same machine, commit `988d81d`. `sample_count` 1, seed 7, three repeats. Times below are seconds, rounded to 3 decimals from `warmup_s` and `mean_s`. Cold import and load for this file's `cpu_load` are 0.224 s and 1.966 s. Inside `g_cost`, torch is already imported (`import_s` 0.000153 s CPU, 0.000281 s MPS) and load is 1.674 s CPU, 1.939 s MPS.

| Backend | Context | Horizon | Warmup s | Mean s |
|---|---:|---:|---:|---:|
| cpu | 400 | 1 | 0.132 | 0.128 |
| cpu | 400 | 12 | 1.459 | 1.528 |
| cpu | 400 | 48 | 6.144 | 6.130 |
| cpu | 400 | 120 | 17.341 | 16.410 |
| cpu | 512 | 1 | 0.203 | 0.179 |
| cpu | 512 | 12 | 1.920 | 1.779 |
| cpu | 512 | 48 | 7.485 | 8.195 |
| cpu | 512 | 120 | 19.694 | 18.188 |
| mps | 400 | 1 | 1.071 | 0.057 |
| mps | 400 | 12 | 1.004 | 0.559 |
| mps | 400 | 48 | 2.862 | 2.335 |
| mps | 400 | 120 | 6.625 | 6.453 |
| mps | 512 | 1 | 0.078 | 0.071 |
| mps | 512 | 12 | 0.766 | 0.790 |
| mps | 512 | 48 | 3.071 | 3.097 |
| mps | 512 | 120 | 7.660 | 7.518 |

Least squares `t = a + b*H` in the same key, 12 points each. At context 512: CPU a 0.213, b 0.152; MPS a 0.042, b 0.062. At context 400, rounded to 3 decimals from the file: CPU a -0.154, b 0.137; MPS a -0.093, b 0.054. One CPU sample at context 512 horizon 120 has mean 18.188 s and warmup 19.694 s. The same MPS cell has mean 7.518 s. `BATCH_DEADLINE_S` stays 30 because that CPU mean is 18.188 s. `CANCEL_GRACE_S` is 25 because that CPU warmup is 19.694 s and cancel is observed at the end of the sample already running.

**Cancel on MPS, sample_batch 1.** `engine/bench/results/phase3b/spike4b_cancel.json`, same machine, commit `650aa6a`. Acknowledgement max: horizon 1 is 20.7 ms, horizon 48 is 783 ms, horizon 120 is 2247 ms. Footprint after load 725058904 bytes (`device` `mps`, `fallback` null). The orphaned worker was gone in 0.030 s. The larger-batch series was not run.

**Memory after exit.** Same machine, `spike2_memory.json` key `memory_returned`, commit `988d81d`. Clean exit of `cpu-c128-h1-b1`: pid gone, reclaimable delta -44236800 bytes. The SIGKILL record says `pid_gone` false at 5.012 s. The harness reaps the child only after that poll, and `kill(pid, 0)` is true for an unreaped zombie, so that field is not a claim that a live worker outlasted SIGKILL.

**MPS in the footprint.** Same file, key `mps_footprint_ratio`, cell `mps-c512-h120-b25`. `torch.mps.driver_allocated_memory` / footprint at the end is 1.059 (file `driver_over_footprint_end` 1.0589019649026; driver 3877601280 bytes, footprint end 3661907720 bytes, peak 3779086088 bytes). `current_allocated_memory` / footprint at the end is 0.118 (file `allocated_over_footprint_end` 0.11798835389549357; allocated 432062464 bytes). Allocated memory alone understates the footprint. The driver ratio is inside 25%.

## Phase 3D Chronos-Bolt spike

Machine: macOS 27.2.1, arm64. This is not a 16 GB measurement. The 16 GB check stays with the owner. Evidence: `engine/bench/results/phase3d/spike5_alternative.json`.

Chronos-Bolt small, CPU, context 512: peak `phys_footprint` 543262256 bytes. Horizon-48 latency after warmup 0.0104 seconds. The gate is 1 GB and 5 seconds. Both measured numbers sit inside it. MPS peak on the same run is 599065944 bytes. Catalog `peak_mb` is 648, the CPU peak in MiB times the residency factor, rounded up, and still at most 1024. `context_length` is 2048 and `prediction_length` is 64.

TimesFM 3 (`google/timesfm-3.0-pytorch`, 330710976 parameters) was measured and not shipped. Its CPU peak on the corrected run is 1565329520 bytes and its horizon-48 latency is 0.0863 seconds. Both are worse than Chronos-Bolt. Its MPS peak on the first pass is 1638729672 bytes.

## Phase 3F product-path forecast

Same Mac as the Phase 3B section: `memory_bytes` 19327352832. This is not a 16 GB machine. The JSON files record `git_commit` `4360c892ccbac21bf8fa0b683b4117ee7e4ed0b4` and `git_dirty` true, because the bench was uncommitted when it ran. Economy model budget is 3072 MiB. A cell is inside the budget when `peak_footprint_bytes * 1.25` is at most `3072 * 1024 * 1024`. `peak_footprint_bytes` is the larger of the engine process and the worker pid. The engine pid does not include the worker. `GET /system/status` is timed immediately after `POST /forecasts` returns.

`engine/bench/results/phase3f/workload_economy.json`: `ok` true, `approximated_16gb` false, `ballast_gb` 0, 256 synthetic 1h bars. Every ran cell finished, left no worker pid, and answered status with HTTP 200.

| Cell | Backend | Context | Horizon | Samples | Wall s | Peak bytes | Engine bytes | Worker bytes | Status latency s |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|
| `baseline:last` | cpu | 64 | 12 | 10 | 0.1103 | 120210464 | 120210464 | 0 | 0.0018 |
| `baseline:drift` | cpu | 64 | 12 | 10 | 0.0589 | 121865248 | 121865248 | 0 | 0.0009 |
| `chronos-bolt-small` | cpu | 256 | 12 | 1 | 0 | 0 | — | — | 0 |
| `kronos-base` | cpu | 256 | 12 | 1 | 4.0069 | 657278344 | 129123360 | 657278344 | 0.001 |
| `kronos-base` | mps | 256 | 12 | 1 | 3.8357 | 983238480 | 141821152 | 983238480 | 0.001 |

The Chronos row is `skipped_no_weights`. The worker environment was ready. The pinned snapshot `amazon/chronos-bolt-small` revision `772f3d25d38aec6d914c8949dab4462e2d46f5d8` was not in `QUANTORA_HF_CACHE` (unset), `/tmp/quantora-phase3a-kronos-R7t7/hf/hub`, or `~/.cache/huggingface/hub`. Nothing was downloaded. Spike 5 remains the Chronos memory record.

Kronos status returned in 0.001 s while the forecast wall was 4.0069 s on CPU and 3.8357 s on MPS. The CPU worker peak 657278344 bytes, times 1.25, is 821597930 bytes. The MPS worker peak 983238480 bytes, times 1.25, is 1229048100 bytes. Both sit under the 3221225472-byte Economy limit. These cells are context 256, horizon 12, one sample. They do not replace the context 512 horizon 120 grid in the Phase 3B section.

`engine/bench/results/phase3f/workload_economy_ballast.json`: `approximated_16gb` true, `ballast_gb` 2, baselines only. The hold sits in the engine process, so the peaks include it: `baseline:last` 2270284464 bytes, `baseline:drift` 2270825136 bytes. Status latency was 0.0019 s and 0.001 s. This is not a Kronos measurement and not a measurement on a 16 GB machine. The real 16 GB run stays an owner check.

## Phase 4A LangChain footprint

Importing `langchain_core` and `langchain_openai` adds 81.8 to 86.0 MB of `phys_footprint` (three fresh processes, Apple M3 Pro, 18 GB), under the 120 MB gate. The import is lazy and only happens on the first AI call. Evidence: `engine/bench/results/phase4a/spike1_langchain.json`. The 16 GB Economy claim is still an owner check.
