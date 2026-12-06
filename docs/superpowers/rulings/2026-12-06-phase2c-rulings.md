# Phase 2C engine rulings

Decisions made while building the volume indicators and the statistics endpoint (plan `docs/superpowers/plans/2026-12-06-phase2c-volume-stats.md`, tasks E1 to E4). Machine for the benchmark: Apple M3 Pro, 18 GB RAM, macOS 27.2.1, Python 3.12. Offline, tmp data folder. Chart-side rulings are in the chart tasks' own records.

## C1. `pv_flow.div` and `breakout.dir` are float columns

The service casts flag-kind columns to uint8 (`nan_to_num`), which would turn -1 into 255 and a null into 0. Both columns hold +1, -1 or 0 with nulls, so they are registered with kind `float`, as `supertrend.direction` is. The plan's "flag-kind column test" became a test that these outputs are float.

## C2. `/analysis/stats` is inline only

The route reads at most the 20,000-bar window cap (the same `check_window` rule as the series route; over the cap it returns the existing plain-language error), so it needs no lease escalation, task or cache. The design said "same policy"; at 20,000 bars an interactive lease is bounded. The body uses `instrument_id`, as the series body does (not `instrument`).

## C3. `KernelInput.slot`

`KernelInput` gains a required `slot` field after `anchor`: the bar's time-of-day slot, minutes since midnight in New York time for equities and ETFs and in UTC for crypto, so DST is handled because it is computed in the local zone. `AnalysisService._read` fills it only when `relvol_tod` is in the batch (`slot_keys` is not free); other batches get zeros. All kernel test constructors were updated. `ENGINE_VERSION` is "3"; `CACHE_SCHEMA_VERSION` is unchanged.

## C4. `pv_flow` edge rules

- The first bar of the series has no previous close, so it is treated like a missing-volume bar: null, and not in the window.
- The previous close is carried across chunks, including over missing-volume bars (the close itself is valid).
- `div` measures the close change from the previous close of the window's oldest bar to the current close, which equals the n-bar change when the bars are contiguous.

## C5. `breakout` edge rules

`breakout.dir` is computed on missing-volume bars, because highs and lows are valid there; only `value` is null on such a bar. Missing-volume bars stay out of the relative-volume mean. `_relvol_values` was extracted from `relvol` and shared; `relvol`'s output is unchanged. It gained `over="ignore"` in its error state (a subnormal mean overflowed in a hypothesis case).

## C6. Intraday-only refusal text

`relvol_tod` joins `vwap` as intraday-only, so the refusal hint is generic: "<label> needs intraday bars (4h or shorter), because it works within a day."

## C7. Statistics definitions

- The sample standard deviation (n - 1) is used for `stdev`; skew and excess kurtosis use population central moments. Both are documented in `docs/ANALYSIS.md#statistics`.
- The histogram is `null` when there are fewer than 3 returns or the 0.5 and 99.5 percentiles coincide; quantiles are a dict of `null` values when there are fewer than 3 returns.
- A constant series is detected by a relative threshold on the second moment (1e-24 of max(1, mean squared)), so rounding dust counts as zero spread and skew and kurtosis are `null`.
- Breakouts call the `breakout` kernel directly with rv = 20, so the relative volume is over the previous 20 non-missing volumes (stated in the evidence notes). The prior-range extremes used for "reversed" are recomputed as the maximum high and minimum low of the previous n bars, the same definition.
- `count_up` and `count_down` count all breakouts; `reversed_*` are among the classed ones; a breakout without n bars after it is in neither the reversed nor the held median.
- `volume_by_time` (after C11) lists a slot with a zero mean volume with `mean_rel_volume` 0, is empty only when the overall mean is 0, and is `null` for timeframes outside `INTRADAY_TFS`.
- The response is serialised as strict JSON (`json.dumps(..., allow_nan=False)` of `model_dump(mode="json")`), with `response_model` declared so the typegen sees the schema.
- The evidence is an `EvidenceMeta` with no indicators, the window's flagged counts, and notes (definitions, the no-order-book caveat, the volume scope).

## C8. `relvol_tod` state size and cost

See the benchmark section below and `docs/KNOWN_LIMITATIONS.md`. The carried state holds up to n volumes per slot, as hex floats in JSON.

## C11. `volume_by_time` baseline

The plan's definition (mean of v / that slot's own mean) is 1.0 for every slot by algebra. Ruling after review: `mean_rel_volume` is the slot's mean volume divided by the mean volume of all non-missing bars in the range (above 1 is busier than average). Field name and shape are unchanged.

## C10. No time-of-day relative volume above 500 bars a day, and n at most 60

Cost ruling: `relvol_tod` keeps one volume history per slot, so on crypto 1m (1,440 slots) one column fills about 427 MiB of the 512 MiB Economy cache and a first-valid scan takes 116 s (C9). The registry refuses it on a market when a day holds more than 500 bars of the timeframe (`MAX_SLOTS_PER_DAY`, from `annualise.bars_per_day`): crypto 1m is refused, with the hint "Time-of-day relative volume needs a timeframe of 5m or higher on 24/7 markets"; every timeframe from 5m up stays allowed. The check needs the asset class, so `validate_specs` takes it as an optional argument; the series route passes it, the stored-task path (specs already validated at submission) does not. The bench skips `relvol_tod` on crypto 1m with a printed note.

Known gap (final review I1): the guard uses the annualisation table, which is regular-session only (equity 1m = 390). Equity intraday datasets can carry extended hours (the API default is `sessions=all`), so equity 1m can reach about 960 slots a day and is allowed. This is accepted, bounded by C12.

## C12. `relvol_tod` n is at most 60

Final-review ruling (option b with a cheap bound, no sessions-aware guard): the `n` bound drops from 250 to 60 because the state is slots x n floats. Measured `encode_state` size per 4,096-bar chunk (same method for all rows, random volumes): crypto 1m n=20 0.67 MiB (refused); equity 1m all sessions (960 slots) n=20 0.43, n=60 1.27, n=250 5.27 (now unreachable); equity 1m regular hours (390 slots) n=60 0.52; crypto 5m (288 slots) n=60 0.38. The worst reachable case is equity 1m with extended hours at n=60: 1.27 MiB per chunk, about 375 MiB counted for 5 years (computed from 295 chunks, not run). Results stay correct whatever the size; only time and cache are lost. Cost if wrong: time-of-day lookbacks longer than 60 days are unavailable.

## C9. Benchmark

Apple M3 Pro, 18 GB, macOS 27.2.1, Economy, 2,600,000 synthetic 1m bars (636 chunks), commit af56dc6 (clean tree, after C10 and C12) for the default run, and 585a33b (engine tree identical to 9bd1663, a chart commit on top) for the rest; the `relvol_tod`, `phase2c` and `all25` rows were run before C10 (they include `relvol_tod` on crypto 1m, now refused) and their JSONs say `dirty` because the default result file was already modified when they ran.

| Run | Outputs | Cold | Warm read (20k bars) | +100 bars | Peak footprint (MiB) | Cache counted (cap 512 MiB) |
|---|---|---|---|---|---|---|
| Default (the 8 heaviest, unchanged) | 23 | 36.0 s | 0.38 s | 0.35 s | 972.5 MiB (earlier runs: 888, 630; 440 MiB at 2B) | 461.5 MiB |
| `relvol_tod` alone | 1 | 48.0 s | 2.4 s | 1.1 s | 738 MiB | 426.6 MiB |
| `relvol_tod, pv_flow, breakout` | 5 | 73.2 s | 3.1 s | 1.4 s | 897 MiB | 508.1 MiB |
| `--indicators all` (25, four requests) | 44 | 128.7 s | n/a (all chunks evicted) | 136.7 s | 1,324 MiB | 495 MiB |

Findings:
- **`relvol_tod` is the expensive one**, not `pv_flow` or `breakout`. Its state holds up to n volumes per slot as JSON hex floats, about 0.7 MiB per chunk at n = 20, so one column costs about 20 times an ordinary column in cache (427 MiB counted for one column against about 20 MiB), and it takes 48 s cold against about 36 s for eight indicators. Finding the first value of a never-valid output scans every chunk's state: 116 s for `relvol_tod`, paid by any request that asks for such an output.
- The default 8-indicator run does not change (cold 36.0 s against 35.7 s at 2B); its peak footprint varies between runs (440, 630, 888 and 972 MiB) and the cause was not investigated: the new ids are not computed there, but `_read`, `KernelInput` and `_relvol_values` changed since 2B. The default set stays the same eight, since none of the new indicators has more output columns than the least of them (`pv_flow` and `breakout` have 2, `relvol_tod` 1); by cache cost `relvol_tod` is the heaviest, so a `relvol_tod` stress is the separate `--indicators relvol_tod` run.
- With all 25 the Economy cache holds nothing (2,544 of 2,544 chunks stale after the cold run), so every request recomputes (about 130 s as a task). Correctness is unaffected.
- Not fixed in this task: compacting the `relvol_tod` state (a float array instead of JSON hex, or fewer slots kept) is a candidate follow-up if `relvol_tod` is wanted on 1m series over many years.

## Chart (tasks C1 and C2)

- **Statistics are a drawer tab, not a new screen.** The Evidence drawer gets a `tablist` (Evidence, Statistics) with roving tabindex and Left, Right, Home and End. The Evidence panel stays mounted (hidden) so the issue list keeps its scroll; the Statistics request is made only while its tab is shown and the drawer is open.
- **Window and keys.** `useStats` asks for the shown bars window's `[first ts, last ts]` under the dataset's sessions with the default lookback n = 20, keyed by the window's request key, range, size, sessions and n; stale answers are dropped, a key change aborts, `data.updated` for the dataset refetches (as `useIndicators`, minus its queued-task path, since `/analysis/stats` is inline).
- **Histogram.** Single series colour (`--q-series-3`), a dashed zero line when the range spans 0, and a table of edges (as percentages) and counts that is always present, in a secondary style; the SVG is an `img` with a summary label. When the engine returns a null histogram the panel says there are too few returns or no spread.
- **Wording.** "n breakouts; x reversed within N bars (evidence of past behaviour, not a forecast)", n = up + down counts of all breakouts, x = reversed up + down. The word "trap" appears nowhere. Held and reversed relative volumes are labelled "Relative volume, held / reversed" with `n/a` when null.
- **Volume by time.** Rendered as a table with times in "ET" (equities, ETFs) or "UTC" (crypto), matching the engine's slots; hidden entirely when the engine returns null (daily and longer).
- **Null numbers** are "n/a" in the key-number list. Returns are shown as percentages with two decimals; skew and kurtosis as plain numbers.
- **Markers.** Breakout markers sit on the candles (no pane); divergence markers on the flow line; direction is by shape and position, rise/fall tokens only add colour (task C1 rulings).
- **E2e.** The indicators spec adds `breakout` by keyboard, then moves to the Statistics tab with the arrow keys and checks the not-a-forecast wording and the histogram table. The spec's menu opens now assert the ring and the menu being visible first (an open right after a removal was occasionally lost).
- **Process note.** `useStats` was written before its tests, and the tests then passed on first run, so no red run was seen for it; the panel and drawer tests were red first.

## Deferred

- The app's indicator catalogue (REFERENCE and INDICATOR_IDS in `app/src/screens/AssetWorkspace`) is extended by the chart tasks; until then the UI lists 22.
- Early-close days are covered by construction (slots are computed in local time and absent slots just get no entry) but only DST is directly tested through `slot_keys`.
