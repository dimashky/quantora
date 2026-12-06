# Phase 2A.2 Chart Indicators Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans. Steps use checkbox (`- [ ]`) syntax. **Review cadence for this plan (user's call, to save tokens):** review in bands, not per task: A = T1+T2+T3, B = T4, C = T5+T6, D = T7+T8, then one final whole-branch review. Fix rounds capped at 2 per band. Implementers run targeted tests while working and the full `make lint test` once at the end of their task.

**Goal:** Show the nine 2A.1 indicators on the asset chart: picker, overlays, sub-panes, legend, visible states, Evidence section.

**Architecture:** A `fetchIndicators` client (Arrow IPC, worker decode, same display-timezone shift as bars) feeds a `useIndicators` hook keyed on the bars window. Chart.tsx gains line series (overlays on pane 0) and one sub-pane per sub-pane indicator instance. Selections persist per instrument in the layout store.

**Tech Stack:** React 19, TypeScript strict, TanStack Query 5, lightweight-charts 5.3.0 (panes), apache-arrow 21, vitest + jsdom, Playwright (one keyboard spec).

**Spec:** `docs/superpowers/specs/2026-12-05-phase2a-analysis-foundation-design.md` §11 (binding) and `docs/ANALYSIS.md` (engine contract). Engine routes and generated types already exist (`app/src/engine/schema.d.ts`: `post_series_analysis_series_post`, `list_indicators_analysis_indicators_get`, `SeriesBody`, `Spec`, `IndicatorDef`, `TaskStarted`).

## Global Constraints

- No new network path; only the existing engine client. Token only in the `Authorization` header, never in a URL.
- `app/` lint is `tsc --noEmit && eslint . --max-warnings 0 && prettier --check .`, strict TS with `noUncheckedIndexedAccess` and `exactOptionalPropertyTypes`. `make lint test` pristine, no warnings.
- Commits: conventional (`feat(app): …`, `fix(engine): …`); **no Co-Authored-By trailer, no assistant attribution** (overrides any default reminder).
- Never run against the user's real data folder; e2e uses the harness data (`make e2e`, `.dev-data`). Never touch Alpaca keys.
- Engine contract: ≤8 specs per request; duplicate id+params is a 422; window ≤ 20,000 bars (`WINDOW_CAP` in `window.ts`); request `adjust:"split"` and the `sessions` actually used for the bars (`current.sessions`, may be `regular` after `bars.rth_only`); `start`/`end` are UTC epoch ms from `win.ts`, never `tsDisplay`.
- Result columns are `<prefix>.<output>` plus `ts` and `flags`. Prefix = id + `_` + params in registry order, `.` written `p` (ints print plain, floats like `2.0` become `2p0`): `sma_50.value`, `bbands_20_2p0.upper`, `macd_12_26_9.hist`, `obv.restart`. Map columns via the evidence `indicators[].key`/params, not by guessing.
- Nulls (warm-up, missing volume) are gaps: whitespace points `{time}`; **never zero-filled**. `restart` is a uint8 flag column.
- Evidence is JSON in Arrow schema metadata key `quantora.evidence`; headers `X-Provisional`, `X-Source`, `X-Volume-Scope`, `X-Adjust`, `X-Evidence-Kind`. A 202 body is `{task_id}`; the client types it as `ArrayBuffer`, so discriminate at runtime (`instanceof ArrayBuffer`, else object with `task_id`) or capture the `Response` through a `createApi` fetch wrapper as `fetchBars` does.
- Colour is never the only cue; amber is reserved for evidence/attention; legend and state messages are real text (not inside `aria-hidden`). Hover must not re-render React (write DOM text directly as `paintLegend` does).
- localStorage rule (`layout.ts` header): only numbers/booleans/validated plain data from the layout store; the new indicators field is validated on every load (≤8 entries, ids in the known set, finite params, no duplicate id+params).
- Smoothness budget: 60 fps, no main-thread task over 50 ms; at most 8 indicator instances on screen.
- Out of scope: ⌘K indicator commands (deferred follow-up), 2B+ indicators, engine changes other than T1.

## Review Focus

1. A stale response must never paint on a newer window/instrument/tf/sessions (key-guard + abort), including a `202` that finishes after the user switched asset.
2. Indicator points must line up with candles after prepend/append merges and display-timezone shifts (align by UTC `ts`, assert equal counts, fall back to a visible error rather than misalign).
3. Warm-up and missing-volume nulls render as gaps, not zeros; volume indicators on a range without volume show "No volume for this range", not a flat line.
4. A corrupt/oversized saved layout (9 entries, unknown id, NaN param, duplicates, wrong types) falls back to defaults without throwing.
5. Removing the last sub-pane indicator (or the theme/colour-blind switch) leaves no orphan panes/series and re-colours the rest.

## Codebase facts (verified, for implementers)

- `app/src/engine/bars.ts`: `fetchBars(args, display, deps)`, `createWorkerDecoder`, `BarsDeps`, header parse via a `createApi` fetch wrapper capturing `response.headers`. `bars.decode.ts`: `decodeBars`, `serveDecode(port)`, `shiftToZone`, flag constants; `bars.worker.ts` is `serveDecode(self)`.
- `queries.ts`: `queryKeys` (no `analysis` key yet), `isBarQueryFor`. `events.ts`: `applyEvent` switch (no `analysis.updated` case), `onDataUpdated` listener pattern at ~L433; `data.updated` re-read pattern in `data.ts` `useBarWindow`.
- `screens/AssetWorkspace/`: `index.tsx` (window `shown`, `current.sessions`, `display`, `zone`, `key = requestKey(...)`), `Chart.tsx` (two panes: price index 0, volume index 1; `panes()` stretch effect ~L405; legend `aria-hidden` ~L541; colours via `useChartColors`), `Toolbar.tsx` (slot before `q-toolbar-fill`), `EvidenceDrawer.tsx` (`Section`, `Fact`, sections list ~L162-178), `layout.ts` (`Layout`, `sanitize`, `LAYOUT_KEY`, zustand persist version 1), `window.ts` (`lowerBound`, `WINDOW_CAP`).
- Tokens: `design/tokens.ts` (`ColorTokens`, `tokens.dark/daylight`, `cbSafe`, `resolveColors`), `design/theme.css` (every token needs a `--q-*` var with identical hex; `contrast.test.ts` enforces), `shared/chartColors.ts` `TOKENS` array (add new tokens or `useChartColors` won't return them).
- Test mocks to extend: `Chart.test.tsx` (lightweight-charts mock exports only candlestick/histogram, `panes()` returns exactly two; `useChartColors` mock lists 17 tokens), `AssetWorkspace.test.tsx` `engineAnswers` default-rejects unknown paths (add `/analysis/indicators` and `/analysis/series`).

---

### Task 1: Close the parked 2A.1 engine items

**Files:** Modify `engine/quantora_engine/analysis/service.py` (execute), `engine/quantora_engine/api/routes/analysis.py`, `docs/RESOURCE_MANAGEMENT.md:44`; Test `engine/tests/analysis/test_service_core.py`, `engine/tests/api/test_analysis_api.py`.

**Interfaces:** Consumes `AnalysisService.execute(plan, max_chunks=...)`, `submit_compute`, queue `active(COMPUTE_TASK)`. Produces: same signatures, corrected behaviour.

- [ ] **Step 1: Failing tests** (names exact): `test_execute_refines_rolling_keys_before_budget_stop` (evict 2 middle chunks of an `sma` series, `execute(max_chunks=2)` ends with `stale_chunks == 0`), `test_over_ceiling_repeat_returns_active_task_without_inline_work` (start a compute task for a large request, repeat the POST: same `task_id`, `execute` not called inline).
- [ ] **Step 2:** run, see both fail.
- [ ] **Step 3:** In `execute`, run the rolling-key refinement before the `done >= max_chunks` break (`service.py` ~L252). In `post_series`, before inline work for an over-ceiling plan, look up an active `compute_analysis` task with identical params and return its id (resuming if paused) — reuse the match used in `submit_compute`.
- [ ] **Step 4:** Fix the RESOURCE_MANAGEMENT.md sentence: above the ceiling the route first computes up to the ceiling inline, then answers 202 only if chunks remain stale.
- [ ] **Step 5:** `cd engine && uv run pytest tests/analysis tests/api/test_analysis_api.py -q` green; commit `fix(engine): finish bounded inline compute and reuse active analysis task`.

### Task 2: Indicator line colour tokens

**Files:** Modify `app/src/design/tokens.ts`, `app/src/design/theme.css`, `app/src/shared/chartColors.ts`, `app/src/screens/AssetWorkspace/Chart.test.tsx` (mock token list); Test `app/src/design/contrast.test.ts`.

**Interfaces:** Produces `ColorTokens.series1…series8: string` in both themes; `TOKENS` includes them; CSS vars `--q-series-1…8`.

- [ ] **Step 1: Failing tests** in `contrast.test.ts`: `every series colour is at least 3:1 on the chart surfaces in both themes` (night, deepSlate for dark; daylight equivalents via `CHART_SURFACES`), `series colours stay distinct from rise, fall and amber including colour-blind mode` (pairwise: contrast ratio between each series and each of rise/fall/amber, and any two series, ≥ 1.3, hue distance via `oklchHue` ≥ 12° or lightness distance enough that the pair differs — pick thresholds that the chosen palette passes and record them in the test), and the existing `theme.css stays in step with tokens.ts` block must cover the new tokens.
- [ ] **Step 2:** run, fail (tokens missing).
- [ ] **Step 3:** Choose 8 hues (Okabe-Ito-derived, excluding the amber and the rise/fall hues) per theme; add to `tokens.ts`, `theme.css`, `TOKENS`, and the `useChartColors` mock in `Chart.test.tsx`. Series tokens do not change under `data-updown="cb"`.
- [ ] **Step 4:** `pnpm -C app exec vitest run src/design src/shared src/screens/AssetWorkspace/Chart.test.tsx` green. **Step 5:** commit `feat(app): indicator line colour tokens`.

### Task 3: Indicator client, decoder, query keys, analysis.updated

**Files:** Create `app/src/engine/indicators.ts`, `app/src/engine/indicators.decode.ts`, `app/src/engine/indicators.test.ts`; Modify `app/src/engine/queries.ts`, `app/src/engine/events.ts`, `app/src/engine/bars.worker.ts` (or a sibling worker entry), `app/src/engine/testing.ts` if needed.

**Interfaces (Produces):**
```ts
export interface IndicatorSpec { id: string; params: Record<string, number> }
export interface IndicatorColumn { key: string; id: string; output: string; kind: "float"|"flag"; values: Float64Array } // NaN = null
export interface IndicatorEvidence { /* typed from docs/ANALYSIS.md EvidenceMeta: first_valid, flagged_counts, null_counts, notes, provisional{active,message}, indicators[], input_fingerprint, engine_version, source, adjust, sessions, volume_scope, range_start, range_end, series_start */ }
export interface IndicatorResult { ts: Float64Array; tsDisplay: Float64Array; flags: Uint8Array; columns: IndicatorColumn[]; evidence: IndicatorEvidence; provisional: boolean }
export type SeriesOutcome = { kind: "ready"; result: IndicatorResult } | { kind: "queued"; taskId: string }
export function columnPrefix(id: string, params: Record<string, number>, order: string[]): string   // mirrors registry.py (int plain, float repr, "." -> "p")
export function fetchIndicators(args: { instrumentId: number; tf: string; source: string|null; sessions: "regular"|"all"; start: number; end: number; specs: IndicatorSpec[]; signal?: AbortSignal }, display: BarsDisplay, deps?: BarsDeps): Promise<SeriesOutcome>
export function useIndicatorRegistry(): UseQueryResult<IndicatorDef[]>     // GET /analysis/indicators, staleTime Infinity
export function onAnalysisUpdated(listener: (e: DatasetRef & { start_ts: number|null; end_ts: number|null }) => void): () => void
queryKeys.analysis = { indicators(): [...], series(dataset, specsKey, range): [...] }  // dataset in fixed positions 
```

- [ ] **Step 1: Failing tests** (`indicators.test.ts`, Arrow built with `tableToIPC` like `bars.test.ts`): `columnPrefix_matches_engine` (`sma`,{n:50} → `sma_50`; `bbands` {n:20,k:2.0} → `bbands_20_2p0`; `macd` 12/26/9), `decode_maps_nulls_to_nan_and_keeps_flag_columns`, `decode_reads_evidence_from_schema_metadata`, `decode_applies_display_timezone_shift` (same helper as bars), `202_returns_queued_task_id`, `abort_before_decode_throws_AbortError`, `decode_failure_maps_to_EngineUnavailable`, `analysis_updated_event_notifies_listeners_and_invalidates_series_queries` (events.test.ts style with `MockWebSocket`).
- [ ] **Step 2:** run, fail.
- [ ] **Step 3:** Implement the decoder as a second message kind in the existing worker (reuse `shiftToZone`, transfer the typed-array buffers); implement `fetchIndicators` modelled on `fetchBars` (capture headers via the `createApi` fetch wrapper, build the body as `SeriesBody` with `adjust:"split"`, discriminate 200 vs 202); add `queryKeys.analysis`; add the `analysis.updated` case in `applyEvent` (invalidate `analysis` series queries for the dataset with `refetchType:"none"`, then call listeners) plus `onAnalysisUpdated`.
- [ ] **Step 4:** `pnpm -C app exec vitest run src/engine` green; `pnpm -C app lint`. **Step 5:** commit `feat(app): indicator client, decoder and analysis.updated event`.

**Review band A (T1+T2+T3) ends here.**

### Task 4: Saved indicator selection in the layout store

**Files:** Modify `app/src/screens/AssetWorkspace/layout.ts`, `layout.test.ts`.

**Interfaces:** Produces `Layout.indicators: IndicatorSpec[]` (default `[]`), `MAX_INDICATORS = 8`, `INDICATOR_IDS` (the nine ids), `specKey(spec): string` (canonical, e.g. `sma(n=50)`), `useAssetLayout(...).set({ indicators })`. Store `version` stays 1 (missing field sanitises to `[]`).

- [ ] **Step 1: Failing tests:** `sanitize_drops_unknown_ids_nan_params_and_duplicates`, `sanitize_caps_at_eight`, `sanitize_defaults_when_field_missing_or_wrong_type`, `indicators_persist_per_instrument_and_survive_reload`.
- [ ] **Step 2:** fail. **Step 3:** extend `Layout`, `LAYOUT_DEFAULTS`, `sanitize`; update the file-header comment about what is stored. **Step 4:** `vitest run src/screens/AssetWorkspace/layout.test.ts` green. **Step 5:** commit `feat(app): save indicator selection per instrument`.

**Review band B (T4) is a light single review.**

### Task 5: Series on the chart (overlays, sub-panes, legend)

**Files:** Create `app/src/screens/AssetWorkspace/indicatorSeries.ts` (pure mapping), `indicatorSeries.test.ts`; Modify `Chart.tsx`, `Chart.test.tsx`, `asset.css`.

**Interfaces:** Produces
```ts
export type PaneKind = "overlay" | "sub"
export const PLACEMENT: Record<string, { kind: PaneKind; outputs: { name: string; style: "line"|"histogram"; role?: "band" }[] }>  // sma/ema/bbands/vwap overlay; rsi/macd/atr/obv/relvol sub
export function seriesData(win: Pick<BarWindow,"ts"|"tsDisplay">, result: IndicatorResult, column: IndicatorColumn): { time: UTCTimestamp; value?: number }[]   // aligned by UTC ts via lowerBound; NaN -> whitespace; throws on count/ts mismatch
export interface ChartIndicator { spec: IndicatorSpec; key: string; label: string; colorIndex: number }   // colorIndex -> series1..8 by selection order
// Chart props added: indicators?: { items: ChartIndicator[]; result: IndicatorResult | null; defs: IndicatorDef[] }
```
Chart renders: overlays as `LineSeries` on pane 0 (bbands = three lines, mid thinner); each sub instrument on its own pane index 2+ (macd = line, signal line, hist histogram; rsi gets 30/70 price lines; relvol a 1.0 baseline; `restart` flag column is not drawn). Pane stretch: price and volume as today via `volumeRatio`; each sub-pane gets an equal share of a fixed `SUB_PANE_RATIO = 0.18` of the height each (price pane takes the rest, floor `0.3`). A legend `<div role="group" aria-label="Indicators">` (NOT inside the `aria-hidden` OHLC legend) lists `label` and the value at the crosshair, updated by DOM writes in the existing crosshair handler; with no crosshair it shows the last bar's value (`aria-live` off).

- [ ] **Step 1: Failing tests:** `seriesData_aligns_by_ts_after_prepend` (result computed for the old window plus 3 bars prepended in the window → aligned or throws, per the rule below), `seriesData_nan_becomes_whitespace_never_zero`, `seriesData_throws_on_length_or_ts_mismatch`, `placement_covers_all_nine_ids`, Chart tests: `adds_one_line_series_per_overlay_output_on_pane_0`, `adds_a_sub_pane_per_sub_indicator_and_removes_it_when_unselected`, `recolours_series_when_theme_changes`, `legend_is_outside_aria_hidden_and_shows_last_value`, `no_series_leak_after_remove_all` (series count back to baseline). Extend the lightweight-charts mock: export `LineSeries`; add `removeSeries`, `removePane`, `priceScale`, `createPriceLine`; make `panes()` reflect created panes.
- [ ] **Step 2:** fail. **Step 3:** implement; reuse `useChartColors` (series1..8 by `colorIndex`), re-apply in the colour effect; hover writes via DOM like `paintLegend`; no React state on hover. Alignment rule: result rows must equal the window's bars for `[win.ts[0], win.ts[n-1]]` (same count, same `ts`); otherwise `seriesData` throws and the caller shows a "chart and indicators are out of step — reloading" state and refetches once (T6).
- [ ] **Step 4:** `vitest run src/screens/AssetWorkspace/Chart.test.tsx src/screens/AssetWorkspace/indicatorSeries.test.ts` green; lint. **Step 5:** commit `feat(app): indicator overlays, sub-panes and legend on the chart`.

### Task 6: Picker and the workspace hook

**Files:** Create `app/src/screens/AssetWorkspace/IndicatorPicker.tsx`, `IndicatorPicker.test.tsx`, `useIndicators.ts`, `useIndicators.test.tsx`; Modify `Toolbar.tsx`, `index.tsx`, `AssetWorkspace.test.tsx` (`engineAnswers`), `asset.css`.

**Interfaces:** Produces `useIndicators(args: { dataset; sessions; display; win: BarWindow|null; selection: IndicatorSpec[]; ready: boolean }): { items: ChartIndicator[]; result: IndicatorResult|null; status: "idle"|"loading"|"calculating"|"error"|"out_of_step"; error: Error|null; refetch(): void }`. `IndicatorPicker` props: `{ defs: IndicatorDef[]; selection: IndicatorSpec[]; tf; onChange(next: IndicatorSpec[]): void }`.

Behaviour: the hook requests `[win.ts[0], win.ts[n-1]]` with `current.sessions`, key-guarded and abortable; a `queued` outcome sets `calculating` and the refetch happens on `onAnalysisUpdated` (and on `task.state` completion for that task id); `onDataUpdated` refetches too (debounced to one in flight, same pattern as `useBarWindow`); a result whose rows do not match the window sets `out_of_step` and refetches once. Picker: a `Menu` trigger "Indicators" in the toolbar (between the hours toggle and `q-toolbar-fill`), listing registry indicators grouped by family; choosing one adds it with defaults (param fields from `ParamSpec` min/max, inline validation, macd fast<slow); existing instances listed with remove buttons; add disabled with a visible reason at 8 instances, for a duplicate id+params, and for `intraday_only` indicators on tf above 4h; fully keyboard operable, `aria-label`s like the timeframe menu.

- [ ] **Step 1: Failing tests:** picker: `adds_with_defaults_and_removes`, `rejects_macd_fast_not_below_slow`, `disables_add_at_eight_and_explains_why`, `disables_vwap_above_4h_with_reason`, `is_keyboard_operable` (open with Enter, arrow to item, Enter adds, focus returns to trigger); hook: `ignores_response_for_a_previous_key`, `queued_then_analysis_updated_refetches_once`, `data_updated_refetches`, `out_of_step_refetches_once_then_errors`, `aborts_on_key_change`; workspace: `engineAnswers` handles `/analysis/indicators` and `/analysis/series`; add `workspace_passes_selection_and_result_to_chart` using the existing `Chart` stub's `chartProps`.
- [ ] **Step 2:** fail. **Step 3:** implement; `useAssetLayout` holds the selection; the workspace passes `indicators` to `Chart` and `status`/`defs` to the drawer later. **Step 4:** `vitest run src/screens/AssetWorkspace` green (full folder), lint. **Step 5:** commit `feat(app): indicator picker and workspace data hook`.

**Review band C (T5+T6) ends here.**

### Task 7: Visible states

**Files:** Modify `Chart.tsx` (or a small `IndicatorStates.tsx`), `index.tsx`, `asset.css`; Test `IndicatorStates.test.tsx`, `Chart.test.tsx`.

**Interfaces:** Produces `deriveStates(evidence, defs, selection, status): { calculating: boolean; provisional: { active: boolean; message: string|null }; noVolume: Record<string /*spec key*/, boolean>; flaggedBars: number }`.

- [ ] **Step 1: Failing tests:** `calculating_chip_has_role_status_and_keeps_previous_values`, `provisional_shows_amber_mark_with_message_text` (text present, not colour-only), `volume_indicator_with_all_null_volume_is_greyed_with_no_volume_text_and_draws_nothing` (derive from `needs_volume` + `null_counts[col].missing_volume` equal to bar count, because the engine never raises `analysis.no_volume`), `flagged_bars_reuse_existing_marks` (the existing `ProvenanceMarks` stays attached to the candle series only; sub-panes get a text count in the legend, no new primitive), `engine_errors_map_to_plain_messages` (`analysis.bad_params`, `analysis.window_too_large`, `analysis.data_changed` shown via the existing error pattern with hint).
- [ ] **Step 2:** fail. **Step 3:** implement. **Step 4:** targeted tests green. **Step 5:** commit `feat(app): indicator calculating, provisional and no-volume states`.

### Task 8: Evidence drawer Indicators section

**Files:** Modify `EvidenceDrawer.tsx`, `index.tsx`; Test `AssetWorkspace.test.tsx` (drawer cases).

**Interfaces:** Consumes `IndicatorEvidence`. Produces `IndicatorsSection` placed after `MarksSection`; `EvidenceDrawerProps.indicators: { evidence: IndicatorEvidence|null; selection: IndicatorSpec[] } | null`.

- [ ] **Step 1: Failing tests:** `shows_source_range_adjust_sessions_engine_version_and_fingerprint`, `shows_first_valid_bar_per_indicator_in_display_zone`, `shows_flagged_counts_and_notes_and_provisional_reason`, `empty_state_when_no_indicators_selected`.
- [ ] **Step 2:** fail. **Step 3:** implement with `Section`/`Fact`; evidence kind reads `calculated`. **Step 4:** green. **Step 5:** commit `feat(app): evidence drawer indicators section`.

### Task 9: Keyboard e2e, docs, verification

**Files:** Create `app/e2e/indicators.spec.ts`; Modify `docs/ANALYSIS.md` (chart section), `docs/PROGRESS.md`, `docs/VERIFICATION.md`, `docs/KNOWN_LIMITATIONS.md`, `docs/superpowers/rulings/` (new `2026-12-06-phase2a2-chart-rulings.md`).

- [ ] **Step 1:** Write `indicators.spec.ts` (helpers `openDemo`, `tabTo`, `expectRing`): open DEMO 30m, Tab to the Indicators menu, add SMA with Enter, add RSI, assert two series/legend texts, remove RSI via keyboard, assert the legend shows "No volume for this range" for OBV on the no-volume bars, reload and see the selection restored.
- [ ] **Step 2:** `make e2e` (stop `make dev-web` first). Fix selector/ring issues only.
- [ ] **Step 3:** Docs: chart behaviour, sub-pane layout rule (equal shares), the palette deferral, saved-selection rule; VERIFICATION.md owner checks (eye check both themes and colour-blind mode, VoiceOver reads the legend, provisional mark during history sync, Safari Timelines on the chart with 8 indicators).
- [ ] **Step 4:** `make lint test` pristine. **Step 5:** commit `docs: phase 2A.2 chart indicators`.

**Review band D (T7+T8+T9), then the final whole-branch review on the most capable model. Do not merge or push.**
