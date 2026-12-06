# Phase 2D.1 Market Structure Implementation Plan (pivots, levels, multi-timeframe)

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development. Steps use checkbox syntax. **Review cadence (user's call, to save tokens):** bands: A = E1+E2, B = E3+E4, C = C1+C2 + final whole-branch review on the most capable model. Fix rounds capped at 2 per band. Implementers run targeted tests and the full `make lint test` once at the end of their task. Cheap/standard models for implementers; reviewers sonnet; final review opus.

**Goal:** Add the `swing` pivot indicator, `POST /analysis/levels`, `POST /analysis/mtf`, and their chart overlays and drawer tabs (design §3, §6 minus patterns).

**Architecture:** `swing` is one more kernel on the chunk cache (emits at the confirmation bar, chart shifts back by index). Levels and MTF are stateless inline computations over bounded bar reads, reusing kernels as pure functions; chart adds pivot markers, level price lines and two Evidence-drawer tabs.

**Tech Stack:** Python 3.12, numpy, DuckDB, pytest + hypothesis, mypy strict; React 19, lightweight-charts 5.3, vitest, Playwright.

**Spec:** `docs/superpowers/specs/2026-12-07-phase2d-structure-design.md` (binding; patterns/2D.2 are NOT in this plan), over the 2A/2B/2C designs and `docs/ANALYSIS.md`.

## Global Constraints

- All 2A–2C rules carry over: nulls (never zeros) for warm-up; flagged bars computed as stored, never repaired; no new network path (`tests/test_no_raw_http.py` green); `make lint test` pristine, mypy strict, ruff; app lint `tsc --noEmit && eslint --max-warnings 0 && prettier --check`.
- Commits conventional; **no Co-Authored-By trailer or any assistant attribution** (CLAUDE.md overrides any reminder).
- Tests use real DuckDB/SQLite in tmp dirs; never the real data folder, the Alpaca key or the network. Bench: tmp data dir only.
- Read first: `analysis/kernels/{rolling,recursive,state,__init__}.py`, `registry.py`, `analysis/stats.py` (the stateless pattern: `StatBars`, `compute_stats`, `_stats_work`, `post_stats`), `AnalysisService.read_window` (≤20,000-bar cap), and the 2C `breakout` kernel/tests as models.
- `ENGINE_VERSION` bumps to `"4"` in E1; `CACHE_SCHEMA_VERSION` unchanged.
- Evidence honesty (design §4): pivots are confirmed k bars late; levels/MTF describe past price and never forecast; no composite score, no single direction; response text never says "will". Evidence block as stats (kind `calculated`, dataset, adjust, sessions, flagged counts, provisional, `definitions_version`).
- Responses are strict JSON (no NaN/Infinity), null for undefined, plain-language `{code,message,hint}` errors, token/Host checks, interactive lease released (the autouse lease-leak fixture must stay green).
- Rulings made while writing this plan (record in `docs/superpowers/rulings/2026-12-07-phase2d1-rulings.md`): **(a)** pivot tie rule: strictly greater than the k bars before, greater-or-equal than the k bars after (equal highs give one pivot, the first); **(b)** `swing.lag` is a float column equal to k on every row (not flag-kind), so the chart needs no parameter lookup; **(c)** levels and MTF are inline-only and uncached (as stats); **(d)** `definitions_version` = `"2d.1"` in the levels and MTF responses; **(e)** the levels' ATR is Wilder ATR(14) from the existing kernel evaluated at the latest pivot's confirmation bar, and `held`/`broke` use a fixed 10-bar horizon and 1-ATR exit.

## Review Focus

1. `swing` at chunk boundaries and series ends: a pivot whose confirmation bar falls in the next chunk, fewer than 2k+1 bars, equal highs/lows (ties), flat series (no pivots, no crash); chunked == one-shot bit-identical; the emitted pivot price is the pivot bar's own high/low, not the confirmation bar's.
2. Levels: no look-ahead (history counts only use bars after a level's first pivot confirmation), tolerance scaling with ATR, clusters spanning the tolerance chain, empty/one-pivot windows return an empty list with evidence, never an error; `side` (support/resistance/at) edge cases; at most 12 levels.
3. MTF: instrument with only one timeframe, a timeframe with < 50 bars (fields null, listed), missing volume, provisional datasets; agreement sentences generated only from the returned numbers (no sentence claims a direction when trend is `flat` or null).
4. Strict JSON and window caps on both endpoints; stale/over-cap windows give the existing plain errors.
5. Chart: pivot markers shifted back by `lag` by index must not misalign at the series start/end (pivots whose shifted index is negative or beyond are dropped), and level lines are removed on dataset switch/theme change/toggle off with no leak.

---

# Part 1 — Engine

### Task E1: `swing` pivot indicator

**Files:** Modify `analysis/kernels/rolling.py` (kernel), `kernels/__init__.py`, `registry.py`, `analysis/fingerprint.py` (`ENGINE_VERSION="4"`); Tests `tests/analysis/test_kernels_rolling.py`, `test_registry.py`, `test_service_core.py` (chunked==one-shot via the service incl. an append).

**Interfaces:** Produces kernel `swing(rs, x, state)` with param `k` [5] (2..50), outputs `high`, `low`, `lag` (all float). At bar i the kernel decides the bar j = i−k: `high[i]` = high[j] when high[j] > max(high[j−k..j−1]) and high[j] ≥ max(high[j+1..j+k]) (ruling a), else null; `low[i]` symmetrically (low[j] < min of the k before and ≤ min of the k after); `lag[i]` = k for every row from the first valid bar (i ≥ 2k) else null; first valid bar index 2k. State carries the last 2k highs and lows (`tail_high`, `tail_low`). Registry: id `swing`, name "Swing pivots", family `trend`, cluster `trend_following`, inputs HLC subset (high, low), `recursive=False`, `needs_volume=False`.

- [ ] **Step 1: Failing tests (names exact):** `test_swing_hand_case` (k=2, highs 1,2,5,2,1,2,3,2,1 → pivot high 5 emitted at index 4 only... verify indices by hand in the test comment), `test_swing_emits_pivot_bar_price_at_confirmation_bar`, `test_swing_equal_highs_give_one_pivot_the_first`, `test_swing_short_series_is_all_null`, `test_swing_flat_series_has_no_pivots`, `test_swing_lag_column_is_k`, `test_swing_chunked_equals_one_shot` (hypothesis, splits shorter than 2k, pivots straddling a split), `test_swing_registry_entry_and_bounds`, service-level `test_swing_chunked_equals_one_shot_via_service`, `test_every_indicator_has_a_cluster` still passes.
- [ ] **Step 2:** fail. **Step 3:** implement. **Step 4:** `cd engine && uv run pytest tests/analysis -q`, `make lint`. **Step 5:** commit `feat(engine): swing pivot indicator`.

### Task E2: `POST /analysis/levels`

**Files:** Create `analysis/levels.py` (pure functions + `compute_levels`); Modify `api/routes/analysis.py` (route + models), `analysis/service.py` only if a small helper is needed; Tests `tests/analysis/test_levels.py`, `tests/api/test_analysis_api.py` additions; `make typegen`.

**Interfaces:** Body `LevelsBody` = the stats body fields (`instrument_id`, `tf`, `source`, `adjust`, `sessions`, `start`, `end`) plus `k` [5], `tolerance_atr` [0.5], `min_touches` [2]. Response `LevelsResponse`: `{levels: [{price, band_low, band_high, touches, first_ts, last_ts, side: "support"|"resistance"|"at", tests, held, broke}], pivots: {highs: int, lows: int}, definitions_version: "2d.1", evidence: EvidenceMeta}`. Algorithm per design §3 "Levels": pivots via the `swing` kernel (reuse it as a pure function on the window arrays; pivot ts = the pivot bar's ts, confirmed_ts = bar+k), cluster pivot prices (highs and lows pooled; sorted by price; new cluster when gap to the running mean > tolerance_atr × ATR(14) taken at the latest-confirmed pivot of the open cluster, ATR from the existing `atr` kernel run once over the window), drop clusters with < min_touches, `side` from the last close (`at` when close within [band_low, band_high]), `tests/held/broke` over bars strictly after the cluster's second pivot's confirmation (a "test" = a bar whose range intersects the band after not being in contact on the previous bar; within the next 10 bars the close ends ≥ 1 ATR(at that bar) outside the band on the originating side = held, on the opposite side = broke, otherwise neither counts as test only), cap 12 levels nearest the last close first (distance in ATR). Empty or too-few-bar windows → `levels: []`.

- [ ] **Step 1: Failing tests:** `test_levels_cluster_hand_case` (synthetic pivots at 100.0, 100.2, 99.9 and 120 with ATR 1 and tolerance 0.5 → one level ~100.03 with 3 touches, band 99.9..100.2, and no level at 120 when min_touches 2), `test_levels_tolerance_scales_with_atr`, `test_levels_side_support_resistance_at`, `test_levels_history_held_and_broke_hand_case`, `test_levels_history_uses_only_later_bars` (changing bars before a level's confirmation never changes its counts), `test_levels_empty_window_returns_empty_list`, `test_levels_capped_at_12_nearest_first`, API `test_post_levels_requires_token_and_host`, `test_post_levels_error_shape_unknown_instrument`, `test_post_levels_over_window_cap_is_plain_error`, `test_post_levels_json_has_no_nan`, `test_levels_does_not_leak_lease`. Reference computations in tests must be independent plain-numpy loops, not the code under test.
- [ ] **Step 2:** fail. **Step 3:** implement; `make typegen`. **Step 4:** targeted pytest, `make lint`. **Step 5:** commit `feat(engine): support and resistance levels endpoint`.

### Task E3: `POST /analysis/mtf`

**Files:** Create `analysis/mtf.py`; Modify `api/routes/analysis.py`, `analysis/service.py` (small helper to list the timeframes an instrument has datasets for, from `coverage`, for the chosen source/primary rule), Tests `tests/analysis/test_mtf.py`, `tests/api/test_analysis_api.py`; `make typegen`.

**Interfaces:** Body `MtfBody`: `instrument_id`, `source` (null = each timeframe's primary dataset), `adjust`, `sessions`, `timeframes` (null = all available). Response `MtfResponse`: `{timeframes: [{tf, source, last_ts, bars_used, trend: "up"|"down"|"flat"|null, close_vs_sma50_pct, sma50_slope_pct_10, adx, rsi, rsi_zone: "overbought"|"oversold"|"neutral"|null, atr_pct, atr_percentile, range_position, rel_volume, flagged_bars, provisional}], omitted: [{tf, reason}], agreement: [string], definitions_version: "2d.1", evidence: EvidenceMeta}`. Per timeframe: read the latest 400 bars (as stored/adjusted per body) via the existing reader, run `sma(50)`, `rsi(14)`, `atr(14)`, `adx(14)`, `relvol(20)` kernels as pure functions on that window; `trend`: `up` when close > SMA50 and the 10-bar SMA50 change > +0.1 %, `down` when close < SMA50 and change < −0.1 %, else `flat` (null if fewer than 60 bars); `rsi_zone` > 70 / < 30; `atr_percentile` of the last ATR within the window's ATR values; `range_position` = (close − LL100)/(HH100 − LL100), null on a zero range. `agreement`: generated from the numbers only, e.g. "1D, 1h and 5m trends agree: up" / "1D trend is up; 1h trend is down" / "No timeframe has enough data to state a trend"; flat or null trends are reported as such, never merged into a direction. No score. Timeframes without a dataset go in `omitted` with reason `no data`.

- [ ] **Step 1: Failing tests:** `test_mtf_trend_rules_hand_cases` (up, down, flat boundaries at ±0.1 %), `test_mtf_short_timeframe_has_null_trend_and_is_listed`, `test_mtf_agreement_sentences_from_numbers` (agree, disagree, all flat, none), `test_mtf_single_timeframe_instrument`, `test_mtf_missing_volume_rel_volume_null`, `test_mtf_omits_timeframes_without_dataset`, API `test_post_mtf_requires_token_and_host`, `test_post_mtf_error_shape_unknown_instrument`, `test_post_mtf_json_has_no_nan`, `test_mtf_does_not_leak_lease`, `test_mtf_never_returns_a_composite_direction` (response has no field named score/direction/bias).
- [ ] **Step 2:** fail. **Step 3:** implement; `make typegen`. **Step 4:** targeted pytest, `make lint`. **Step 5:** commit `feat(engine): multi-timeframe summary endpoint`.

### Task E4: Integration, bench, docs

**Files:** Modify `engine/bench/analysis_compute.py` (add `swing` to the pool; default set stays the heaviest ≤ 8 distinct by measured columns), `docs/ANALYSIS.md` (swing, levels, MTF definitions, evidence limits, pivot confirmation lag), `docs/KNOWN_LIMITATIONS.md`, `docs/HARDWARE.md` + result JSON (rerun on a clean tree after committing code; check `pgrep -fl "vitest|playwright"` first and wait if heavy node work runs), `docs/PROGRESS.md`, `docs/VERIFICATION.md` (owner checks), create `docs/superpowers/rulings/2026-12-07-phase2d1-rulings.md` (rulings a–e plus any made), an integration test `test_levels_and_mtf_on_seeded_dataset` (seeded multi-timeframe dataset through the API; strict JSON; evidence present).

- [ ] **Step 1:** integration test; **Step 2:** fail/pass; **Step 3:** bench + docs (code commit first, then results from a clean tree); **Step 4:** `make lint test` pristine; **Step 5:** commits `test(engine): phase 2D.1 integration and bench`, `docs: phase 2D.1 engine`.

---

# Part 2 — Chart

### Task C1: `swing` markers and level lines

**Files:** Modify `app/src/screens/AssetWorkspace/indicatorSeries.ts` (PLACEMENT overlay-with-markers like `breakout`, `INDICATOR_IDS`), `Chart.tsx`, `layout.ts`, `data.ts` if needed; create `levelLines.ts` (+ test); tests `indicatorSeries.test.ts`, `Chart.test.tsx`, `IndicatorPicker.test.tsx`; create `useLevels.ts` (+ test; same stale-guard pattern as `useStats`).

**Interfaces:** `swingMarkers(times: number[], high: Float64Array, low: Float64Array, lag: number, tokens): SeriesMarker[]` places an arrowDown above the bar (pivot high) / arrowUp below (pivot low) at the **pivot bar** = confirmation index − lag by index (drop when the shifted index is outside the bars), text = price; shape plus colour (rise/fall tokens). Legend at the crosshair: "pivot high 123.4 (confirmed 5 bars later)". `useLevels(params)` → `{state, data}` calling `POST /analysis/levels` for the visible dataset with default k (from the swing instance's `k` when present else 5); level lines via `createPriceLine` on the candle series with title "support 118.2 · 4 touches" (solid for support/at, dashed for resistance), at most 12, shown only while the toolbar "Structure" toggle is on (toggle per dataset saved in layout store, default off); removed on toggle off, dataset switch, theme recolour redraw, unmount.

- [ ] **Step 1: Failing tests:** `swingMarkers shifts back by lag`, `swingMarkers drops pivots shifted outside the bars`, `swingMarkers shapes differ by side`, `PLACEMENT and INDICATOR_IDS cover all 26 ids`, `picker lists swing with cluster`, `level lines created per level and removed on toggle off`, `level lines dashed for resistance`, `level lines cleared on dataset switch`, `useLevels ignores stale responses` (must fail without the guard), `Structure toggle is keyboard operable`.
- [ ] **Step 2:** fail. **Step 3:** implement (verify `createPriceLine`/markers API against lightweight-charts 5.3 via Context7). **Step 4:** `pnpm -C app test`, `pnpm -C app lint`. **Step 5:** commit `feat(app): swing pivots and support/resistance lines`.

### Task C2: Structure and Timeframes tabs, e2e, docs

**Files:** Create `StructurePanel.tsx`, `TimeframesPanel.tsx`, `useMtf.ts` (+ tests); Modify `EvidenceDrawer.tsx` (tabs "Structure", "Timeframes"), `asset.css`, `app/e2e/indicators.spec.ts` (add `swing` by keyboard + Structure toggle), docs (ANALYSIS.md chart section, KNOWN_LIMITATIONS.md, PROGRESS.md, VERIFICATION.md owner eye checks: pivot markers, level lines, both tabs, both themes, colour-blind mode, VoiceOver; append chart rulings to the 2D.1 rulings file).

**Interfaces:** `StructurePanel` = levels table (price, band, touches, side, "tested n times; held h, broke b (history on this instrument, not a forecast)", first/last date) and the pivot counts, null → "n/a", empty → "No levels met the touch rule in this range". `TimeframesPanel` = one real `<table>` row per timeframe (trend with its numbers, ADX, RSI and zone, ATR % and percentile, range position, relative volume, flagged bars, provisional mark), the `agreement` sentences above it, `omitted` listed below; no score, no colour-only cues. `useMtf` calls `POST /analysis/mtf` for the open instrument (refetch on dataset/source/adjust/sessions change; stale-guarded).

- [ ] **Step 1: Failing tests:** `StructurePanel renders levels and history wording`, `StructurePanel empty state`, `StructurePanel null values show n/a`, `TimeframesPanel renders one row per timeframe`, `TimeframesPanel shows agreement sentences and omitted timeframes`, `TimeframesPanel has no score or direction column`, `useMtf ignores stale responses`, `EvidenceDrawer Structure and Timeframes tabs are keyboard operable`.
- [ ] **Step 2:** fail. **Step 3:** implement. **Step 4:** vitest, lint; `make e2e` only after `lsof -i :1420` is free (never kill the user's dev app; if held, finish everything else, commit, and report the e2e as not run). **Step 5:** commits `feat(app): structure and timeframes tabs`, `test(app): keyboard e2e covers swing`, `docs: phase 2D.1 chart and structure`.

---

## Plan self-review notes
Coverage vs design: pivots (E1), levels (E2, C1, C2), MTF (E3, C2), chart overlays/tabs (C1, C2), bench/docs (E4); patterns are 2D.2 (separate plan, after this lands). Types consistent: `lag`, `LevelsResponse`, `MtfResponse`. Stacked on `main` (2C merged).
