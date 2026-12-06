# Phase 2B Indicator Catalogue Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans. Steps use checkbox (`- [ ]`) syntax. **Review cadence (user's call, to save tokens):** bands, not per task: A = E1+E2+E3, B = E4+E5+E6, C = C1+C2, D = C3 + final whole-branch review on the most capable model. Fix rounds capped at 2 per band. Implementers run targeted tests while working and the full `make lint test` once at the end of their task. Cheap/standard models for implementers; reviewers sonnet; final review opus.

**Goal:** Add the 13 remaining spec §7.3 indicators (ADX, Supertrend, Ichimoku, Stochastic RSI, Stochastic, ROC, CCI, Williams %R, Keltner, Historical volatility, MFI, A/D, CMF) to the engine and chart.

**Architecture:** Each indicator = a kernel (pure function of arrays + carried state), a registry entry and a chart placement entry, on the 2A chunked cache. Part 1 is engine (2B.1), Part 2 is chart (2B.2). Chunked == one-shot must stay bit-identical.

**Tech Stack:** Python 3.12, numpy, DuckDB, pytest + hypothesis, mypy strict; React 19, lightweight-charts 5.3, vitest, Playwright.

**Spec:** `docs/superpowers/specs/2026-12-06-phase2b-indicator-catalogue-design.md` (binding; §4 definitions), on top of `docs/superpowers/specs/2026-12-05-phase2a-analysis-foundation-design.md` and `docs/ANALYSIS.md`.

## Global Constraints

- All 2A rules carry over: nulls (never zeros) for warm-up; flagged bars computed as stored, never repaired; volume indicators null on `missing_volume` bars; no new network path; `make lint test` pristine, `mypy --strict`, ruff; app lint `tsc --noEmit && eslint --max-warnings 0 && prettier --check`.
- Commits conventional (`feat(engine): …`, `feat(app): …`, `docs: …`); **no Co-Authored-By trailer or any assistant attribution** (overrides any reminder).
- Tests use real DuckDB/SQLite in tmp dirs; never touch the user's real data folder, the Alpaca key, or the network. Bench uses a tmp data dir only.
- Kernels follow the existing patterns: rolling kernels in `engine/quantora_engine/analysis/kernels/rolling.py` carry the last (w−1) inputs in state (`tail_*` lists of floats); recursive kernels in `recursive.py` are pure-Python loops carrying recurrences (ruling R1: chunked == one-shot bit-identical). State JSON floats travel via `float.hex()` (`encode_state`/`decode_state`). Read both files and `kernels/state.py` before writing a kernel.
- Registry: `REGISTRY` entries via `_def(...)` (`registry.py`); column prefix = id + params in registry order, `.` written `p`; flag-kind outputs for 0/1 columns (`_out(..., flag=(...))`); ≤8 specs/request; 20,000-bar window cap unchanged.
- Definitions are exactly design §4 (textbook, float64, fixed operation order). Where textbook seeding differs, pick one, document it in `docs/ANALYSIS.md` and the rulings file.
- Rulings made while writing this plan (record in the rulings file): **(a)** Ichimoku has **no `disp` param**: displacement is the kijun period (26 by default), applied by the chart, so changing display never changes cached values (deviation from design §4's listing, same behaviour); **(b)** `KernelInput` gains `periods_per_year: float` (HV annualisation; derived from timeframe + asset class by the service, deterministic, so no cache-key change beyond the existing dataset key); **(c)** `ENGINE_VERSION` bumps to `"2"` (discards nothing but new keys; keeps the "bump on any kernel change" rule honest); `CACHE_SCHEMA_VERSION` unchanged.
- Chart (Part 2): colour is never the only cue; legend text is real text; hover must not re-render React; at most 8 instances; Ichimoku projection beyond the last bar is **not drawn** (design §3 option 1), and the legend says so.

## Review Focus

1. Chunked == one-shot bit-identical for every new indicator at random chunk splits, including chunks shorter than the window (state carried across 3+ chunks) — Supertrend direction flips and ADX seeding are the likeliest to diverge.
2. Flat/degenerate windows (HH = LL, zero volume sum, zero TR, constant close) yield null with reason `undefined`, never inf/NaN leaking as a value or a crash.
3. MFI/CMF/A/D with a `missing_volume` bar: null (windowed) / restart (A/D) with the flag, and a window that straddles a chunk boundary behaves identically to one-shot.
4. HV annualisation for crypto 1m, equity 30m regular vs all sessions, and 1D; evidence/notes state the factor used.
5. Ichimoku on a series shorter than 52 bars, and displaced points outside the visible bars, must not throw or misalign; saved selections containing the new ids still validate (`INDICATOR_IDS`).

---

# Part 1 — Engine (2B.1)

### Task E1: Foundations (cluster metadata, periods_per_year, version, ids)

**Files:** Modify `engine/quantora_engine/analysis/registry.py`, `analysis/kernels/state.py` (`KernelInput`), `analysis/service.py` (build `KernelInput`), `analysis/fingerprint.py` (`ENGINE_VERSION`), `engine/tests/analysis/test_registry.py`, `engine/tests/analysis/test_service_core.py`, `app/src/engine/openapi.json` + `schema.d.ts` (via `make typegen`), `app/src/screens/AssetWorkspace/layout.ts` (`INDICATOR_IDS`, comment only until ids land), `app/src/engine/indicators.test.ts` if types change.

**Interfaces:**
- Produces `IndicatorDef.cluster: Literal["trend_following","oscillator","volatility_band","volume_flow"]` (required; set for the nine 2A indicators: sma/ema/macd→trend_following, rsi→oscillator, bbands/atr→volatility_band, obv/vwap/relvol→volume_flow); `KernelInput.periods_per_year: float`; `periods_per_year(tf: str, asset_class: str) -> float` in a new `analysis/annualise.py` (crypto: `365 × bars_per_day(tf)` with 1m→1440, 5m→288, 15m→96, 30m→48, 1h→24, 4h→6, 1D→1, then 1W→52, 1M→12 as bars per year; equity/etf regular 390-min session: 1m→390, 5m→78, 15m→26, 30m→13, 1h→6.5→use 7 (derived 1h buckets: 30m×2 incl. a half bucket; document), 4h→2, `252 ×` those; 1D→252, 1W→52, 1M→12). The function returns bars per YEAR (so 1D crypto = 365, 1D equity = 252). Unknown tf/asset class → `ValueError`.

- [ ] **Step 1: Failing tests:** `test_every_indicator_has_a_cluster`, `test_periods_per_year_table` (crypto 1m=525600, crypto 1D=365, equity 30m=252*13=3276, equity 1D=252, 1W=52, 1M=12; unknown raises), `test_kernel_input_carries_periods_per_year`, API `test_indicators_endpoint_returns_cluster`.
- [ ] **Step 2:** fail. **Step 3:** implement; set `ENGINE_VERSION = "2"`; run `make typegen`; update any golden/key expectations that embed `ENGINE_VERSION`. **Step 4:** `cd engine && uv run pytest tests/analysis tests/api/test_analysis_api.py -q` and `make lint`. **Step 5:** commit `feat(engine): indicator clusters, annualisation and engine version 2`.

### Task E2: Rolling group A — stoch, willr, roc, cci

**Files:** Modify `analysis/kernels/rolling.py` (add a generic `_windows(arrays, state, n)` helper if it avoids duplication; keep `sma`/`bbands`/`relvol` behaviour byte-identical), `kernels/__init__.py`, `registry.py`; Test `engine/tests/analysis/test_kernels_rolling.py` (extend), golden CSVs via `engine/tools/make_golden.py` (extend, same independent-implementation approach it already uses), property tests.

**Interfaces:** Produces kernels `stoch`, `willr`, `roc`, `cci` with outputs and defaults per design §4: `stoch` [n=14,k=3,d=3] outputs `k`,`d` (raw %K over n, %K = SMA(k) of raw, %D = SMA(d) of %K; needs carried tails of high, low, close and of raw-%K and %K for the smoothing — total lookback n+k+d−3 bars); `willr` [n=14]; `roc` [n=12]; `cci` [n=20] (mean absolute deviation about the window mean, constant 0.015). Registry: stoch/willr/roc/cci family `momentum`, cluster `oscillator`, inputs HLC (roc: close), `recursive=False`; bounds `n` 2..1000 (k, d 1..1000 ints).

- [ ] **Step 1: Failing tests (names exact):** `test_stoch_matches_golden`, `test_stoch_flat_window_is_nan`, `test_willr_matches_golden`, `test_willr_flat_window_is_nan`, `test_roc_matches_hand_case` (closes 10,11,12 n=1.. use n=2: 100·(12/10−1)=20), `test_cci_matches_golden`, `test_cci_zero_deviation_is_nan`, `test_rolling_group_a_chunked_equals_one_shot` (hypothesis: random series, random split points incl. splits shorter than the window; `np.array_equal` with `equal_nan`), registry/prefix tests for the four ids.
- [ ] **Step 2:** fail. **Step 3:** implement kernels; goldens committed with provenance header as the existing ones. **Step 4:** `uv run pytest tests/analysis -q`, `make lint`. **Step 5:** commit `feat(engine): stochastic, williams %R, ROC and CCI indicators`.

### Task E3: Rolling group B — cmf, mfi, hv

**Files:** Modify `kernels/rolling.py`, `kernels/__init__.py`, `registry.py`, `service.py` (pass `periods_per_year`); Test `test_kernels_rolling.py`, goldens.

**Interfaces:** Produces `cmf` [n=20] (Σ CLV·volume / Σ volume; CLV = ((C−L)−(H−C))/(H−L), 0 when H = L), `mfi` [n=14] (typical price × volume raw money flow; positive/negative by typical-price change vs the previous bar; `100 − 100/(1+pos/neg)`; neg = 0 and pos > 0 → 100; both 0 → NaN), `hv` [n=20] (sample stdev ddof=1 of log returns over n returns × sqrt(`x.periods_per_year`) × 100; needs the previous close in state). Volume rule: output NaN while the window (n bars; for MFI n+1 bars incl. the prior one) contains any missing-volume bar (reason `missing_volume` via the existing null-count classification — verify how `null_counts` classifies volume indicators in `service.py` and extend the same mechanism). Registry: cmf/mfi `needs_volume=True`, family `volume`, cluster `volume_flow`; hv family `volatility`, cluster `volatility_band`, `needs_volume=False`.

- [ ] **Step 1: Failing tests:** `test_cmf_matches_golden`, `test_cmf_zero_volume_sum_is_nan`, `test_cmf_null_while_window_has_missing_volume`, `test_mfi_matches_golden`, `test_mfi_all_gains_is_100`, `test_mfi_null_while_window_has_missing_volume`, `test_hv_matches_golden` (fixed `periods_per_year`), `test_hv_constant_series_is_zero_not_nan` (stdev 0 → 0.0, defined), `test_hv_uses_service_periods_per_year` (service-level: crypto 1m vs equity 30m give different scaling), `test_window_straddling_chunk_boundary_matches_one_shot`, hypothesis chunked == one-shot.
- [ ] **Step 2–5:** fail, implement, run `uv run pytest tests/analysis -q` + `make lint`; commit `feat(engine): CMF, MFI and historical volatility indicators`.

**Review band A (E1–E3) ends here.**

### Task E4: Recursive group — adx, supertrend, keltner, ad

**Files:** Modify `kernels/recursive.py`, `kernels/__init__.py`, `registry.py`; Test `test_kernels_recursive.py`, goldens.

**Interfaces:** Produces `adx` [n=14] outputs `adx`,`plus_di`,`minus_di` (Wilder per design §4; ADX seeded by the mean of the first n DX values; first valid bar 2n−1; carried state: previous high/low/close, smoothed +DM/−DM/TR, DX seed accumulator and count, previous ADX); `supertrend` [n=10, mult=3.0 float 0.1..10] outputs `value`, `direction` (flag-kind, +1 up/−1 down stored as float; **note** `direction` is a signed flag: confirm how flag outputs are cast at read (OBV `restart` is cast to uint8 in `service.py` read path) and store `direction` as `float` kind instead if uint8 would lose −1 — pick `kind="float"` and say so in the rulings); state: ATR recurrence, previous final upper/lower, previous close, direction; `keltner` [ema=20, atr=10, mult=2.0] outputs `mid`,`upper`,`lower` (EMA seeded by SMA of the first `ema` closes; ATR Wilder seeded by the mean of the first `atr` true ranges, as the existing `atr` kernel); `ad` no params, outputs `value`,`restart` (flag), cumulative CLV×volume, restarts at 0 after a missing-volume bar exactly like `obv` (mirror its code path and flag semantics). Registry: adx/supertrend family `trend`, cluster `trend_following`, recursive; keltner `volatility`/`volatility_band`, recursive; ad `volume`/`volume_flow`, `needs_volume=True`, recursive.

- [ ] **Step 1: Failing tests:** `test_adx_matches_golden`, `test_adx_first_valid_bar_is_2n_minus_1`, `test_adx_flat_series_is_nan_not_inf`, `test_supertrend_matches_golden`, `test_supertrend_direction_flips_on_close_through_band` (hand case), `test_keltner_matches_golden`, `test_ad_matches_hand_case`, `test_ad_restarts_after_missing_volume_and_flags_it`, `test_recursive_group_chunked_equals_one_shot` (hypothesis, splits across the ADX seed window and across direction flips), registry/prefix tests (`supertrend_10_3p0`, `keltner_20_10_2p0`).
- [ ] **Step 2–5:** fail, implement, `uv run pytest tests/analysis -q`, `make lint`; commit `feat(engine): ADX, Supertrend, Keltner and accumulation/distribution`.

### Task E5: Composed — stochrsi, ichimoku

**Files:** Modify `kernels/recursive.py` and/or `rolling.py`, `kernels/__init__.py`, `registry.py`; Test kernels tests, goldens.

**Interfaces:** Produces `stochrsi` [rsi=14, stoch=14, k=3, d=3] outputs `k`,`d`: RSI via the existing Wilder recurrence (reuse the `rsi` kernel state), then rolling min/max over `stoch` RSI values, ×100, SMA(k), SMA(d); null when max = min; state = RSI recurrence + tails (stoch−1 RSI values, k−1 raw, d−1 %K). `ichimoku` [tenkan=9, kijun=26, senkou_b=52] outputs `tenkan`,`kijun`,`senkou_a`,`senkou_b`,`chikou` (unshifted; chikou = close); state = tails of high/low of length max(window)−1. Registry: stochrsi `momentum`/`oscillator`, recursive; ichimoku `trend`/`trend_following`, recursive=False, `inputs` HLC.

- [ ] **Step 1: Failing tests:** `test_stochrsi_matches_golden`, `test_stochrsi_flat_rsi_window_is_nan`, `test_ichimoku_matches_golden`, `test_ichimoku_short_series_first_valid_bars` (tenkan at 9, kijun/senkou_a at 26, senkou_b at 52, chikou at bar 1), `test_ichimoku_senkou_values_are_unshifted`, `test_composed_group_chunked_equals_one_shot`, prefix tests (`ichimoku_9_26_52`, `stochrsi_14_14_3_3`).
- [ ] **Step 2–5:** fail, implement, tests + lint; commit `feat(engine): stochastic RSI and Ichimoku indicators`.

### Task E6: Integration, bench and docs (2B.1 exit)

**Files:** Modify `engine/tests/analysis/test_service_*.py` (add a parametrised all-new-ids case), `engine/tests/api/test_analysis_api.py`, `engine/bench/analysis_compute.py` (extend to all 22 indicators in three requests of ≤8 specs), `docs/ANALYSIS.md` (definitions table, seeding choices, HV annualisation factor table, MFI/CMF null rule, Ichimoku unshifted rule, cluster field), `docs/KNOWN_LIMITATIONS.md`, `docs/HARDWARE.md` (re-run numbers), `docs/PROGRESS.md`, `docs/VERIFICATION.md`, new `docs/superpowers/rulings/2026-12-06-phase2b-engine-rulings.md` (rulings a–c above + bench result).

- [ ] **Step 1: Failing tests:** `test_all_new_indicators_serve_chunked_equals_one_shot_through_the_service` (seed a series spanning ≥3 chunks, request all 13 in two requests, compare against a one-shot direct kernel run), `test_invalidation_matrix_rows_for_new_ids` (append bars, prepend history, change adjust: recursive new ids recompute from first changed chunk, rolling ones per chunk — reuse the 2A invalidation test helpers), `test_api_lists_all_22_indicators_with_clusters`, `test_vwap_style_intraday_rules_unchanged`.
- [ ] **Step 2:** fail. **Step 3:** fix integration gaps only; extend bench; run `cd engine && uv run python bench/analysis_compute.py --profile economy --bars 2600000 --tf 1m` in the background (tmp dir; ~11 min class run; record real numbers; must stay under the Economy budget and the cache cap, else write a ruling and tune only via ruling + test). **Step 4:** docs; `make lint test` pristine. **Step 5:** commit `test(engine): all-indicator integration and bench` and `docs: phase 2B.1 indicator catalogue engine`.

**Review band B (E4–E6) ends Part 1. Part 2 starts only after it is clean.**

---

# Part 2 — Chart (2B.2)

Codebase facts (from 2A.2): `app/src/screens/AssetWorkspace/indicatorSeries.ts` holds `PLACEMENT` (per id: `kind` overlay|sub, outputs with style line|histogram), `seriesData`, `instanceLabel`, `IndicatorMisalignedError`; `Chart.tsx` owns series/panes/legend/`paneStretch`; picker in `IndicatorPicker.tsx` lists the registry grouped by family; `layout.ts` has `INDICATOR_IDS` + `sanitize`; `src/engine/schema.d.ts` is generated (`make typegen`) from the engine OpenAPI; colour tokens `series1..8` via `useChartColors`.

### Task C1: Placement, reference lines, ids

**Files:** Modify `indicatorSeries.ts`, `Chart.tsx`, `layout.ts` (`INDICATOR_IDS` + count test), `IndicatorPicker.tsx` (cluster shown in the item help text only), `asset.css`; Test `indicatorSeries.test.ts`, `Chart.test.tsx`, `layout.test.ts`, `IndicatorPicker.test.tsx`.

**Interfaces:** Produces `PLACEMENT` entries for all 22 ids; `REFERENCE_LINES: Record<string, {value:number; label:string}[]>` (stoch/stochrsi/mfi: 20, 80; willr: −20, −80; adx: 25; cci: −100, 100; roc: 0); overlays supertrend (`value` line; styled in C3), keltner (three lines like bbands), ichimoku (five lines; displacement in C2); sub-panes adx (3 lines), stochrsi, stoch (2 lines), roc, cci, willr, hv, mfi, ad (`restart` not drawn), cmf (histogram or line at 0 — line). `INDICATOR_IDS` includes the 13 new ids.

- [ ] **Step 1: Failing tests:** `placement_covers_all_registry_ids` (compares against `REFERENCE` list of 22 ids in the test, so a missing entry fails), `reference_lines_drawn_for_stoch_and_removed_with_the_pane`, `saved_layout_accepts_new_ids_and_rejects_unknown`, `picker_lists_new_indicators_by_family`, `needs_volume_new_indicators_show_no_volume_state_like_obv` (mfi/cmf/ad).
- [ ] **Step 2–5:** fail, implement, `pnpm -C app exec vitest run src/screens/AssetWorkspace`, `pnpm -C app lint`; commit `feat(app): placement and reference lines for the new indicators`.

### Task C2: Ichimoku displacement and cloud

**Files:** Create `app/src/screens/AssetWorkspace/cloudPrimitive.ts` (+ test); Modify `indicatorSeries.ts` (displacement helper), `Chart.tsx`; Test `indicatorSeries.test.ts`, `Chart.test.tsx`.

**Interfaces:** Produces `displaceByIndex(values: Float64Array, offset: number): Float64Array` (positive = forward in time: value at bar i appears at bar i+offset; points whose target index is ≥ length are dropped; negative = back, dropped below 0; NaN fills vacated slots); `class CloudPrimitive implements ISeriesPrimitive` with `setData(timesDisplay, spanA, spanB, upColor, downColor)` drawing a filled band between the two spans (tint by which span is higher per segment, alpha ~0.18 from series tokens), attached to the price-pane series; the Ichimoku legend line reads "Ichimoku (cloud shifted +26 bars; projection beyond the last bar not drawn)". Displacement `D` = the kijun period of that instance.

- [ ] **Step 1: Failing tests:** `displaceByIndex_forward_drops_points_past_the_last_bar`, `displaceByIndex_back_drops_before_first_bar`, `ichimoku_series_use_displacement_equal_to_kijun`, `cloud_primitive_draws_one_segment_per_adjacent_valid_pair_and_tints_by_higher_span`, `cloud_removed_when_ichimoku_removed_no_primitive_leak`, `ichimoku_on_series_shorter_than_52_bars_draws_what_is_valid_without_error`, `legend_states_projection_not_drawn`.
- [ ] **Step 2–5:** fail, implement (check lightweight-charts v5 primitive API via Context7), tests + lint; commit `feat(app): Ichimoku displacement and cloud`.

**Review band C (C1–C2) ends here.**

### Task C3: Supertrend styling, e2e, docs

**Files:** Modify `Chart.tsx`/`indicatorSeries.ts` (Supertrend), `app/e2e/indicators.spec.ts`, `docs/ANALYSIS.md` (chart section), `docs/KNOWN_LIMITATIONS.md`, `docs/PROGRESS.md`, `docs/VERIFICATION.md`, new `docs/superpowers/rulings/2026-12-06-phase2b-chart-rulings.md`; Test `Chart.test.tsx`.

**Interfaces:** Supertrend `value` line is split by `direction`: up segments use the rise token, down segments the fall token **and** are dashed (shape cue, not colour only); the legend appends "up"/"down" text for the bar under the crosshair.

- [ ] **Step 1: Failing tests:** `supertrend_down_segments_are_dashed_and_fall_coloured`, `supertrend_legend_names_direction_in_text`; e2e: extend `indicators.spec.ts` keyboard-only flow to add Ichimoku and assert its legend text includes "projection beyond the last bar not drawn" and that removing it leaves the legend without it (use the `arrowTo` helper; never `locator.focus()`).
- [ ] **Step 2:** fail. **Step 3:** implement. **Step 4:** run the e2e (confirm no `pnpm dev`/port 1420 holder first; if the user's dev app holds it, stop and report — never kill it); docs; `make lint test` pristine. **Step 5:** commit `feat(app): Supertrend direction styling`, `test(app): keyboard e2e covers Ichimoku`, `docs: phase 2B chart indicators`.

**Final whole-branch review (most capable model) follows, with one fix wave and one scoped re-review. Do not merge or push.**
