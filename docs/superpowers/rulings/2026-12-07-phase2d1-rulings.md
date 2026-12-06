# Phase 2D.1 engine rulings

Decisions made while building the swing indicator, the levels endpoint and the multi-timeframe summary (plan `docs/superpowers/plans/2026-12-07-phase2d1-structure.md`, tasks E1 to E4). Machine for the benchmarks: Apple M3 Pro, 18 GB RAM, macOS 27.2.1, Python 3.12. Offline, tmp data folder. Chart-side rulings are appended by the chart tasks.

## Rulings made while writing the plan

- **(a) Pivot tie rule.** A high is a pivot when it is strictly greater than the k highs before it and greater than or equal to the k highs after it (lows symmetrically). Equal highs therefore give one pivot, the first.
- **(b) `swing.lag` is a float column** equal to k on every row from the first valid bar, not a flag-kind column, so the chart needs no parameter lookup (as in 2C ruling C1, flag columns are cast to uint8).
- **(c) Levels and MTF are inline only and uncached**, as `/analysis/stats` is.
- **(d) `definitions_version` is `"2d.1"`** in the levels and MTF responses.
- **(e) ATR and the history horizon.** The levels' ATR is Wilder ATR(14) from the existing kernel, evaluated at the latest pivot's confirmation bar; `held` and `broke` use a fixed 10-bar horizon and a one-ATR exit.

## Rulings made in E1 to E3

- **Swing state.** The kernel keeps the last 2k highs and lows. In the combined (tail plus new) array, p >= 2k equals global index >= 2k, because the tail is full length by then.
- **Swing inputs and lag** are ("high", "low") and a float `lag` (k from index 2k), as planned.
- **Versions.** `ENGINE_VERSION` is "4". The engine-version-bump service test now patches to "5" and `test_versions` expects "4". `CACHE_SCHEMA_VERSION` is unchanged.
- **Clustering ATR.** The ATR is taken at the latest-confirmed pivot of the open cluster before the candidate is added. If that ATR is still warming up, the first valid ATR of the window is used; with no valid ATR in the window, `levels` is `[]`.
- **Short windows.** A window with fewer than 2k + 1 bars returns `levels` `[]` and `pivots` {0, 0}. `pivots` counts every confirmed pivot in the window, not only clustered ones.
- **Level history.** It starts after the confirmation bar of the cluster's second pivot (that bar is used only to know whether price was already in contact). "Within the next 10 bars" means bars b + 1 to b + 10 after the test bar b. The first close at or beyond band_high + ATR(c) or band_low − ATR(c) decides: the side price came from (the side of close[b − 1]) is `held`, the opposite is `broke`. Bars with an undefined ATR are skipped. Unsettled tests count only in `tests`.
- **Ranking and bounds.** Levels are ranked by distance from the band edge (0 inside the band) in ATR at the last valid bar, ties by distance from the level price, capped at 12. `min_touches` is 2 to 50, `tolerance_atr` is above 0 to 10, `k` is 2 to 50.
- **Wording and leases.** Levels and MTF notes say "not predictions". Both endpoints take the interactive lease, with an estimate from a minimal spec list (floor 32 MB).
- **MTF uses the kernels directly (deviation from the design).** Design section 5 says MTF reuses the service; the task brief and the code run the kernels as pure functions on the 400-bar window instead, so MTF never reads or writes the analysis cache. The service gained `datasets()` (coverage rows with bars, longest timeframe first, the primary rule when `source` is null) and `read_latest()` (the latest n bars and their flags). The design's wording is superseded for this endpoint; ANALYSIS.md and KNOWN_LIMITATIONS.md state what the code does.
- **MTF trend.** slope = (SMA50[−1] / SMA50[−11] − 1) × 100; boundaries are strict (exactly ±0.1 % is flat). `range_position` needs 100 bars. `atr_percentile` is 100 × the share of valid window ATRs at or below the last. `flagged_bars` counts bars with any gap or quality flag bit.
- **MTF top-level evidence.** `timeframe` is the comma list of the timeframes returned, `source` the single source or "primary per timeframe", `volume_scope` "unknown" when mixed, flagged counts summed, `provisional` if any timeframe is. A requested timeframe without a dataset (or an empty one) goes to `omitted` with reason "no data"; no dataset at all, or an unknown source, gives 404 `bars.no_data`.
- **Agreement sentences.** All equal: "A, B and C trends agree: up". Mixed: groups joined by "; " ("A and B trends are up; C trend is down"). One known: "Only A has enough data to state a trend: up". None: "No timeframe has enough data to state a trend". A timeframe with a null trend adds "X has too few bars to state a trend". Flat is reported as a value, never merged.
- **Shared helpers.** `kernel_input()` in `analysis/stats.py`, and `_window_evidence()`, `_stat_bars()` and `_tf_provisional()` in `api/routes/analysis.py`; stats now uses them with unchanged behaviour. `make typegen` was run after E2 and E3; `openapi.json` and `schema.d.ts` are committed.
- **Tests updated for 26 indicators** (registry set and clusters, API list tests).

## Rulings made in E4

- **Bench smoke edits outside the E1 brief.** After E1, `analysis_compute.py --indicators all` listed every registry id, so the bench smoke tests failed. In E1 `swing` was added to the last entry of `GROUPS` (a group of 4) and the expected count in `tests/bench/test_analysis_bench_smoke.py` changed from 24 to 25 (all 26 ids minus `relvol_tod`, which crypto 1m refuses). These edits were unrequested but needed for a green `make test`; they stay.
- **The default bench set now includes `swing`.** The default is the 8 distinct indicators with the most output columns. `swing` has 3 columns, so it enters and `ad` (2 columns, one of several 2-column ties) leaves: `ichimoku, swing, adx, keltner, bbands, macd, supertrend, stoch`, 24 columns. Results are not directly comparable with the 2C default row. The docstrings say 24 columns and 25 ids on crypto 1m.
- **Levels and MTF latency are benchmarked by a new script**, `engine/bench/structure_latency.py` (tmp data folder, in-process through the real app), because `level_history` is a Python loop run once per cluster over up to 20,000 bars and was not covered by the analysis bench. Measured: levels 0.2 s at defaults, 0.8 s in the worst case tried; MTF 0.03 s; see HARDWARE.md. Under the 1 s threshold, so no latency limitation is recorded beyond the scaling note.
- **The integration test passed on its first run.** `test_levels_and_mtf_on_seeded_dataset` exercises behaviour built and tested in E2 and E3, so there was no red step to observe; it was checked to assert on specific values (levels 110.5 and 99.5, timeframes ["1D", "1h"], no lease left held) rather than only on status codes. `seed_zigzag` gained `tf` and `step` parameters (defaults unchanged) to seed the daily dataset.
- **Units.** `*_mb` fields in the result files are MiB (`MB = 2**20` in the bench); HARDWARE.md states MiB.
- **`make lint` was not clean at the repo level during E4** because the concurrent chart work in `app/` (not touched here) had a failing `pnpm -C app lint` (`pivotLegend` and `swingMarkers` not yet exported). The engine checks (ruff check, ruff format, mypy --strict) were clean.

## Rulings made in C2 (chart: tabs)

- **`useMtf` sends no source.** The request names the instrument, `adjust` "split" and the sessions only, so each timeframe uses its own primary dataset (the engine rule). The refetch key still includes the chart's timeframe and source, so choosing another primary asks again, and a `data.updated` for the instrument asks again.
- **The Structure tab reuses the chart's `useLevels`.** `index.tsx` passes `{on, levels, precision?}` to the drawer; the tab does not fetch. With the toggle off the tab says Structure is off and nothing is requested.
- **No score, direction or colour-only cue in Timeframes.** Columns are timeframe, trend (with SMA50 slope and the close against SMA50), ADX, RSI with zone, ATR % with percentile, range position, relative volume, flagged bars and status (Final or Provisional). Range position is shown as a percentage of the 100-bar range; relative volume as "1.25x".
- **Panel headings.** The Structure and Timeframes panels use `h3` section headings that differ from their tab names (Levels, How this was calculated; Where they agree, By timeframe), so no heading repeats the tab label. All four drawer panels got `tabindex` 0. The Statistics panel keeps its existing "Statistics" section heading (not changed here).
- **Wide tables scroll.** The levels and timeframes tables sit in a focusable, labelled scroll region rather than wrapping seven and nine columns into a 280 to 520 px drawer.
- **Price precision in the Structure tab** is the instrument's `price_precision` when set, else sized from the smallest level price.
- **Test fixtures.** The workspace test's default `/analysis/levels` answer now carries `pivots` and `evidence` like the real response, because the Structure tab reads them.
- **Stale-guard check.** With `if (current())` removed from `useMtf`, `useMtf ignores stale responses` fails (return to the first key scenario); restored, it passes.
- **e2e.** The first `make e2e` run failed one unrelated timing test (`loading 5,000 bars keeps every main-thread task under 50 ms`, 53 ms); a rerun passed all (31 and 2). Reported as a flake, no change made.

## Band A fix round 1

- **Pooled clustering stays (ruling).** Pivot highs and lows are clustered together, because a broken level acts as the opposite kind afterwards and `side` is taken from the last close. The plan chose this; design section 3 "Levels" said "same side" and has been corrected to say pooled.
- **Rank and cap before history.** Levels are ranked (distance from the band in ATR) and capped at 12 before `level_history` runs, so at most 12 history loops run per request. Results for windows with 12 or fewer levels are unchanged (pinned by a test).
- **Response unions.** `side`, `trend`, `rsi_zone` and the omitted `reason` are `Literal` types, so the generated schema carries the unions. A timeframe that has bars but no primary dataset (source not named) is omitted with reason "no primary dataset"; "no data" is kept for a timeframe with no bars.
- **Agreement wording.** All timeframes flat reads "1D, 1h: trend is flat on all"; several null-trend timeframes read "X and Y have too few bars to state a trend".
- **MTF recursive indicators** (RSI, ATR, ADX) are seeded on the latest 400 bars, not the whole series, so they can differ from the chart's value at the same bar by about 1e-12 after 380 post-warm-up bars; identical when a dataset has under 400 bars. MTF runs kernels directly instead of through the cached service (design section 5 said reuse the service).

## Final review fix wave

- **RSI zone labels follow the design.** `rsi_zone` is `above_70`, `below_30` or `neutral` (a Literal); the Timeframes tab writes "above 70" and "below 30". "Overbought" and "oversold" imply mean reversion, which the rest of 2D avoids.
- **MTF fields stay flat** (`adx`, `rsi`, `rsi_zone`, `atr_pct`, ... rather than the design's grouped `trend_strength`, `momentum`, `volatility`, `volume`): flat fields are simpler for the table and carry the same numbers. Plan names win here; ruled by the coordinator.
- **Level history is measured against a band drawn with hindsight.** Disclosed in ANALYSIS.md, KNOWN_LIMITATIONS.md and, briefly, in the Structure tab's history sentence. Counts use only later bars; the band includes later pivots, so counts lean towards `held`. 2D.2 pattern history should face the same question.
- **Omitted timeframes** (no `timeframes` given) are sorted longest first, deterministically.
- **Latency numbers refreshed** after the rank-then-history change (0.03 to 0.04 s for levels); the earlier numbers were upper bounds.

