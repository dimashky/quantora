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

## B7. Benchmark result: memory is fine; the Economy cache holds about 25 output columns

First run (2026-12-06, commit bc41cf1 plus uncommitted bench changes; superseded below): all 22 indicators over 2.6M 1m bars computed in 90 s with a peak of 1,173.9 MB, but 1,272 of 1,908 chunks were evicted because 39 output columns need about 780 MiB. I also ran the 8 heaviest distinct indicators (23 columns), which fit (461.5 MiB). That first reading called the 8-heaviest set "the real worst case"; **that premise was wrong** (band B review, Important 1): the cap is on bytes, about 21 MB per output column on this series, so about 25 columns fit, and the chart's cap is 8 *instances* (`MAX_INDICATORS`), not 8 distinct indicators. 8 Ichimoku with different parameters is 40 columns, 4 Ichimoku and 4 Keltner 32; both exceed the cap (computed from the column size, not run). Superseded by B9.

Re-run after the fix, clean tree (commit c97f1aa, `engine/bench/results/analysis_compute_economy.json`, default = the 8 heaviest distinct, 23 columns): peak 440.2 MB of 2,560, cold 35.69 s, cache 461.5 MiB of 512, no stale chunks, warm task 0.10 s, 100 appended bars 0.36 s (one chunk). Stress (`--indicators all`, `analysis_compute_economy_all22.json`): peak 768.1 MB, cold 74.88 s, 1,272 of 1,908 chunks evicted, warm task 81.34 s, append 77.68 s. (The earlier peaks of 898 and 1,174 MB came from runs of an intermediate code state; footprint varies by run, all far inside the budget.) The 2A.1 nine-indicator figures are in the result file of commit 51bbae2.

## B9. The Economy cache cap stays at 512 MiB; the bench default is the heaviest distinct set

Ruling (coordinator, band B fix round 1): **do not raise the Economy cap.** Reasons: eviction costs time, not correctness. Every chunk is validated by its chain key, so an evicted chunk is recomputed and a read never serves a stale value. The cost is a task of about 80 s per request when a user holds more than about 25 columns of a 5-year 1m series on Economy. The 1 GiB and 2 GiB profiles hold more (all 22 need about 780 MiB). Recorded in KNOWN_LIMITATIONS and HARDWARE with the corrected premise.

Bench: the default scenario is the 8 heaviest distinct indicators (`ichimoku, adx, keltner, bbands, macd, supertrend, stoch, ad`, 23 columns); `--indicators all` is the all-22 stress; `--indicators a,b,c` a subset. Cache cap and stale chunks are informational (`cache_within_cap` and `cache_thrash` in the result, a NOTE on stdout); only a peak footprint over the engine budget fails the run. The 8-instances-of-one-indicator case is described in the docs, not benchmarked.

Related fix: when `MAX_PLAN_ATTEMPTS` plans are used up because a needed chunk was evicted (`CacheEvicted`, a `PlanOutdated` subclass), the error keeps the code `analysis.data_changed` (the app maps it) but its message says the cache is too small and the data did not change. A distinct code was not added, to keep the app contract. A retry that does not count against the attempts was not added either (deferred).

## B8. Deferred items

- `stoch` carries `tail_close` (n − 1 closes) in its state but never reads it; the close used is always the current bar's. Dead state, slightly bigger cache blobs. Removing it changes the state shape (an `ENGINE_VERSION` bump) and `test_group_a_state_is_bounded_by_lookback`.
- `mfi` is null when the **oldest** of its n + 1 bars is missing volume, though only that bar's typical price is used. Kept for a single `volume_window` rule; documented in `docs/ANALYSIS.md`.
- `kernels/recursive.py` imports private helpers (`_roll`, `_tail`, `_floats`) from `kernels/rolling.py` (for `stochrsi`). They should move to a shared module.
- The route and task still treat a chunk evicted between planning and reading as a retry of the same three attempts; a smarter retry under heavy eviction is deferred.
- Golden inputs have no flat windows, so the flat-window paths rest on hand tests.
- Resolved: the chart learned the 13 new ids in C1–C3 (placement, reference lines, Ichimoku cloud, Supertrend styling).

## B10. ADX: DX is 0 when +DI = −DI = 0

Design §4 says a zero denominator gives null (`undefined`). For `adx`, when the smoothed true range is above 0 but +DI + −DI = 0 (no directional movement, e.g. a run of inside bars), the kernel sets DX = 0, so ADX decays towards 0 instead of going null. Why: it is the TA-Lib convention and a flat-direction market genuinely has no trend. Cost if wrong: ADX shows 0 where a strict reading shows a gap; switching to null changes values, so it needs an `ENGINE_VERSION` bump. Found in the final review (I1).
