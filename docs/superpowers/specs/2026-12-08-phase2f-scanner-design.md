# Phase 2F: research scanner, 16 GB workload benchmark, Phase 2 review — design

Status: draft for approval. Builds on 2A–2E (binding for everything not restated). Spec: `PRODUCT_SPEC.md` §8.6 (scanner), §3.2 (hardware-adaptive), §7.4/§7.5 (evidence limits).

## 1. Intent
Let the researcher ask "which of my instruments currently show X?" across many instruments locally, without loading them all at once, and get a ranked table of **observations** with the numbers behind each, never trading instructions. Then prove the whole of Phase 2 fits the 16 GB envelope and review it as one.

## 2. Scope
1. **Scan engine:** a `scan` background task (resumable, pausable, honours pressure holds, cancellable) that walks a universe in batches, computes a fixed feature snapshot per instrument and applies conditions.
2. **Scanner screen:** a new rail screen: presets, up to four custom conditions, universe, timeframe, run, progress, results table, "Open in Asset workspace" per row, recent runs.
3. **16 GB workload benchmark** and its documentation.
4. **Phase 2 whole-branch review** (most capable model) against `PRODUCT_SPEC.md` §7.3–7.9 and §8.6, plus consolidating PROGRESS/VERIFICATION/KNOWN_LIMITATIONS.

Non-goals: fundamentals-based conditions (no data), saved/scheduled scans, alerts, notifications, any network access (a scan only reads local datasets; it never syncs), composite scores or rankings that blend features, buy/sell/avoid wording, ⌘K commands, 2D.3 patterns.

## 3. Definitions

**Universe.** An explicit list: a watchlist, or "all instruments with a dataset at the chosen timeframe" (primary source of each). Cap 2,000 instruments per run (plain error above; the Economy benchmark sets what is comfortable).

**Feature snapshot** per instrument at the chosen timeframe, from its **latest 400 stored bars** (adjusted as the scan's `adjust`, sessions as chosen), via the same pure kernels used by the MTF summary: `rel_volume` (volume / mean of previous 20, null without volume), `atr_pct` and `atr_percentile` (ATR(14)/close and its percentile over the 400 bars), `ret_1`, `ret_5`, `ret_20` (log returns over 1/5/20 bars, in %), `rsi` (14), `close_vs_sma50_pct`, `dist_high_250_pct` and `dist_low_250_pct` (distance of the close from the 250-bar high/low, in %), `breakout` (+1/−1/0 per the 2C rule, n=20), `corr_change` (recent-60 minus prior-60 correlation of returns against a chosen benchmark instrument; only when a benchmark is set; null otherwise), `adx` (14), `flagged_bars` (count in the 400-bar window), `last_ts`, `stale_bars` (how many bars old the last bar is versus the newest last bar in the universe at that timeframe). An instrument with fewer than 60 bars returns nulls for features that need more, and is listed in `skipped` with a reason.

**Conditions.** `feature op value` with `op` ∈ `>`, `>=`, `<`, `<=`, `between` (two values); up to 4 conditions, combined with AND only. A null feature never matches. Presets are just named condition sets (all editable): *Unusual volume* (`rel_volume >= 2`), *High volatility* (`atr_percentile >= 0.9`), *Large recent move* (`ret_5` outside ±10 via two presets "up"/"down", shown as `>= 10` / `<= -10`), *RSI extremes* (`rsi >= 70` / `rsi <= 30`), *Near 250-bar high* (`dist_high_250_pct >= -2`), *Near 250-bar low* (`dist_low_250_pct <= 2`), *Breakout with participation* (`breakout = 1`, `rel_volume >= 1.5`), *Correlation break* (`abs(corr_change) >= 0.4`, needs a benchmark). Thresholds are stated defaults, editable, not recommendations.

**Results.** All matching instruments sorted by one chosen feature (default: the first condition's feature, descending absolute for `between`/`abs`), at most 500 rows kept, with every feature value, the evidence caveats (flagged bars, stale bars, provisional, volume scope) and the run's definitions version. No blended score. Wording in the UI: "Observations on the latest data; they describe the past and are not recommendations."

**Persistence.** A new app-DB migration adds `scan_runs` (id, created_at, config JSON, status, counts, definitions_version) and `scan_hits` (run_id, instrument_id, features JSON, caveats JSON). The last 10 runs are kept; older are pruned in the same transaction that finishes a run. Results are a cache of what was seen then and are labelled with the run time and each instrument's `last_ts`; they are never silently refreshed. Audited like other writes (kind `scan`, counts only, no instrument lists beyond ids already in the config).

**Task behaviour.** Task kind `scan_run` through the existing `TaskQueue`: priority *background*, one `ResourceLease` per batch sized from the profile (`lease.batch_rows`), batch = a few instruments at a time (default 8, shrinks under pressure like other tasks), `checkpoint(state)` after each batch with the index reached and hits so far (`state` stays small: ids and feature dicts only for hits), `TaskInterrupted` is not needed (no network), pause/cancel honoured per batch, shutdown within the 4 s budget. Progress events `task.progress` with "n of N instruments". A completed run writes its rows, then the task result carries `{run_id, matched, scanned, skipped}`. One scan runs at a time (a second request while one is active returns the active task id, as `active_compute` does).

## 4. API
- `POST /analysis/scan` → 202 `{task_id}` (body: `universe` {kind: `watchlist`|`all`, id?}, `tf`, `adjust`, `sessions`, `conditions[]`, `sort`, `benchmark_id?`); validates up front (unknown feature, bad op, >4 conditions, universe too big, benchmark not in universe or without data) with plain errors.
- `GET /analysis/scan/runs` (list, newest first) and `GET /analysis/scan/runs/{id}` (config, counts, hits, skipped, notes).
- `GET /analysis/scan/features` (the feature registry: id, label, unit, needs volume, description) so the UI never hardcodes it.
Standard token/Host checks, strict JSON, `{code,message,hint}` errors, OpenAPI regenerated.

## 5. Screen
Rail entry "Scanner" (keyboard reachable, in the existing rail order after Watchlists). One page: left form (preset select, universe select, timeframe, conditions editor with feature select/op/values, sort select, benchmark select when `corr_change` is used, Run), progress with Cancel/Pause, results `<table>` (symbol, last bar date, the sorted feature, the matched condition values, flagged/stale/provisional marks as text, "Open" button that selects the instrument and timeframe in the Asset workspace), recent runs list (open a past run, clearly labelled with its run time). Empty and error states in plain language; the table is the accessible form; nothing colour-only.

## 6. 16 GB workload benchmark
`engine/bench/phase2_workload.py` builds, in a tmp data dir, a synthetic library (default 500 instruments × 1D × 5 years and 50 instruments × 1h × 2 years, mixed asset classes, some missing volume), then measures on the Economy and Balanced profiles: (a) a full-universe scan (cold and with an appended bar), (b) the chart workload (8 indicators on a 5-year 1m series as in the 2A bench), (c) stats + levels + patterns + MTF + correlation (6 instruments) requests, (d) a combined run: the scan task running while (b) and (c) are requested, recording peak `phys_footprint` of the engine process, wall times, whether pressure holds engaged, and the analysis cache size against its cap. Pass criteria: peak within the profile's memory budget; scan never loads more than one batch of instruments' bars; no request starves (interactive requests stay within a stated multiple of their solo time). Results JSON committed, numbers in HARDWARE.md, honest about sample variance; the benchmark never uses the real data folder or the network. The M-series machine is 18 GB, so the 16 GB claim is argued from the budget, not run on a 16 GB Mac (owner check remains in VERIFICATION.md).

## 7. Phase 2 review and consolidation
After 2F lands, one whole-of-Phase-2 review (opus) against the product spec §7.3–7.9 and §8.6: coverage table (each bullet: done / partly / deferred, with pointers), evidence-honesty audit across all endpoints and UI strings (no "will", no buy/sell, no causal claims), resource audit, and the open owner checks gathered into one list. Output: `docs/PHASE2_REVIEW.md` plus updated PROGRESS.

## 8. Approaches considered
Scanning through the chunk cache (per-instrument cached indicator series) was rejected: a scan needs only the latest bar's features, so reading 400 bars per instrument and computing pure kernels is cheaper than building full-history caches for hundreds of instruments and would evict useful chart caches. Running the scan inline (like levels) was rejected: hundreds of instruments exceed any interactive budget; the task queue gives pause, cancel, pressure holds and progress for free. A rule language with OR/NOT was rejected as scope creep; AND of up to four conditions covers the spec's examples.

## 9. My calls (open to correction)
Features list and preset thresholds above; 400-bar window; AND-only; last 10 runs kept; no saved scans; one scan at a time; scanner is a new rail screen; the benchmark argues 16 GB from budgets because the dev machine has 18 GB.

## 10. Tests and docs
Engine: hand-checkable features vs plain loops (the same kernels but verified per feature), condition evaluation (ops, between, null never matches), validation errors, universe cap, batch walk with checkpoint/resume (kill after batch k and resume gives identical hits), pause/cancel/shutdown within budget, lease-leak, pressure test (batch shrinks), persistence and pruning, API auth/strict JSON, no network (test_no_raw_http), memory test that bars of at most one batch are resident (instrumented). App: vitest for the form, conditions editor validation, results table, progress, run list, stale guards; keyboard e2e (run a preset on seed data, open a result). Docs: ANALYSIS.md scanner section, DATA.md, RESOURCE_MANAGEMENT.md, KNOWN_LIMITATIONS, rulings, PROGRESS, VERIFICATION, HARDWARE, PHASE2_REVIEW.

## 11. Left to the builder
Batch sizing constants, table column order, exact copy for empty states, how the rail grows a seventh entry without crowding.
