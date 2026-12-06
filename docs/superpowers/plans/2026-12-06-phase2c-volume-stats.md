# Phase 2C Volume Analysis and Statistics Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development. Steps use checkbox syntax. **Review cadence (user's call, to save tokens):** bands, not per task: A = E1+E2, B = E3+E4, C = C1+C2 + final whole-branch review on the most capable model. Fix rounds capped at 2 per band. Implementers run targeted tests while working and the full `make lint test` once at the end of their task. Cheap/standard models for implementers; reviewers sonnet; final review opus.

**Goal:** Add `relvol_tod`, `pv_flow`, `breakout` indicators and a `/analysis/stats` endpoint with a Statistics tab, per the 2C design.

**Architecture:** Three kernels on the 2A/2B chunked cache (per-slot rolling state for `relvol_tod`); stats are a stateless single-pass computation over one bounded bar read; chart gets placement, breakout markers and an Evidence-drawer Statistics tab.

**Tech Stack:** Python 3.12, numpy, DuckDB, pytest + hypothesis, mypy strict; React 19, lightweight-charts 5.3, vitest.

**Spec:** `docs/superpowers/specs/2026-12-06-phase2c-volume-stats-design.md` (binding), over `2026-12-05-phase2a-analysis-foundation-design.md`, `2026-12-06-phase2b-indicator-catalogue-design.md` and `docs/ANALYSIS.md`.

## Global Constraints

- All 2A/2B rules carry over: nulls (never zeros) for warm-up; flagged bars computed as stored, never repaired; volume indicators null on `missing_volume` bars and those bars never enter a window; no new network path (`tests/test_no_raw_http.py` stays green); `make lint test` pristine, `mypy --strict`, ruff; app lint `tsc --noEmit && eslint --max-warnings 0 && prettier --check`.
- Commits conventional; **no Co-Authored-By trailer or any assistant attribution** (CLAUDE.md overrides any reminder).
- Tests use real DuckDB/SQLite in tmp dirs; never the user's real data folder, the Alpaca key or the network.
- Kernel patterns: read `analysis/kernels/{rolling,recursive,state,__init__}.py` and `registry.py` first. Rolling kernels carry `tail_*` lists; state JSON floats via `float.hex()`; chunked == one-shot bit-identical. Registry via `_def(...)`; flag-kind outputs via `_out(..., flag=(...))`; column prefix = id + params in registry order.
- `ENGINE_VERSION` bumps to `"3"` in E1 (any kernel change); `CACHE_SCHEMA_VERSION` unchanged.
- Evidence honesty (spec §7.4/§7.5): no labels such as "bull trap"; notes state that OHLCV cannot show order-book or participant intent, and repeat the dataset's `volume_scope`. The UI says "reversed within n bars", never "failed" as a prediction.
- Rulings made while writing this plan (record in `docs/superpowers/rulings/2026-12-06-phase2c-rulings.md`): **(a)** `/analysis/stats` is inline-only: it reads at most the 20,000-bar window cap (same `check_window` rule as series, over-cap → the existing plain-language error), so it needs no lease escalation or task path (design said "same policy"; at ≤20k bars an interactive lease is bounded). **(b)** `KernelInput` gains `slot: NDArray[np.int64]`: the bar's time-of-day slot (minutes since 00:00 in exchange time for equities, UTC for crypto; DST handled because it is computed in the local zone). **(c)** `pv_flow.div` and `breakout.dir` are float flag-kind columns (+1/−1/0), as `supertrend.direction`.

## Review Focus

1. `relvol_tod` across chunk boundaries and sessions: per-slot history identical chunked vs one-shot; DST change days and early-close days (30m slots absent after close) must not misalign or crash.
2. Missing-volume bars: never enter `relvol_tod` slot history, `pv_flow` sums or the `breakout` relative-volume mean; null reason `missing_volume` and nulls never become zeros.
3. Flat/degenerate input: zero volume sum (`pv_flow` null), zero mean (`relvol_tod`, `breakout`), a series shorter than the window, stats on <3 returns or a constant series (skew/kurtosis null, not NaN/inf in JSON).
4. Breakout definition edge: equality with the prior high is not a breakout; the current bar is excluded from its own window; first n bars are null.
5. Stats JSON must be strict JSON (no NaN/Infinity), and stats numbers must equal an independent recomputation.

---

# Part 1 — Engine

### Task E1: `relvol_tod` and the slot key

**Files:** Modify `analysis/kernels/state.py` (`KernelInput.slot`, `slot_keys(ts_ms, asset_class)` beside `anchor_keys`), `analysis/service.py` (`_read` fills `slot`), `analysis/kernels/rolling.py` (kernel), `kernels/__init__.py`, `registry.py`, `analysis/fingerprint.py` (`ENGINE_VERSION="3"`); Tests `tests/analysis/test_kernels_rolling.py`, `test_registry.py`, `test_service_core.py`.

**Interfaces:**
- Produces `slot_keys(ts_ms: NDArray[np.int64], asset_class: str) -> NDArray[np.int64]` (minute of day, 0..1439, in America/New_York for equity/etf, UTC for crypto); kernel `relvol_tod(rs, x, state)` with param `n` [20] (2..250), output `value`; state `{"slots": {"<slot>": [last n non-missing volumes, hex floats]}}`; value = volume / mean of that slot's previous n volumes (current bar excluded), null until the slot has n earlier volumes or on a missing-volume bar or mean 0. Registry: id `relvol_tod`, name "Relative volume (time of day)", family `volume`, cluster `volume_flow`, inputs `("volume",)`, `needs_volume=True`, `intraday_only=True`, `recursive=False`.

- [ ] **Step 1: Failing tests:** `test_slot_keys_equity_uses_new_york_time` (a UTC ts in summer and winter map to the same slot 570 for 09:30 ET), `test_slot_keys_crypto_is_utc_minute`, `test_relvol_tod_hand_case` (n=2, 1m bars at the same slot over 3 days with volumes 10,20,30 → third day value 30/15=2.0; other slots null), `test_relvol_tod_skips_missing_volume_bars`, `test_relvol_tod_zero_mean_is_nan`, `test_relvol_tod_chunked_equals_one_shot` (hypothesis, random splits incl. mid-day), `test_relvol_tod_rejected_on_daily` (validation error as `vwap`), `test_every_indicator_has_a_cluster` still passes.
- [ ] **Step 2:** fail. **Step 3:** implement. **Step 4:** `cd engine && uv run pytest tests/analysis -q`, `make lint`. **Step 5:** commit `feat(engine): time-of-day relative volume`.

### Task E2: `pv_flow` and `breakout`

**Files:** Modify `analysis/kernels/rolling.py`, `kernels/__init__.py`, `registry.py`; Tests `test_kernels_rolling.py`, `test_registry.py`, goldens not required (hand-checkable definitions; use an independent numpy loop reference inside the tests).

**Interfaces:** Produces `pv_flow` [n=20] outputs `flow`, `div` (flag-kind float): per bar signed volume = sign(close − previous close) × volume (0 when equal; missing-volume bar → null for the bar and the bar contributes nothing; window = the n most recent non-missing bars' signed volume and volume); `flow` = Σ signed / Σ volume over the window (null while fewer than n valid bars or Σ volume = 0); `div` = +1 when the close change over those n bars is > 0 and `flow` ≤ 0, −1 when < 0 and `flow` ≥ 0, else 0 (null where `flow` is null). `breakout` [n=20, rv=20] outputs `value`, `dir` (flag-kind float): `dir` = +1 when close > max(high of previous n bars), −1 when close < min(low of previous n bars), else 0; `value` = volume / mean of the previous `rv` non-missing volumes (as `relvol`) on bars where `dir` ≠ 0, null elsewhere; `dir` null for the first n bars. State: carried tails sized max(n, rv)+1. Registry: both family `volume`, cluster `volume_flow`, `needs_volume=True`; params `n` 2..1000 (and `rv` 2..1000 for breakout).

- [ ] **Step 1: Failing tests:** `test_pv_flow_hand_case` (closes 10,11,10,12 with volumes 100,200,100,300, n=3 → signed 200,−100,300 over the last 3 → flow 400/600), `test_pv_flow_divergence_flags` (price up over window with negative flow → +1; price down with positive flow → −1), `test_pv_flow_missing_volume_not_in_window`, `test_pv_flow_zero_volume_sum_is_nan`, `test_breakout_up_down_and_equality` (close equal to prior high is not a breakout), `test_breakout_first_n_bars_null`, `test_breakout_value_is_relative_volume_only_on_breakouts`, `test_breakout_current_bar_excluded_from_window`, `test_pv_flow_and_breakout_chunked_equals_one_shot` (hypothesis, splits shorter than the windows), registry/prefix tests, flag-kind column test.
- [ ] **Step 2:** fail. **Step 3:** implement. **Step 4:** targeted pytest + `make lint`. **Step 5:** commit `feat(engine): volume-price flow and breakout participation`.

### Task E3: `/analysis/stats`

**Files:** Create `analysis/stats.py` (pure functions + `compute_stats(...)`), `api/routes/analysis.py` (add route and models), Test `tests/analysis/test_stats.py`, `tests/api/test_analysis_api.py` additions; regenerate typegen (`make typegen`).

**Interfaces:**
- Produces `POST /analysis/stats` with body `StatsBody` = the series body fields (`instrument`, `tf`, `source`, `adjust`, `sessions`, `start`, `end`) plus `n` (breakout lookback, default 20, 2..1000), returning JSON `StatsResponse`: `{returns: {count, mean, stdev, skew, excess_kurtosis, quantiles: {"0.01":…,"0.05":…,"0.25":…,"0.5":…,"0.75":…,"0.95":…,"0.99":…}, histogram: {edges: float[21], counts: int[20]}, var95, es95}, volume_by_time: [{slot: int, mean_rel_volume: float, bars: int}] | null (null on daily and above), breakouts: {count_up, count_down, reversed_up, reversed_down, median_rel_volume_reversed: float|null, median_rel_volume_held: float|null}, evidence: EvidenceMeta (kind calculated, volume_scope, adjust, sessions, notes)}`.
- Definitions: log returns of consecutive stored bars of the chosen dataset (flagged bars included as stored, counted in evidence); skew and excess kurtosis from central moments (population, documented); quantiles by linear interpolation (numpy `quantile` default, documented); histogram: 20 equal-width bins between the 0.5 and 99.5 percentile, values outside counted in the first/last bin; `var95` = −q(0.05), `es95` = −mean of returns ≤ q(0.05) (historical, positive numbers are losses); `volume_by_time`: per slot, mean of volume/(mean volume of that slot over the whole range) i.e. mean relative volume by slot, missing-volume bars excluded; breakouts use the E2 definition with `n`; a breakout "reversed" when within the next n bars the close returns inside the prior range (up: close ≤ the prior window's high; down: ≥ its low); only breakouts with a full n bars after them are classed, the rest are counted in neither. Null (not NaN) for any undefined number (fewer than 3 returns, constant series, empty groups). The route serialises with strict JSON (reject NaN).
- Uses the existing bar reader and window cap (`check_window`), interactive lease, error shape `{code,message,hint}`, token/Host checks. Not cached.

- [ ] **Step 1: Failing tests:** `test_stats_moments_match_independent_computation` (compute mean/stdev/skew/kurtosis/quantiles/VaR/ES with plain numpy loops in the test on a seeded series), `test_stats_histogram_edges_and_counts_sum`, `test_stats_constant_series_has_null_skew_and_kurtosis`, `test_stats_too_few_returns_all_null`, `test_stats_breakout_reversal_classification` (hand series), `test_stats_volume_by_time_null_on_daily`, `test_stats_missing_volume_excluded`, API `test_post_stats_requires_token_and_host`, `test_post_stats_error_shape_unknown_instrument`, `test_post_stats_over_window_cap_is_plain_error`, `test_post_stats_json_has_no_nan` (parse with `parse_constant` that raises), `test_stats_does_not_leak_lease`.
- [ ] **Step 2:** fail. **Step 3:** implement; `make typegen`. **Step 4:** pytest targeted, `make lint`. **Step 5:** commit `feat(engine): return and volume statistics endpoint`.

### Task E4: Integration, bench, docs

**Files:** Modify `tests/analysis/test_service_core.py` (all 3 new ids chunked==one-shot through the service on a seeded dataset incl. a missing-volume bar), `engine/bench/analysis_compute.py` (the three ids join the pool; default stays the heaviest distinct set — pick by measured column cost, keep ≤ 8), `docs/ANALYSIS.md` (definitions table, null rules, stats definitions), `docs/KNOWN_LIMITATIONS.md`, `docs/DATA.md` (volume scope per statistic), `docs/HARDWARE.md` + `engine/bench/results/*.json` (rerun on a clean tree, tmp data dir, ~1–2 min: `cd engine && uv run python bench/analysis_compute.py --profile economy`), `docs/PROGRESS.md`, `docs/VERIFICATION.md` (owner checks), `docs/superpowers/rulings/2026-12-06-phase2c-rulings.md` (create; the three rulings above plus any made).

- [ ] **Step 1:** integration test `test_phase2c_indicators_chunked_equals_one_shot_via_service`; **Step 2:** fail/pass as appropriate; **Step 3:** bench + docs; **Step 4:** `make lint test` pristine; **Step 5:** commit `test(engine): phase 2C integration and bench` and `docs: phase 2C engine` (code first, then the bench-result commit from a clean tree).

---

# Part 2 — Chart

### Task C1: Placement, reference lines, breakout markers

**Files:** Modify `app/src/screens/AssetWorkspace/indicatorSeries.ts` (PLACEMENT, REFERENCE_LINES, `INDICATOR_IDS`, marker builder), `Chart.tsx` (markers), `app/src/screens/AssetWorkspace/layout.ts` (ids), tests `indicatorSeries.test.ts`, `Chart.test.tsx`, `IndicatorPicker.test.tsx`; regenerated typegen already from E3.

**Interfaces:** `relvol_tod` and `pv_flow` sub-panes; reference lines `relvol_tod` 1.0 ("normal"), `pv_flow` 0; `pv_flow.div` not drawn as a line but drawn as small markers in the pane (up arrow for +1, down for −1, with legend text "price rising, volume not backing it" / "price falling, volume not backing it"). `breakout` has no pane: `breakoutMarkers(times, dir, value, tokens): SeriesMarker[]` on the candle series (arrowUp below bar for +1 in the rise token, arrowDown above bar for −1 in the fall token, text e.g. "2.3×" relative volume, shape differs by direction so colour is not the only cue); markers removed on indicator removal, theme recolour, dataset switch; legend shows "breakout up/down, relative volume 2.3×" at the crosshair bar.

- [ ] **Step 1: Failing tests:** `placement covers all 25 ids`, `reference lines for relvol_tod and pv_flow`, `breakoutMarkers shapes and positions`, `breakoutMarkers skip null dir and zero dir`, `breakout markers cleared on removal`, `picker lists the three new indicators with cluster`, `saved selection with new ids validates`.
- [ ] **Step 2:** fail. **Step 3:** implement (mind the lightweight-charts 5.3 markers API: verify via Context7 before use; markers via `createSeriesMarkers`). **Step 4:** `pnpm -C app test -- AssetWorkspace`, `pnpm -C app lint`. **Step 5:** commit `feat(app): placement and markers for the volume indicators`.

### Task C2: Statistics tab, e2e, docs

**Files:** Create `app/src/screens/AssetWorkspace/StatsPanel.tsx` + test, `useStats.ts` (+ test; same key-guard pattern as `useIndicators`); Modify `EvidenceDrawer.tsx` (tab "Statistics"), `asset.css`, `app/e2e/indicators.spec.ts` (add `breakout` by keyboard, assert legend text), docs (`ANALYSIS.md` chart section, `KNOWN_LIMITATIONS.md`, `PROGRESS.md`, `VERIFICATION.md`, rulings).

**Interfaces:** `useStats(params): {state: "idle"|"loading"|"ready"|"error", data?: StatsResponse, error?}` calls `POST /analysis/stats` for the visible dataset and range (refetch on dataset/range change; stale responses ignored). `StatsPanel`: histogram as SVG bars with a text table alternative (`<table>` with edges and counts, visually secondary but present), key numbers (mean, stdev, skew, excess kurtosis, VaR/ES 95%) as a definition list, volume-by-time as a small table (intraday only), breakout block with the wording "n breakouts; x reversed within N bars (evidence of past behaviour, not a forecast)", and the evidence notes (volume scope, OHLCV limits). Null → "n/a". No new colour tokens beyond existing series tokens; colour is never the only cue.

- [ ] **Step 1: Failing tests:** `StatsPanel renders numbers and the text table`, `StatsPanel shows n/a for null values`, `StatsPanel hides time-of-day on daily`, `StatsPanel states reversed breakouts are not a forecast`, `useStats ignores stale responses`, `useStats refetches on range change`, `EvidenceDrawer Statistics tab is keyboard operable`.
- [ ] **Step 2:** fail. **Step 3:** implement. **Step 4:** vitest, `pnpm -C app lint`; run `make e2e` only after `lsof -i :1420` is free (never kill the user's dev app: if held, finish everything else, commit, and report the e2e as not run). **Step 5:** commits `feat(app): statistics tab`, `test(app): keyboard e2e covers breakout`, `docs: phase 2C chart and statistics`.

---

## Plan self-review notes
Spec coverage: relvol_tod (E1), divergence/pv_flow (E2), breakout participation and past-breakout history (E2, E3), return distributions (E3), time-of-day profile (E3, C2), chart placement/markers (C1), Statistics tab (C2), bench/docs (E4). Types consistent: `slot`, `dir`, `div`, `StatsResponse`. Plan is stacked after the merged 2B on `main`.
