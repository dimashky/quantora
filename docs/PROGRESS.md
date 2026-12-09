# Progress

## M0 Scaffold (engine part done; app scaffold pending)
- Repo skeleton, `Makefile` (`setup`, `test`, `lint`, `typegen`, `bench`), engine package (`quantora_engine` 0.1.0) with smoke test, `uv.lock`.
- Docs: ARCHITECTURE, SECURITY, DATA, RESOURCE_MANAGEMENT, MODEL_LIFECYCLE, DEPENDENCIES, HARDWARE, KNOWN_LIMITATIONS, ADRs 001-006.
- Exit check for the engine part: `make lint test` passes. The Tauri blank-window check follows with the app scaffold (Plan B).

## M1-M4 Engine (done)
- Engine foundations, resource profiles, data store, providers (Binance, Alpaca), sync, tasks and the API are in place; the engine plan is complete with Task 22.
- Binance live check passed. The memory benchmark ran on this Mac (see [HARDWARE.md](HARDWARE.md)).
- Alpaca live verification done (user run): SIP volume consolidated, 4:1 split found, daily bars include extended hours. See [DATA.md](DATA.md).

## M5 Shell (done)
- Tauri 2 shell: single instance, engine spawn with the READY handshake, Keychain for the Alpaca key, shutdown sequence, crash restart with backoff, native window with vibrancy, generated TypeScript client, shell layout with rail and status bar.
- Checks: `make lint test e2e` is clean (engine 568 tests, app 143, shell 42 plus the e2e smoke). The debug build (`pnpm -C app tauri build --debug`) launches with the shell visible in about 0.5 s (1.21 s on the first launch after a fresh build, over the 1 s budget) and the first chart interactive in about 1.7 s (timed on a build that opens on the Asset screen, so the click to open it is not counted); offline, it only uses loopback sockets. Quitting stops the engine every time. Numbers and method in [HARDWARE.md](HARDWARE.md).

## M5b Design gate (approved 2026-12-04)
- Tokens, the Plex type scale, and clickable mockups of the Asset workspace and System monitor on real bars, in both themes, with a colour-blind-safe option.
- Screenshots are in `docs/design/` (asset and system, dark and daylight). The mockup runs in the browser harness (`make dev-web`).
- Approved by the user on 2026-12-04. The open question on Fall for critical pressure (ruling R16) is kept as designed.
- Plan B2 (M6 screens) is written: [docs/superpowers/plans/2026-12-04-phase1-app-screens.md](superpowers/plans/2026-12-04-phase1-app-screens.md).

## M6 Screens (done)
- Screens: Onboarding, Dashboard, Asset (worker decode, lazy loading, provenance marks, Evidence drawer), Watchlists, Data (providers, sync jobs, import wizard, export, coverage, issues), System monitor, Settings, and the ⌘K palette. Empty, error and offline-blocked states on every screen. Screenshots of every screen in both themes are in `docs/design/`.
- Dev data: `make seed-dev` adds a DEMO 30m dataset (three sessions with a gap, a zero-volume bar and a bar with no volume) and its derived regular-hours 1h bars, so the gap and missing-volume bands and the "regular hours only" lock are reachable.
- Exit checks:
  - `make lint test e2e` is clean (engine 579 tests, app vitest 389, shell 58, e2e 30 plus onboarding 2), after the final-review fix wave.
  - Keyboard only: every rail screen is reachable with Tab and the arrow keys, and each screen's primary control shows a focus ring; a confirmation traps focus and gives it back; the import wizard runs without a pointer (`app/e2e/keyboard.spec.ts`).
  - The built bundle (scripts, stylesheets and `index.html`) has no remote URL outside the allowlist (TradingView attribution, React's error decoder, XML namespace names, loopback).
  - Debug build (`pnpm -C app tauri build --debug`, `.dev-data-tauri`, launched from the `.app` bundle's binary): shell visible 559 ms and engine ready 1240 ms after app start (Keychain already allowed); before the Keychain was allowed, the shell was visible in 0.40 to 0.97 s and the shell process held no sockets. Owner-run, 2026-12-05.
  - Offline `lsof` with the engine running: loopback sockets only after Sync → Test connection → Offline, and the next test is audited `egress_blocked`. The first run found an idle provider keep-alive socket surviving the switch to offline; fixed (going offline now drops the connection pool).
  - The attribution logo's navigation is refused by the shell (owner clicked it; nothing opened).
  - `cargo test` builds into `app/src-tauri/target/test` (M7), so `make test` no longer rewrites the debug binary.
  - In the browser harness, choosing "Switch to Offline mode" from ⌘K while a sync runs puts focus in the "Go offline?" dialog (on Cancel).
  - VoiceOver pass over Asset, Watchlists and the import wizard: deferred by the owner to M7.
  - Dev signing: `make app-debug` signs with the owner's Apple Development certificate; after one "Always Allow", a rebuilt binary started the engine with no Keychain prompt (2026-12-05).
- Owner accepted M6 on 2026-12-05 ("M6 is good"). Carried to M7: the VoiceOver pass and a measured first-chart timing on the debug build.

## Restyle (done)
- Steady-family restyle (`docs/superpowers/specs/2026-12-05-steady-family-restyle-design.md`): Geist, new colour tokens in both themes, press and dialog motion. Owner approved the look on 2026-12-05.
- Owner requests in the same plan: newest-first sync, Auto-sync, Reload chart and Jump to now (rulings R15–R20).

## M7 Verification (done, 2026-12-05; some owner checks pending)
- Results per check are in [VERIFICATION.md](VERIFICATION.md), with the §13 traceability table.
- Done: lint and tests (check 1), end to end with the owner's key (2), memory at 302 MB peak for 2.6M rows on approximated 16 GB (4, 6), real memory pressure with elevated, critical, hold and resume (5), data integrity (7), engine kill and migration failure (8.2, 8.3), security (10).
- Found and fixed: the pressure banner was missing (R21); the M6 carried items (Task 6).
- No pressure threshold needed calibrating (R22).
- Pending, owner-run: offline relaunch with `nettop`/`lsof` (3), Safari Timelines (9), VoiceOver, and the app-side eye checks. Listed in [KNOWN_LIMITATIONS.md](KNOWN_LIMITATIONS.md).

## Phase 2A.1 Analysis engine (M0 to M4 done, 2026-12-06; branch `feat/phase2a-analysis`)
Plan: `docs/superpowers/plans/2026-12-05-phase2a1-analysis-engine.md`. Design: `docs/superpowers/specs/2026-12-05-phase2a-analysis-foundation-design.md`. Definitions and rules: [ANALYSIS.md](ANALYSIS.md); cache design: [ADR 007](adr/007-analysis-chunk-cache.md); rulings R1 to R5 in `docs/superpowers/rulings/2026-12-05-phase2a1-engine-rulings.md`.
- **M0 Spikes:** kernel speed (pure-Python loops on float lists), ATTACH with concurrent writes (works), cache-hash cost (about 0.5 ms per span).
- **M1 Registry and kernels:** nine indicators with bounded, validated parameters; recursive kernels bit-identical when split into chunks; golden tests.
- **M2 Cache and fingerprints:** the attached `ac` cache with LRU cap, DuckDB-side input hashes, chain keys, planning and execution that recompute only stale chunks.
- **M3 Service, task and API:** windowed read with evidence, resource policy and the `compute_analysis` task, `/analysis/series`, `/analysis/indicators`, `/analysis/cache/clear`, the `analysis.updated` event, cache cleanup on instrument delete.
- **M4 Benchmark and docs:** `engine/bench/analysis_compute.py` (smoke test in `make test`). Economy, 2.6M 1m bars, nine indicators: cold 31.4 s, cold peak footprint 329.8 MB (the whole-run peak, 412.4 MB, was reached during the append; budget 2,560 MB), cache 281 MiB (cap 512 MiB); see [HARDWARE.md](HARDWARE.md). The benchmark found slow cache reads (ruling R4); the fix landed (51bbae2 uncompressed chunk payloads, cache schema 2; 6e1aa75 one first-valid scan per spec): a 20,000-bar window reads in 0.44 s (measured at 51bbae2).
- Not started: the chart side (indicators drawn on the chart) is a later plan; no UI work is part of 2A.1.

## Phase 2A.2 Chart indicators (done in code, 2026-12-06; owner checks pending; branch `feat/phase2a-analysis`)
Plan: `docs/superpowers/plans/2026-12-06-phase2a2-chart-indicators.md`. Chart behaviour: [ANALYSIS.md](ANALYSIS.md#chart); rulings: `docs/superpowers/rulings/2026-12-06-phase2a2-chart-rulings.md`.
- **Engine fixes (T1):** an over-ceiling plan with an active task returns that task's 202 before doing inline work; rolling-key refinement runs before the budget break.
- **Chart and picker (M1 to M4):** overlays and sub-panes, legend, indicator picker with edit dialog, saved selection per instrument, workspace data hook with stale-response guards.
- **States and evidence (T7, T8):** calculating, provisional, no-volume and flagged-bar states; Evidence drawer indicators section.
- **M5 Tests:** vitest for the chart, picker, hook and states. `app/e2e/indicators.spec.ts` (keyboard-only flow on DEMO 30m) passes (with `keyboard.spec.ts` and `palette.spec.ts`).

## Phase 2B.1 Indicator catalogue, engine (done, 2026-12-06; branch `feat/phase2b-indicators`)
Plan: `docs/superpowers/plans/2026-12-06-phase2b-indicator-catalogue.md`. Design: `docs/superpowers/specs/2026-12-06-phase2b-indicator-catalogue-design.md`. Definitions and rules: [ANALYSIS.md](ANALYSIS.md); rulings in `docs/superpowers/rulings/2026-12-06-phase2b-engine-rulings.md`.
- **Thirteen new indicators:** stochastic, Williams %R, ROC, CCI, CMF, MFI, historical volatility, ADX, Supertrend, Keltner, accumulation/distribution, Stochastic RSI and Ichimoku (22 in the registry), each with a golden test from an independent implementation, hand cases, and a chunked-equals-one-shot property test.
- **Cross-cutting:** a required `cluster` on every indicator, `periods_per_year` in the kernel input (HV annualisation, named in the evidence), `ENGINE_VERSION` "2", windowed missing-volume null reasons that do not depend on the returned range.
- **Integration and bench:** all thirteen served through the service chunked equals one-shot; invalidation rows for the new ids; `analysis_compute.py` runs the 8 heaviest by default and all 22 with `--indicators all`. Economy, 2.6M 1m bars, default run (the 8 heaviest distinct indicators, 23 columns): cold 35.7 s, peak footprint 440.2 MB (budget 2,560 MB), cache 461.5 MiB of 512, 100 appended bars 0.36 s. `--indicators all` (stress, 39 columns): cold 74.9 s, peak 768.1 MB, but the cache holds only about 25 columns (1,272 of 1,908 chunks evicted, ruling B9). See [HARDWARE.md](HARDWARE.md).
- Chart side: see Phase 2B.2 below.

## Phase 2B.2 Indicator catalogue, chart (branch `feat/phase2b-indicators`)
Chart behaviour: [ANALYSIS.md](ANALYSIS.md#chart); rulings: `docs/superpowers/rulings/2026-12-06-phase2b-chart-rulings.md`.
- **Placement and reference lines** for the thirteen new indicators; picker lists them.
- **Ichimoku:** displacement by index and a cloud primitive; the legend states that the projection beyond the last bar is not drawn.
- **Supertrend:** the line is split by direction, solid rise colour up and dashed fall colour down, with "up"/"down" in the legend text.
- **Tests:** vitest for placement, displacement, cloud maths, picker and legend; `app/e2e/indicators.spec.ts` now adds and removes Ichimoku by keyboard.
- Pending: the owner eye check below.

## Phase 2C Volume analysis and statistics, engine (branch `feat/phase2c-volume-stats`)
Plan: `docs/superpowers/plans/2026-12-06-phase2c-volume-stats.md`. Design: `docs/superpowers/specs/2026-12-06-phase2c-volume-stats-design.md`. Definitions: [ANALYSIS.md](ANALYSIS.md); rulings: `docs/superpowers/rulings/2026-12-06-phase2c-rulings.md`.
- **Three indicators** (25 in the registry): `relvol_tod` (relative volume at the same time of day), `pv_flow` (signed-volume flow and divergence) and `breakout` (breakout direction and its relative volume), each with hand cases, an independent reference, and a chunked-equals-one-shot test. `ENGINE_VERSION` "3", `KernelInput.slot`.
- **`POST /analysis/stats`:** return distribution (mean, stdev, skew, excess kurtosis, quantiles, histogram, historical VaR and ES), volume by time of day, and breakout reversal counts, inline over at most 20,000 bars, strict JSON.
- **Integration and bench:** the three ids served through the service chunked equals one-shot with a missing-volume stretch and an append; `analysis_compute.py` has a fourth group and runs all 25 with `--indicators all`. Numbers: [HARDWARE.md](HARDWARE.md).
- Chart side (placement, breakout markers, Statistics tab): separate tasks.
- **Bench finding:** `relvol_tod` is slow and its state is large on 1m series (48 s cold, about 427 MiB of the 512 MiB Economy cache for one column at n = 20); see [HARDWARE.md](HARDWARE.md).
- **Chart side (done):** `relvol_tod` and `pv_flow` sub-panes with reference lines, breakout markers on the candles and divergence markers on the flow line (shape and position, not colour alone); an Evidence drawer **Statistics** tab (histogram with a text table, key numbers, volume by time of day on intraday, breakout reversal counts worded as past behaviour, not a forecast). vitest for `useStats`, `StatsPanel` and the drawer tabs; `app/e2e/indicators.spec.ts` adds Breakout participation and walks the tabs by keyboard. Owner eye checks pending: [VERIFICATION.md](VERIFICATION.md).

## Phase 2D.1 Market structure, engine and chart (branch `feat/phase2d-mtf-sr-patterns`)
Plan: `docs/superpowers/plans/2026-12-07-phase2d1-structure.md`. Design: `docs/superpowers/specs/2026-12-07-phase2d-structure-design.md`. Definitions: [ANALYSIS.md](ANALYSIS.md#structure-phase-2d1); rulings: `docs/superpowers/rulings/2026-12-07-phase2d1-rulings.md`.
- **One indicator** (26 in the registry): `swing` (pivot highs and lows with window k, confirmed k bars late; `high`, `low`, `lag`), with hand cases, an independent reference and a chunked-equals-one-shot test. `ENGINE_VERSION` "4".
- **`POST /analysis/levels`:** support and resistance levels clustered from swing pivots by ATR tolerance, with touches, a band, side, and held/broke counts over a fixed 10-bar horizon; at most 12, nearest first; inline over at most 20,000 bars, strict JSON.
- **`POST /analysis/mtf`:** per-timeframe trend, ADX, RSI zone, ATR percent and percentile, range position and relative volume over the latest 400 bars, with generated agreement sentences and no combined score; inline, strict JSON.
- **Integration and bench:** `test_levels_and_mtf_on_seeded_dataset` (both endpoints on a seeded two-timeframe instrument, strict JSON, evidence, no lease leak); `analysis_compute.py` default set now includes `swing` (24 columns, cold 31.5 s, peak 747 MiB, cache 481.7 of 512 MiB); `structure_latency.py`: levels 0.2 s at defaults and 0.8 s in the worst case tried, MTF 0.03 s, on 20,000 bars per timeframe. Numbers: [HARDWARE.md](HARDWARE.md).
- **Chart side (done):** swing pivot markers (shape and position, shifted back by the confirmation lag), a per-dataset Structure toggle drawing up to 12 support and resistance lines, and Structure and Timeframes tabs in the Evidence drawer (levels with their held/broke history worded as past behaviour, and one table row per timeframe with no score or direction column). vitest for `useLevels`, `useMtf`, `StructurePanel`, `TimeframesPanel` and the drawer tabs; `app/e2e/indicators.spec.ts` adds Swing pivots, the Structure toggle and both tabs by keyboard. Owner eye checks pending: [VERIFICATION.md](VERIFICATION.md). Chart rulings: `docs/superpowers/rulings/2026-12-07-phase2d1-rulings.md`.

## Phase 2D.2 Chart patterns (branch `feat/phase2d2-patterns`)
Plan: `docs/superpowers/plans/2026-12-07-phase2d2-patterns.md`. Definitions: [ANALYSIS.md](ANALYSIS.md#patterns-phase-2d2); rulings: `docs/superpowers/rulings/2026-12-07-phase2d2-rulings.md`.
- **`POST /analysis/patterns` (engine, done):** double top and bottom, head and shoulders and its inverse, consolidation range and trend channel from swing pivots and ATR, each with confirmation by a close through its level, an outcome over a horizon (followed, opposed, neither, pending) and per-kind history with a small-sample flag; inline over at most 20,000 bars, strict JSON. Hand-built synthetic series with a constant ATR cover each rule, near misses, confirmation by close only, outcome boundaries, overlap and no look-ahead. Generated app types updated. Latency on 20,000 bars: [HARDWARE.md](HARDWARE.md).
- **Chart side (done):** a per-dataset Patterns toggle (off by default, saved in the layout) drawing up to 40 detections on the price pane as line series (outline plus neckline, or the parallel edges of a range or channel; solid when confirmed, dashed when not, colour by direction, a text label at the end that says the kind and "unconfirmed" or "pending"), and a Patterns section in the Structure tab (detections table; history table worded "followed / opposed / neither within 20 bars on this instrument (measured history, not a forecast)" with a small-sample warning under 20; each kind's rule text; `n/a` for nulls). vitest for `patternLines`, `usePatterns` (stale responses, including a return to the first window), the chart's series lifecycle, `StructurePanel`, the toggle, the layout and the workspace wiring; `app/e2e/indicators.spec.ts` turns Patterns on by keyboard and reads the section. Owner eye checks pending: [VERIFICATION.md](VERIFICATION.md). Chart rulings: `docs/superpowers/rulings/2026-12-07-phase2d2-rulings.md`.

## Phase 2D.3 Triangles, wedges, flags, pennants and a stricter channel (branch `feat/phase2d3-patterns`)
Design addendum: `docs/superpowers/specs/2026-12-08-phase2d3-patterns-design.md`; rulings: `docs/superpowers/rulings/2026-12-08-phase2d3-rulings.md`; definitions: [ANALYSIS.md](ANALYSIS.md#patterns-phase-2d2-2d3) (`definitions_version` `2d.3`).
- **Engine (done):** ascending, descending and symmetrical triangles, rising and falling wedges, flags and pennants, as least-squares lines through the last three pivot highs and lows with scale-free thresholds; confirmation by a close through the watched line, search ended (detection `unconfirmed`) when the other line breaks first or the lines meet. The channel needs R-squared 0.85, a crossing rate, band-wide halves and three swings at each parallel: it covers about 12% of a random walk's bars instead of 87%. Synthetic fixtures, near misses, a closure regression and a random-walk false-positive test (bounds recorded in ANALYSIS.md). Latency on 20,000 bars about 0.24 s ([HARDWARE.md](HARDWARE.md)).
- **App (done):** the new kinds are drawn through the existing pattern-line mechanism (two lines, plus the pole of a flag or pennant) and listed in the Structure tab with plain names, widths and pole size; the channel row note names the k = 5 and k = 2 rates; wedges are drawn in the quiet colour; the history table has a "broke the other way" column. Owner eye checks pending: [VERIFICATION.md](VERIFICATION.md).
- **Fix wave after the final review (done):** the "other line breaks first" rule is pinned by triangle, wedge, flag and pennant tests (removing it fails them); every threshold has a case just inside and just outside (each found by changing the constant once and watching a test fail); the random-walk test runs k = 2 and k = 5 against tight bounds; `detail.n` counts bars; the rule texts state every condition; detections that broke the other way are counted in the history. Rulings: `docs/superpowers/rulings/2026-12-08-phase2d3-rulings.md`.
- **Per-kind Patterns switches (done):** a checkbox per kind in the Structure tab, in four groups (reversal; triangles and wedges; flags and pennants; ranges and channels) with All and None per group, saved per instrument in the layout (default all on; layouts saved before load with all on); the request names only the kinds that are on, nothing is asked when none is, and nothing of a switched-off kind is drawn or listed. vitest for the layout, the switches (mouse and keyboard), the hook's request, stale answers and return to the first set of kinds, the panel and the workspace wiring; `app/e2e/indicators.spec.ts` switches a kind and a group by keyboard.

## Phase 2E Relationships and regimes (branch `feat/phase2e-correlation-regime`)
Plan: `docs/superpowers/plans/2026-12-07-phase2e-relationships-regimes.md`. Design: `docs/superpowers/specs/2026-12-07-phase2e-relationships-regimes-design.md`. Definitions: [ANALYSIS.md](ANALYSIS.md#relationships-and-regimes-phase-2e); rulings: `docs/superpowers/rulings/2026-12-07-phase2e-rulings.md`.
- **`POST /analysis/correlation` (engine, done):** 2 to 12 instruments aligned by exact open time (intraday) or session date (daily and longer), Pearson and Spearman matrices, beta, alpha, r2 and residual stdev of the base against a benchmark, recent against prior correlation with Fisher-z intervals, and a rolling series thinned to 400 points; fewer than 30 aligned returns gives nulls and a note. Hand cases and independent plain loops cover alignment (weekends, clock changes, intraday overlap, gaps, a shorter instrument), Pearson, Spearman ties, regression, interval edges, windows and thinning.
- **`POST /analysis/regimes` (engine, done):** causal trend, volatility, momentum and drawdown labels per bar with the numbers behind the current ones, segments (200 most recent per dimension) and a per-label summary; boundary tests are exact (integer percentile comparisons), a truncation test shows no label changes when later bars are appended. No composite regime and no liquidity-stress regime. Generated app types updated. Latency on 20,000 bars: [HARDWARE.md](HARDWARE.md).
- **Chart side (done in code, e2e not run, owner checks pending):** two Evidence drawer tabs after Timeframes. Relationships: a picker for up to five other instruments (saved per instrument in the layout), asked only while the tab is open and one is chosen; a sentence per pair, Pearson and rank matrix tables, bars used, the pair block (beta, R², recent against before with intervals, "not causation"), a rolling line with a values table, notes. Regimes: a sentence and a summary table per dimension and the latest runs; no score or combined regime. vitest for `useRelationships` and `useRegimes` (stale responses including a return to the first key), both panels, the rolling chart, the picker (cap and keyboard), the drawer (tabs not asked until opened), the layout and the workspace wiring; `app/e2e/indicators.spec.ts` opens Relationships by keyboard (written, not run: port 1420 was held by a running dev app). Chart rulings: `docs/superpowers/rulings/2026-12-07-phase2e-rulings.md`.

## Phase 2F Research scanner (branch `feat/phase2f-scanner`)
Plan: `docs/superpowers/plans/2026-12-08-phase2f-scanner.md`. Design: `docs/superpowers/specs/2026-12-08-phase2f-scanner-design.md`. Definitions: [ANALYSIS.md](ANALYSIS.md#scanner-phase-2f); rulings: `docs/superpowers/rulings/2026-12-08-phase2f-rulings.md`.
- **Scan engine (S1, done):** `scan_run` background task (resumable, pausable, cancellable, batches of 8 instruments that halve under pressure, one instrument's bars resident at a time, a checkpoint per batch), an 18-feature registry (relative volume, ATR and its percentile, returns, RSI, ADX, distance from the 250-bar high and low, breakout, correlation change against a benchmark, and the caveat fields flagged bars, stale bars and last bar time), up to four AND conditions (`>`, `>=`, `<`, `<=`, inclusive `between`; a null never matches), 500 rows kept, last 10 runs stored (migration 004, pruned in the writing transaction, audit kind `scan` with counts only). `POST /analysis/scan` (202 task id; the same request returns the active task, a different one is refused, see the fix wave below), `GET /analysis/scan/runs`, `GET /analysis/scan/runs/{id}`, `GET /analysis/scan/features`. Hand-built bars checked against plain loops for every feature, null handling, batch walk, resume equals uninterrupted, cancel, pause, pressure, pruning, strict JSON, no network. Generated app types updated.
- **Scanner screen (S2, done in code; e2e passed, owner checks pending):** rail entry "Scanner" after Watchlists, `app/src/screens/Scanner/` (form, conditions editor with at most four rows and named missing values, benchmark select only for correlation features, scan-in-progress panel with Pause or Resume and Cancel, results table with caveats as words and Open, recent runs, read-only past runs with the run-time banner). vitest: `useScan` (stale responses including a return to the first key; start, follow, open on completion), the screen states, the rail. `keyboard.spec.ts` reaches Scanner by keyboard and runs the Unusual volume preset on the seeded data. Rulings: `docs/superpowers/rulings/2026-12-08-phase2f-rulings.md`.
- **Workload benchmark (S3, done; 16 GB owner check pending):** `engine/bench/phase2_workload.py` (smoke test in `make test`; results `engine/bench/results/phase2_workload_*.json`). 500 synthetic instruments, Economy and Balanced: scan cold and after an appended bar, the 8-indicator chart workload, stats, levels, patterns, MTF and correlation requests, and all together. Peak footprint at most 1,101 MiB (Economy budget 2,560, Balanced 3,072); numbers, variance and unexplained findings in [HARDWARE.md](HARDWARE.md).
- **Fix wave after the final review (done):** `stale_bars` measured under the scan's session filter; the sort direction follows the sort feature's condition (lowest first for `<`/`<=`, so the 500 kept are the most extreme), stored as `config.sort_dir`; `POST /analysis/scan` answers `202 {task_id, reused, resumed}` and refuses a different scan while one is active (409 `scan.busy`), also on resume from System Monitor; the screen says "Scanning:" for its own scan and has a sentence for an interrupted one; the skip-reason fixture and e2e use the engine's own sentence; HARDWARE.md corrected (Balanced batch halving) and the starvation criterion stated and judged (met). Remaining minors: [KNOWN_LIMITATIONS.md](KNOWN_LIMITATIONS.md).

## Phase 3A Model platform (branch `feat/phase3a-models`)
Plan: `docs/superpowers/plans/2026-12-07-phase3a-models.md`. Design: `docs/superpowers/specs/2026-12-07-phase3a-models-design.md`. Rulings: `docs/superpowers/rulings/2026-12-07-phase3a-rulings.md`.
- **Platform (on main):** a separate model memory pool, a stdio JSON protocol with Arrow IPC arrays, a fake worker, hash-checked downloads limited to `huggingface.co` and `us.aws.cdn.hf.co`, migration 005, install task, and `/models` load and unload. The engine does not import torch. Kronos-base was pinned from the spike and answered `models.no_worker` until plan 3B. The Forecast Lab is Phase 3E.

## Phase 3B Official Kronos adapter (merged on local main as `948a32c`)

Plan: `docs/superpowers/plans/2026-12-07-phase3b-kronos.md`. Design: `docs/superpowers/specs/2026-12-07-phase3b-kronos-design.md`. Rulings: `docs/superpowers/rulings/2026-12-07-phase3b-rulings.md`.

- **Adapter (merged):** official Kronos vendored at `67b630e67f6a18c9e9be918d9b4337c960db1e9a` (`vendor_tree_sha256` `5a0704cdd708803d8fc6b518f7477d5e207a0f83fc38156c4e867de6f46ea4eb`), its own worker environment (torch 2.15.0; the engine does not import torch), forecast inputs from stored bars, MPS preferred and CPU as the recorded fallback. Catalog `peak_mb` is 2072 and residency is 2590 MiB. `SAMPLE_BATCH` is 1 on economy, balanced and performance. `CANCEL_GRACE_S` is 25 and `BATCH_DEADLINE_S` is 30. Owner checks are pending: [VERIFICATION.md](VERIFICATION.md).
- **Measurements** on an Apple M3 Pro, 18 GB (19327352832 bytes), macOS 27.2.1. This is not a 16 GB machine. The 16 GB Economy claim stays budget-argued, and the real 16 GB run remains an owner check. Files: `engine/bench/results/phase3b/spike2_memory.json` and `spike3_contract.json` (commit `988d81d`), `spike4a_protocol.json` (commit `ab32ddd`) and `spike4b_cancel.json` (commit `650aa6a`). Numbers: [HARDWARE.md](HARDWARE.md). Samples are not calibrated probabilities.

## Phase 3C Baselines, storage, and evaluation (merged on local main as `a73b8c2`)

Plan: the phase 3C evaluation plan. Design: `docs/superpowers/specs/2026-12-07-phase3a-models-design.md` §8.6. Rulings: `docs/superpowers/rulings/2026-12-08-phase3c-rulings.md`.

- **Store and routes (on main):** migration `006_forecasts.sql`, interactive history of 200 rows and 256 MB, evaluations keep the last 10, outcomes joined at read time, `POST /forecasts`, `GET /forecasts`, `GET /forecasts/{id}`, `POST /forecasts/clear`, `POST /evaluations`, `GET /evaluations/{id}`. The Forecast Lab that calls these routes is Phase 3E.
- **Baselines (in code):** `baseline:last`, `baseline:drift`, `baseline:ma`, and `baseline:seasonal` run in process on numpy. Evidence kind is `statistical_estimate`. Spike 6 did not import statsmodels, so smoothing and ARIMA are out (`engine/bench/results/phase3c/spike6_baselines.json`).
- **Walk-forward (merged):** one resumable task, a checkpoint and a stored forecast at every origin, metrics on classified origins, `small_sample` below 20, and `calibrated` left false. A real Kronos walk stays marker `model`. Owner checks: [VERIFICATION.md](VERIFICATION.md).

## Phase 3D Chronos-Bolt adapter (merged on local main as `a9ae7bd`)

Design: `docs/superpowers/specs/2026-12-07-phase3a-models-design.md` section 5.4 and spike 5. Rulings: `docs/superpowers/rulings/2026-12-08-phase3d-rulings.md`.

- **Spike 5 (measured):** Chronos-Bolt small passes. TimesFM 3 does not replace it. CPU peak 543262256 bytes, horizon-48 CPU latency 0.0104 s, both inside the 1 GB and 5 s gates. Evidence: `engine/bench/results/phase3d/spike5_alternative.json`.
- **Adapter (in code):** `chronos-bolt-small` returns the nine trained quantile levels of the close. It does not draw paths and it does not forecast volume. Context cap 2048, horizon cap 64. Catalog `peak_mb` is 648. The engine does not import torch. Owner checks: [VERIFICATION.md](VERIFICATION.md). 16 GB stays an owner check.

## Phase 3E Forecast Lab, Models, and chart overlay (merged on local main as `4360c89`)

Design: `docs/superpowers/specs/2026-12-07-phase3a-models-design.md` section 4 and D3, and `docs/PRODUCT_SPEC.md` §8.4 and §8.5.

- **Screens (merged):** Forecast Lab and Models on the rail. The Lab runs one stored forecast per selected model, draws a close band or the 0.1, 0.5 and 0.9 quantile levels, and can score one walk. Models lists install, load and unload, the pool, and the last stored walks. Walk figures stay uncalibrated. The Asset chart overlay is off until the user turns it on, and it draws one stored forecast for the open dataset. `GET /evaluations` lists the stored walks. Owner checks: [VERIFICATION.md](VERIFICATION.md).

## Phase 3F Closing benchmark (branch `feat/phase3f-close`)

- **Product path (measured):** `engine/bench/phase3_workload.py` posts `POST /forecasts` through the engine, in a temporary data folder, and samples `phys_footprint`. The smoke test is in `make test`. Results: `engine/bench/results/phase3f/workload_economy.json` and `workload_economy_ballast.json`. The JSON `git_commit` is `4360c89` and `git_dirty` is true, because the bench was uncommitted when it ran. Numbers: [HARDWARE.md](HARDWARE.md). This Mac is 18 GB (19327352832 bytes). A 2 GB ballast run is labelled approximated. A real 16 GB machine stays an owner check: [VERIFICATION.md](VERIFICATION.md).
- **Chronos on this path:** the worker environment was ready and the pinned snapshot was not in the local hub caches the bench searches, so that cell is `skipped_no_weights`. Weights were not downloaded. The owner command is in the rulings and in VERIFICATION.



## Phase 4 (branches `feat/phase4a-llm-platform` to `feat/phase4f-close`)

- **4A to 4D done:** LLM platform and Cost Manager, research tools and evidence, orchestrator, validator and report, Research screen, AI settings and usage panel.
- **4E built:** ChatGPT sign-in (opt-in), untested against the live service. **4F:** benchmark `engine/bench/phase4_workload.py`, [PHASE4_REVIEW.md](PHASE4_REVIEW.md), ADR 009.
- Owner checks: [VERIFICATION.md](VERIFICATION.md).
- **4G built:** chart assistant in the Asset view (chat, validated actions with Undo, saved AI drawings, click-to-pin), ADR 010. Owner checks: [VERIFICATION.md](VERIFICATION.md).
