# Phase 2B.1 engine rulings

Decisions made while building the indicator catalogue's engine side (13 new indicators, plan `docs/superpowers/plans/2026-12-06-phase2b-indicator-catalogue.md`, tasks E1 to E6). Machine for the benchmark: Apple M3 Pro, 18 GB RAM, macOS 27.2.1, Python 3.12. Offline, tmp data folder.

## B1. Ichimoku has no `disp` parameter and returns unshifted values

Design §4 listed `disp=26` among Ichimoku's parameters. The engine has no such parameter (a deviation from the design, same behaviour): `tenkan`, `kijun`, `senkou_a`, `senkou_b` and `chikou` are each on the bar they are computed from, and `chikou` is the close. The displacement is the kijun period (26 by default) and the chart applies it by bar index when it draws, so a display choice never changes cached values or multiplies cache entries. A shifted value would also sit on a timestamp it was not computed at and need bars that do not exist yet. Cost: the cloud ends at the last bar instead of projecting ahead (design option 1); the chart plan does the shifting.

## B2. `KernelInput.periods_per_year`

Historical volatility needs bars per year, which depends on the dataset's timeframe and asset class. `KernelInput` carries it as a required float, built once in `AnalysisService._read` from `analysis/annualise.periods_per_year(tf, asset_class)`, so kernels stay pure functions of their input and the cache key (which already contains timeframe and instrument) needs no new field. Table: crypto 365 days, equity 252 sessions of regular hours, `1W` 52, `1M` 12; equity 1h is 7 per session, an approximation (derived 1h buckets are six full hours plus a half-hour bucket, so the true count of full hours is 6.5). The service adds an evidence note naming the factor, and says that overnight gaps are included in intraday equity returns and that the same constants serve `sessions=all`. Cost: an unexpected asset class now raises for every request (it is computed eagerly), not only for `hv`; asset classes are `equity`, `etf` and `crypto` only, so no action.

## B3. `ENGINE_VERSION` "2"

Bumped from "1" in E1, as the registry definition changed (a required `cluster` field, a new kernel input) and the cache key contains the engine version. One-time cost: chunks computed by 2A.1 miss and recompute when next viewed. `test_engine_version_bump_misses` now bumps to "3".

## B4. A/D restart bar includes its own flow, unlike OBV

After a missing-volume bar the running total is not comparable with the one before it, so `ad` restarts at 0 on the next bar (flag `restart = 1`), as `obv` does. The two differ on the restart bar itself. OBV's restart bar is 0, because OBV is a function of the change from the previous close and a restart bar has no previous close. An A/D bar's contribution is CLV × volume from its own high, low, close and volume, so the restart bar adds it: the value there is its own CLV × volume, consistent with "the running total restarts". Cost if wrong: the first value after a missing-volume bar differs by one bar's flow from a reading that gives the restart bar 0. Documented in `docs/ANALYSIS.md` ("A/D restart").

## B5. Supertrend `direction` is a float column; the first ATR bar starts up

Flag outputs are cast to uint8 when a result is read (NaN becomes 0), which loses −1. `direction` is therefore a float column holding +1 (up-trend) or −1 (down-trend), null until the first ATR. The first bar that has an ATR starts in an up-trend (the TradingView convention); afterwards the trend flips up when the close is above the final upper band and down when it is below the final lower band (the current bar's finals, standard carry). `value` is the lower band in an up-trend, the upper band in a down-trend. Cost if wrong: the first flip differs from a platform that seeds the direction differently.

## B6. Null-reason classification for volume indicators

A null in an output of an indicator that needs volume is counted, in order, as `missing_volume` when its window holds a missing-volume bar, else `warmup` when it is before the output's series-wide first valid timestamp, else `undefined`. The window is `registry.volume_window`: 1 bar for `obv`, `vwap`, `relvol` and `ad`, n for `cmf`, n + 1 for `mfi`. The rule is series-wide: the service reads the missing-volume flags of the up to w − 1 bars before the range start and prepends them before testing the window, so a null at the start of a window caused by a missing bar before it is `missing_volume` however the user pans (band A review, Important 2; fixed in 5d8aae3). Precedence is deliberate: a warm-up null whose partial window holds a missing bar is labelled `missing_volume`, not `warmup`. Cost: for a series with missing volume near its start, the warm-up count is smaller by those bars.

## B7. Benchmark result: memory is fine, the Economy cache cap is not enough for all 22 at once

`uv run python bench/analysis_compute.py --profile economy --bars 2600000 --tf 1m` (2026-12-06, commit bc41cf1 plus the bench change; result in `engine/bench/results/analysis_compute_economy.json`). 2.6M bars, 636 chunks, 22 indicators (39 outputs) in three requests, run as `compute_analysis` tasks.

| Measure | Result | Limit |
|---|---|---|
| Peak `phys_footprint`, whole run | 1,173.9 MB (cold 1,048.9, warm 1,128.8, append 1,173.9; baseline 74.4) | Economy budget 2,560 MB: **inside** |
| Cold compute | 90.13 s for 1,908 chunks (the nine of 2A.1 took 31.4 s) | none set |
| Cache after cold, counted / on disk | 477.9 MiB / 1,144.6 MiB | cap 512 MiB: **at the cap, and 1,272 of 1,908 chunks were evicted** |
| Warm task | 79.58 s, 1,876 chunks recomputed | |
| 100 appended bars | 97.53 s, 1,908 chunks recomputed | |

The run exits non-zero with "chunks left stale (the cache evicted what it had just computed)". All 22 indicators need about 780 MiB for this series (about 21 MB per output column, 39 columns), more than the 512 MiB Economy cap. The criteria were not changed. I did not tune any cap. A second run of the 8 heaviest instances by output count (`--indicators ichimoku,adx,keltner,bbands,macd,supertrend,stoch,ad`, 23 columns, result in `analysis_compute_economy_8.json`) passes: peak 898.3 MB, cold 42.63 s, cache 461.5 MiB of 512 (90%), no stale chunks, warm task 0.15 s, 100 appended bars 0.36 s (one chunk).

Ruling: **the cache caps (512 MiB / 1 GiB / 2 GiB) stay as they are.** Eight instances are the most the app asks for at once (`MAX_SPECS` and the chart's cap of 8), and they fit on Economy even in the heaviest combination; the 1 GiB and 2 GiB profiles hold all 22. What does not fit is a user holding all 22 over 5 years of 1m on Economy, which the app cannot do at one time. The interactive ceiling is unchanged (the cold run computes all 22 in about 35 microseconds per row, 90.13 s over 2.6M rows). Recorded in KNOWN_LIMITATIONS; `analysis_compute.py` gained `--indicators` so the realistic working set can be benchmarked, and a clearer FAIL message. If the owner wants the full catalogue to fit Economy, the change is a cap change (to about 1 GiB, a ruling and `test_interactive_ceiling_values`-style test), not a code change. Sixteen GB hardware has not been measured (this is the 18 GB Mac).

## B8. Deferred items

- `stoch` carries `tail_close` (n − 1 closes) in its state but never reads it; the close used is always the current bar's. Dead state, slightly bigger cache blobs. Removing it changes the state shape (an `ENGINE_VERSION` bump) and `test_group_a_state_is_bounded_by_lookback`.
- `mfi` is null when the **oldest** of its n + 1 bars is missing volume, though only that bar's typical price is used. Kept for a single `volume_window` rule; documented in `docs/ANALYSIS.md`.
- `kernels/recursive.py` imports private helpers (`_roll`, `_tail`, `_floats`) from `kernels/rolling.py` (for `stochrsi`). They should move to a shared module.
- Golden inputs have no flat windows, so the flat-window paths rest on hand tests.
- The chart does not know the 13 new ids yet (placement, series definitions, saved-selection ids); the picker lists whatever the registry returns.
