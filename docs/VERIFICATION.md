# Phase 1 verification (M7)

One section per check in design §12 (`docs/superpowers/specs/2026-12-02-quantora-phase1-design.md`). Each records the command, the date, the commit and what was seen. Machine: the owner's Apple Silicon Mac (see `docs/HARDWARE.md`). Branch `feat/phase1-m7`.

## Check 1: lint and tests

- **Command:** `make lint test e2e`
- **Date and commit:** 2026-12-05, `2b1d5df`.
- **Result:** passed, with no warnings.
  - Lint: ruff, ruff format, `mypy --strict`, tsc, eslint, prettier, clippy; generated types fresh.
  - Engine pytest: 598 passed, 4 live tests deselected.
  - App vitest: 448 passed.
  - cargo test: 32 passed, 3 ignored.
  - Playwright e2e: 30 passed, plus 2 screenshot specs.

## Check 2: end to end (2026-12-05, `00db296`)

- **How:** the debug build, launched on an emptied `.dev-data-onboarding`. The owner went through onboarding, entered their Alpaca key in the app's form (the agent never saw it), switched to Sync, added AAPL and SPY (Alpaca) and BTCUSDT (Binance), and synced.
- **What the engine stored** (read from `app.sqlite`'s task table afterwards): 13 tasks, all completed, none failed.

  | Dataset | Bars stored | From |
  |---|---|---|
  | AAPL 1D | 2,747 | 2016-01-04 (Alpaca's start) |
  | AAPL 1h (and 4h), derived from 30m | 44,866 1h, 40,562 4h | 2016-01-01 |
  | SPY 1D | 2,747 | 2016-01-04 |
  | BTCUSDT 1D | 3,397 | 2017-08-17 (Binance's listing) |
  | BTCUSDT 1h | 81,415 | 2018-01-11 |

  Follow syncs for the open chart ran with nothing new to add, as expected.
- **Network:** 509 audited requests, all to allowlisted hosts (`data.alpaca.markets` 415, `data-api.binance.vision` 90, `paper-api.alpaca.markets` 4). One `egress_blocked`: the key check, made while the app was still Offline, refused with `network.blocked`, as designed.
- **The owner saw:** charts render, scrolling back loads older bars, and the Evidence drawer shows source, volume scope and issues.
- **1m** was not synced in this session; the 5-year BTCUSDT 1m sync is covered by checks 4 and 5.

## Check 3: offline

**Pending, owner-run.** The owner chose to move on after check 2 (2026-12-05). What exists so far: the offline `lsof` picture of the debug build in `docs/HARDWARE.md` (loopback only, 2026-12-04), the gateway's offline tests (`engine/tests/net/`), and check 2's one `egress_blocked` refusal while Offline. Still to do: Offline plus relaunch with charts, watchlists, search, import and export; the egress log at 0 since the switch; `nettop`/`lsof` on the app, engine and WebKit processes.

## Check 4: memory

- **Command:** `cd engine && uv run python bench/memory_sync.py --profile economy --symbol BTCUSDT --tf 1m --years 5 --data-dir <tmp>`, with `bench/ballast.py --gb 2` held (check 6).
- **Date and commit:** 2026-12-05, `62b93da`. Apple M3 Pro, 18 GB, macOS 27.2.1.
- **Result:** 2,629,719 rows in 729.7 s. Engine peak `phys_footprint` **302.0 MB** (budget 2,560 MB); DuckDB peak **97.2 MB** (limit 1,024 MB). Within budget. The earlier run without ballast (`f5e0418`, oldest-first sync) peaked at 264.0 MB and 91.2 MB. Details in `docs/HARDWARE.md`.

## Check 5: pressure

- **How:** a standalone engine on a tmp data folder, Economy profile, Sync mode, running a background BTCUSDT 1m sync over 5 years. `engine/bench/ballast.py` processes added memory in steps while a script read `GET /system/status` and `GET /tasks/{id}` every 3 s. Commit `62b93da`, 2026-12-05, the 18 GB reference Mac. Two runs:
  - **Run 1:** 6 GB at once. Normal went **straight to critical** within 60 s (swap Δ 3,822 MB/60 s, compressed Δ 3,279 MB, level 2).
  - **Run 2:** 2 GB, then +1 GB every 45 s, to see each band.

| Run 2 time | Ballast | State | Trigger seen | Task |
|---|---|---|---|---|
| 3 s | none | normal | level 1, no deltas | running |
| 295 s | 7 GB | **elevated** | level 2 (warn), compressed Δ 3,847 MB, swap Δ 498 MB | running, note "batches halved due to memory pressure" |
| 316 s | 7 GB | normal | calm for 8 samples | running |
| 345 s | 8 GB | **critical** | swap Δ 1,261 MB/60 s (over the 1 GB line) | `waiting_resources`, held |
| 417 s | 8 GB still held | normal | swap Δ fell once macOS finished swapping | running; note "held for 73s due to memory pressure" |
| 465–583 s | released | normal | no deltas | running, progress 48% → 72% |

- **Result:** background work slowed (halved batches) at elevated, held at critical, and the task notes say so. Work resumed on its own both times, and the state returned to Normal and stayed there after the release (the rate-based triggers did not stick). Run 1 held for 79 s and resumed the same way. Both engines shut down cleanly (exit 0).
- **Pageouts** stayed at 0/s throughout: on this Mac swap and compression carried the load, so the pageout trigger was not exercised here (it is pinned by `engine/tests/resources/test_pressure.py`).
- **Calibration:** every threshold that the machine could reach fired and cleared, so none changed.
- **The banner:** the app had no pressure banner, only the red "Pressure: critical" in the status bar (seen in the owner's app during run 1). Design §3 asks for a banner at critical, so one was added: `app/src/shell/PressureBanner.tsx`, tested in `shell.test.tsx` ("Pressure banner"). Its eye check in the app runs with Task 10.
- `memory_pressure -l critical` was not used: the ballast drove both states, and that tool squeezes every app on the owner's machine.

## Check 6: approximating 16 GB

The check 4 run held 2 GB of ballast (`engine/bench/ballast.py`: random bytes, every 16 KB page re-written each second, so macOS can neither compress nor quietly swap it), leaving about 16 GB on the 18 GB Mac. The result is labelled "approximated 16 GB"; a real 16 GB machine is still pending (`docs/KNOWN_LIMITATIONS.md`).

## Check 7: data integrity

Each item is pinned by tests that run in `make test` (check 1).

| Item | Tests |
|---|---|
| Quality fixtures are flagged correctly | `engine/tests/data/test_quality.py::test_fixture_flags`, plus the per-rule tests in that file |
| The unfinished candle is never stored | `engine/tests/providers/test_binance.py::test_final_cutoff`, `engine/tests/providers/test_alpaca.py::test_15min_delay` |
| A revised bar is updated and logged | `engine/tests/data/test_bars.py::test_revision_detected`, `engine/tests/data/test_sync.py::test_revision_logged`, `engine/tests/data/test_quality.py::test_revision_issues` |
| Re-syncing the same range creates no duplicates | `engine/tests/data/test_bars.py::test_merge_idempotent`, `::test_large_page_idempotent`, `engine/tests/data/test_sync.py::test_interrupt_resume_equals_uninterrupted` (count = distinct count) |
| Importing over a synced range leaves the provider dataset unchanged, and both can be selected | `engine/tests/data/test_import_export.py::test_import_isolated_from_provider`, `::test_reimport_is_idempotent` |
| Derived 1h volume equals the sum of its 30m bars | `engine/tests/data/test_derive.py::test_derive_1h_volume_sum` |
| Split adjustment scales prices and volume | `engine/tests/data/test_adjust.py::test_aapl_split_2020`, `::test_reverse_split`, `::test_two_splits_compound`, `::test_raw_is_untouched_by_splits`, `engine/tests/api/test_bars_api.py::test_adjust_split_over_the_api` |

Newest-first sync adds two more: the bars either side of a window edge are validated together (`test_sync.py::test_bars_either_side_of_a_window_edge_are_checked_together`), and a resumed walk ends with every bar (`::test_interrupted_backfill_resumes_in_its_window`).

## Check 8: persistence and recovery

### 8.1 Quit and relaunch

Pending: this needs the app on a tmp data folder. The app is single-instance, and the owner's copy was running on `.dev-data-tauri`. It is run with the owner's checks (Task 10).

### 8.2 Engine killed mid-sync (2026-12-05, `2b1d5df`)

- **How:** a standalone engine (`engine/.venv/bin/python -m quantora_engine`, started as the shell starts it: stdin `init`, then `READY port=N`) on a tmp data folder, in Sync mode, with no key. It synced BTCUSDT 1m from Binance, 20 days back.
- **Before the kill:** the task was running with 5,999 bars stored, newest first, from 2026-12-05 17:38 back to 2026-12-01 13:40.
- **`kill -9`:** the engine exited at once (signal 9).
- **Restart on the same folder:** the task was `interrupted`.
- **Resume** (`POST /tasks/{id}/resume`): completed with 28,799 bars from 2026-11-15 17:40 to 2026-12-05 17:38. That is 28,799 minutes, so **0 bars missing**. The engine then shut down cleanly on `shutdown` (exit 0).
- **The app's side** (the supervisor restarts the engine and shows the banner) is pinned by `app/src-tauri/tests/engine_supervisor.rs` (crash restart and backoff) and the shell's engine-down banner tests. The eye check in the app runs with Task 10.

### 8.3 Injected migration failure (2026-12-05, `2b1d5df`)

- **How:** a throwaway copy of the engine package with an extra app migration, `004_m7_fail.sql` (`CREATE TABLE half_done …; THIS IS NOT SQL;`), started on a scratch copy of `.dev-data`. The repository's migrations were not touched.
- **Result:** the engine exited 1, and printed this on stderr:

  ```json
  {"code": "store.migration_failed", "message": "Updating the database to version 4 failed: near \"THIS\": syntax error", "hint": "Your data was left unchanged. A backup was saved at …/app.sqlite.pre-v4.bak."}
  ```

- **The database was untouched:** `app.sqlite` had the same SHA-1 before and after, and `half_done` does not exist.
- **The backup exists:** `app.sqlite.pre-v4.bak`.
- **The error screen:** `app/src/shell/shell.test.tsx` ("store.migration_failed also shows the backup path from the hint") and `engine_supervisor.rs` (a migration failure is final at once, with no restart loop). The eye check in the app runs with Task 10.

## Check 9: UI smoothness

**Pending, owner-run** (Safari Timelines while panning, zooming and switching timeframe and symbol). The launch-to-chart timings from 2026-12-04 are in `docs/HARDWARE.md` (chart interactive 1.61 to 1.88 s, budget 3 s); they were not retaken on the restyled build.

## Check 10: security (2026-12-05, `2b1d5df`)

Run against the owner's debug build, with its engine on `.dev-data-tauri` (pid 81117, port 50287).

- **No secrets in the data folders or logs.** Run over `.dev-data-tauri`, `.dev-data` and `.dev-data-onboarding`, listing matching files only and never printing a match:

  ```bash
  grep -rlaE '\b(PK|AK)[A-Z0-9]{16,}\b' <data>
  grep -rlaE '\b[A-Za-z0-9/+]{40}\b' <data>
  ```

  - The key-ID shape (`PK`/`AK`…) matched nothing.
  - The 40-character shape matched only inside the DuckDB market files (`market.duckdb`, its WAL and backup). These are compressed bar pages.
    - `.dev-data`, which never held a key, has 89 such runs.
    - `.dev-data-tauri` has 7. Without printing them: they are all letters with almost no digits, in binary context, so they are not secret-shaped.
  - `app.sqlite` and `logs/` matched nothing.
  - The owner may run their own exact search in their terminal; the agent never sees the key.
- **`ps -Eww` on the engine:**
  - argv is `python -m quantora_engine`.
  - No Alpaca name or value is in the environment. The only token-named variable was the launching terminal's own `CLAUDE_CODE_MESSAGING_TOKEN`, inherited because the app was opened from that shell; it is not a Quantora secret.
- **Token and Host checks:**

  | Request | Status |
  |---|---|
  | No token | `401` |
  | Wrong token | `401` |
  | Wrong `Host` (`evil.example`) | `403` |

  The plan expected 400 or 421 for the wrong Host. The engine refuses it with 403, which is still a refusal.
- **CSP:** `app/src-tauri/tauri.conf.json` sets `default-src 'self'; connect-src 'self' ipc: http://ipc.localhost http://127.0.0.1:* ws://127.0.0.1:*`, so no remote origin is allowed. Two parts are left for Task 10:
  - The Web Inspector check (`fetch("https://example.com")` refused) is an owner step.
  - The OS-level offline check (`nettop`, `lsof`) belongs with check 3. In Sync mode, `lsof` showed the engine's loopback listener and one HTTPS connection to Binance, as expected.

## VoiceOver and eye checks

**Pending, owner-run:** VoiceOver on Asset, Watchlists and the import wizard; the app-side looks of 8.1 (relaunch), 8.2 (engine-down banner), 8.3 (migration screen) and the pressure banner; and the Web Inspector CSP `fetch` (check 10). Each has tests (named in its section); only the eye check is missing.

## Phase 2A.1 (analysis engine)
The engine-side checks are automated: `make lint test` (the analysis tests under `engine/tests/analysis/` and `engine/tests/api/test_analysis_api.py`, and the benchmark smoke test `engine/tests/bench/test_analysis_bench_smoke.py`), and the benchmark in [HARDWARE.md](HARDWARE.md). **No owner-run checks are needed yet:** nothing in 2A.1 reaches the chart. Owner checks for the indicators on the chart arrive with the plan that draws them.

## Phase 2B.1 (indicator catalogue, engine)
The engine-side checks are automated: `make lint test` (the golden, kernel, registry, service and invalidation tests for the thirteen new indicators under `engine/tests/analysis/`, `engine/tests/api/test_analysis_api.py`, and the benchmark smoke test, which now covers all 22 ids), and the benchmark in [HARDWARE.md](HARDWARE.md). No owner-run checks were needed for the engine; the chart checks are below.

## Phase 2B.2 (indicator catalogue, chart)
Automated: `make lint test` (vitest for placement, displacement, the cloud primitive, the picker and the legend) and `app/e2e/indicators.spec.ts` (keyboard only, adds and removes Ichimoku).

**Pending, owner-run eye check, in both themes (and the colour-blind set):** on a real instrument with the app running, add Ichimoku and Supertrend.
- Ichimoku: the cloud sits between the two spans, tinted rise where span A is above B and fall below, ends at the last bar, and the legend reads "projection beyond the last bar not drawn". The cloud does not hide the candles.
- Supertrend: up segments solid in the rise colour, down segments dashed in the fall colour, and the legend ends with "up" or "down" as you move the crosshair.
- The new sub-panes (ADX, stochastic, CCI and the rest) show their reference lines and are readable at 8 instruments.

## Phase 2C (volume analysis and statistics, engine)
The engine-side checks are automated: `make lint test` (the kernel, registry, service, stats and API tests under `engine/tests/analysis/` and `engine/tests/api/test_analysis_api.py`, and the benchmark smoke test, which covers all 25 ids), and the benchmark in [HARDWARE.md](HARDWARE.md).

**Owner-run checks, on a real instrument with the app running (after the chart tasks land):**
- `relvol_tod` on an intraday timeframe of a liquid equity: the value is about 1 near the open on an ordinary day and clearly above 1 on a news day; the first n sessions show no value.
- `/analysis/stats` on a daily and an intraday range of one instrument: the count of returns, the histogram and the quantiles look plausible for that instrument, `volume_by_time` is absent on daily, and the notes name the volume scope and say OHLCV cannot show the order book.
- A range over 20,000 bars is refused with a plain-language message, not a crash.

**Owner-run checks, chart side (Phase 2C), in both themes and the colour-blind set:**
- Breakout markers: add Breakout participation to a liquid instrument; up breakouts show an arrow up below the bar and down breakouts an arrow down above it, readable without colour, not hiding the candles, and the legend gives the direction and relative volume under the crosshair.
- Divergence markers: add Price-volume flow; divergence arrows sit on the flow line (up below, down above) and are distinguishable by shape alone.
- Statistics tab: open Evidence then Statistics on a daily and an intraday range. The histogram and its table agree; n/a shows for missing numbers; volume by time appears only on intraday; the breakout line reads "n breakouts; x reversed within 20 bars (evidence of past behaviour, not a forecast)"; text is legible and the bars are visible in both themes; switching timeframe or scrolling back refreshes it without showing stale numbers.
- VoiceOver on the tab: the Evidence and Statistics tabs are announced as tabs with their selected state and move with Left and Right; the histogram is announced as an image with its summary, and the table is read row by row.

## Phase 2D.1 (market structure, engine)
The engine-side checks are automated: `make lint test` (the `swing` kernel, levels and MTF unit tests under `engine/tests/analysis/`, the endpoint tests and `test_levels_and_mtf_on_seeded_dataset` in `engine/tests/api/test_analysis_api.py`, and the benchmark smoke test, which covers all 26 ids), and the benchmarks in [HARDWARE.md](HARDWARE.md).

**Owner-run checks, on a real instrument with the app running (after the chart tasks land):**
- `swing` on a daily chart: each marker sits on the pivot bar (k bars before the bar that confirmed it), the newest k bars have no marker yet, and a marker never appears on a bar that is not the highest or lowest of its neighbourhood.
- `/analysis/levels` on a daily and an intraday range of a liquid instrument: the levels sit where price visibly turned more than once, the nearest are listed first, no more than 12, the `held` and `broke` counts are small whole numbers no larger than `tests`, and a range under 2k + 1 bars returns none rather than an error.
- `/analysis/mtf` on an instrument with several timeframes synced: every timeframe shown has its own source; a timeframe with too few bars says so instead of stating a trend; a timeframe not synced is listed as omitted; the sentences describe the numbers and never forecast.
- A range over 20,000 bars on levels is refused with a plain-language message, not a crash.

**Owner-run checks, chart side (Phase 2D.1), in both themes and the colour-blind set:**
- Pivot markers: add Swing pivots to a daily chart; highs are an arrow down above the bar and lows an arrow up below it, each on the pivot bar, readable without colour and not hiding the candles; the legend under the crosshair reads "pivot high ... (confirmed k bars later)" and shows a dash for a pivot not yet confirmed.
- Level lines: turn on Structure; at most 12 lines appear, support solid and resistance dashed, each titled with its side and price, titles legible and not stacked on one another on a short chart; turning Structure off removes them, and switching timeframe or dataset never shows the old dataset's lines.
- Structure tab: the table agrees with the lines on the chart; the history reads "tested n times; held h, broke b (history on this instrument, not a forecast)"; with Structure off the tab says so; a narrow drawer scrolls sideways by keyboard.
- Timeframes tab: one row per timeframe with data, the agreement sentences above and omitted timeframes below, no score or direction column, "Provisional" shown in words, "n/a" for missing numbers.
- VoiceOver: the four tabs are announced as tabs with their selected state and move with Left, Right, Home and End; each panel is reachable with Tab and named by its tab; the tables are read row by row with their column headers.

## Phase 2D.2 (chart patterns, chart side)
The automated parts: `make lint test` (engine), `pnpm -C app test` and `pnpm -C app lint` (`patternLines`, `usePatterns`, the chart's pattern series lifecycle, `StructurePanel`, the toolbar toggle, the layout), and `make e2e` (`app/e2e/indicators.spec.ts` turns Patterns on by keyboard and reads the Structure tab section).

**Owner-run checks, on a real instrument with the app running, in both themes and the colour-blind set:**
- Pattern drawings: turn on Patterns on a daily chart; each detection is a line through its points with a neckline (or three parallel edges for a range or channel), confirmed solid and unconfirmed dashed, the label at the end legible and naming the kind; colour (fall, rise, neutral) is never the only cue; the lines match the rows in the Structure tab; turning Patterns off removes every line and label; switching timeframe or dataset never shows the old dataset's drawings; the candles stay readable under 40 detections.
- Colour-blind mode: down and up patterns differ without relying on the red and green hues (the labels and the table say which).
- Structure tab: the Patterns section lists what is drawn; a kind seen fewer than 20 times shows "Small sample: n seen, fewer than 20"; the history reads "followed / opposed / neither within 20 bars on this instrument (measured history, not a forecast)" and nothing says what price will do; each kind's rule text is shown; the tables scroll sideways by keyboard in a narrow drawer.
- VoiceOver: the Patterns toggle is announced with its pressed state; the Patterns tables are read row by row with their column headers, and the text carries what the drawing shows (kind, status, direction named by the rule, dates, outcome).

## Phase 2D.3 (triangles, wedges, flags, pennants)
The automated parts: `make lint test` (engine: synthetic fixtures, near misses and the random-walk false-positive test), `pnpm -C app test` and `pnpm -C app lint` (`patternLines` for edges and the pole, `StructurePanel` wording).

**Owner-run eye check, on a real daily chart with Patterns on:** the new patterns (ascending, descending and symmetrical triangle, rising and falling wedge, flag, pennant) each draw as two lines through their pivots (a flag or pennant also a short pole line), confirmed solid and unconfirmed or pending dashed, the label at the end naming the kind in words; the lines sit on the pivots they claim; the Structure tab names each one plainly with its bars, widths and pole in ATR; no wording says where price will go; the channel is drawn on far fewer charts than before; the rule text of every kind is shown and read sensibly by VoiceOver.

## Phase 2E (relationships and regimes, chart side)
The automated parts: `pnpm -C app test` and `pnpm -C app lint` (`useRelationships`, `useRegimes`, `RelationshipsPanel`, `RegimesPanel`, `RollingCorrChart`, the drawer tabs, the layout, the workspace wiring) and `make e2e` (`app/e2e/indicators.spec.ts` opens Relationships by keyboard and reads its empty state; **not yet run**: it needs port 1420 free).

**Owner-run checks, on a real instrument with at least one other synced at the same timeframe, in both themes and the colour-blind set:**
- Relationships: with nothing chosen the tab says what to pick and shows no table; choosing an instrument adds it to the list and the tab fills in; the sentence agrees with the matrix cell; a sixth choice is impossible (the picker closes and says why); Remove works by keyboard and focus lands on the picker; reopening the instrument later shows the same choices.
- Equity against crypto on a daily chart: the sentence says "daily returns", the bars-used table shows bars not shared by all, and no number reads NaN.
- Pair block: beta, R², recent and before with their intervals and returns; "not causation" and the independence note are present; a window with too few returns reads n/a.
- Rolling chart: the line is legible in both themes and in colour-blind mode (one series; the axis and the latest value are text), breaks at a missing value, and its values table agrees with the line. Zoom the window or add a bar: the line and table follow.
- Regimes: one sentence per dimension that reads correctly against the chart (trend against the 50-bar average, volatility and momentum percentile, drawdown from the 250-bar high); the four tables and the latest runs agree; a short chart (under 60 bars) says labels start once 60 bars exist; nothing reads as a score, a forecast or a combined state.
- Narrow drawer: matrices, summary tables and the rolling values table scroll sideways or down by keyboard (their regions take focus).
- VoiceOver: six tabs announced with their state (Left, Right, Home and End move); the picker is announced as a combo box with its label, chosen instruments as a list with Remove buttons named "Remove SYMBOL"; the tables are read row by row with their headers; the rolling chart reads its summary and points to the table.

## Traceability (design §13)

| Spec item | Covered by | Evidence |
|---|---|---|
| Desktop shell, navigation | §1, §7; M5–M6 | `app/src/shell/shell.test.tsx`, `app/e2e/keyboard.spec.ts`, `app/src-tauri/tests/engine_supervisor.rs`; check 1 |
| Local database | §5 Storage; M1, M3 | `engine/tests/store/test_duckdb.py`, `test_sqlite.py`; check 8.3 |
| Settings | §7 Settings, §6; M1, M6 | `engine/tests/api/test_settings.py`, `app/src/screens/Settings/Settings.test.tsx` |
| Asset management, watchlists | §5, §7; M3, M6 | `engine/tests/api/test_instruments_api.py`, `test_watchlists.py`, `app/src/screens/Watchlists/Watchlists.test.tsx`; check 2 |
| Historical import, provider integration, sync | §5; M3–M4 | `engine/tests/data/test_sync.py`, `test_import_export.py`, `engine/tests/providers/`; checks 2, 4 |
| Candlestick and volume charts that work offline | §7; check 3 | `app/src/screens/AssetWorkspace/*.test.ts*`; check 2; check 3 **pending (owner)** |
| Secure credential storage | §2 Secrets; check 10 | `app/src-tauri/tests/keychain.rs`, `engine/tests/core/test_control.py`, `test_logging.py`; check 10 |
| Offline functionality | §2 Network modes; check 3 | `engine/tests/net/test_gateway.py`, `engine/tests/test_no_raw_http.py`, `app/src/shared/networkMode.test.tsx`; loopback-only `lsof` in `HARDWARE.md`; check 3 **pending (owner)** |
| Hardware detection | §3; M2 | `engine/tests/hardware/test_detector.py`, `test_probes.py` |
| Resource Manager, configurable profiles | §3; M2, M6 | `engine/tests/resources/test_manager.py`, `test_profiles.py` |
| Background task queue | §4; M2 | `engine/tests/tasks/test_queue.py`; check 8.2 |
| Memory-pressure monitoring | §3; check 5 | `engine/tests/resources/test_pressure.py`, "Pressure banner" in `shell.test.tsx`; check 5 |
| Database memory configuration | §3 Profiles; check 4 | `engine/tests/resources/test_profiles.py`; check 4 |
| System monitor UI | §7; M6 | `app/src/screens/SystemMonitor/SystemMonitor.test.tsx` |
| Data persists between sessions | check 8 | checks 8.2, 8.3; 8.1 app relaunch **pending (owner)** |
| Missing or invalid data handled transparently | §5 Integrity; check 7 | check 7 |
| Large operations don't load everything into memory | §1, §5; check 4 | checks 4 and 6 (peak 302 MB for 2.6M rows) |
| UI stays responsive during background work | §4, §7; checks 5 and 9 | check 5 (work slows and holds, then resumes); check 9 **pending (owner)** |
| No cloud backend | §1; check 10 | check 10; check 2's egress audit (allowlisted hosts only) |

### Live IEX preview

With an Alpaca connection set up in Data → Providers, open a synced AAPL chart in
Sync mode during regular market hours. Check that **Live · IEX** appears with a price,
that the preview candle and the dashed price line move as IEX trades arrive, and that
the chart identifies the saved SIP history as delayed. Try switching from 1m to 4h,
then go Offline and verify that the price and preview clear. Resume Sync and check
that they return without opening another chart.

For the overnight check, turn on **Extended hours** on a 1m stock chart between
21:15 and 04:15 Eastern time on an eligible night. Check that **SIP · 15m delayed**
appears, that the forming candle uses the delayed trade time, and that a completed
candle arrives through auto-sync. During IEX trading hours the preview should show
**Live · IEX**. Switch Offline to check that the preview clears in both sessions.
| §20 documents | §1–§15 | `docs/ARCHITECTURE.md`, `SECURITY.md`, `DATA.md`, `RESOURCE_MANAGEMENT.md`, `MODEL_LIFECYCLE.md`, `DEPENDENCIES.md`, ADRs 001–006 in `docs/adr/` |


## Phase 2A.2 owner checks (pending)
- **e2e (done, 2026-12-06):** `app/e2e/indicators.spec.ts` passes (add SMA and RSI by keyboard, remove RSI, OBV state, reload restores the selection); `keyboard.spec.ts` and `palette.spec.ts` still pass.
- **Eye check:** DEMO 30m with SMA, RSI, OBV in both themes and in colour-blind mode: series separable, legend readable, sub-panes sensible.
- **VoiceOver:** reads the indicator legend (labels and values) and the state messages.
- **Provisional mark:** appears during a history sync and clears after it.
- **Safari Timelines:** the chart with 8 indicators stays smooth (no main-thread task over 50 ms).
- **16 GB Mac:** memory and smoothness with 8 indicators on a large window: pending.

## Phase 2F scanner screen owner checks (pending)
- **Eye check:** the Scanner screen (form, scan in progress, results table, skipped list, empty state) in Dark and Daylight and in colour-blind mode: nothing carried by colour alone, the amber mark on a blank value readable with its sentence.
- **VoiceOver:** reads the results table (column headers, the symbol as the row header, notes as text, "Open AAPL" buttons) and the conditions editor groups ("Condition 1").
- **Rail at the minimum window size (1024 by 680):** all seven entries visible without overflow or scrolling.
- **Real data:** run Unusual volume on a watchlist with at least 60 bars per instrument and open a row in the Asset workspace (the seeded DEMO data is too short, see KNOWN_LIMITATIONS).

## Phase 2F workload owner check (pending)
- **16 GB Mac:** run `cd engine && uv run python bench/phase2_workload.py --profile economy` on a real 16 GB machine (about 2.5 min, tmp folder only, no network). Expect exit code 0 (peak footprint within the 2,560 MiB Economy budget; the 18 GB Mac measured at most 1,101 MiB) and note the scan time and the combined-run figures. Then run a scan on the real library while a chart with 8 indicators is open and check that the chart and the Stats and Levels panels stay responsive.

## Phase 2D.3 fix wave and per-kind switches
The automated parts: `make lint test` (engine: the other-line rule, threshold edges, k = 2 and k = 5 random-walk bounds, no-look-ahead), `pnpm -C app test` and `pnpm -C app lint` (the kind switches, the hook's request and stale-answer guard, the layout), and `make e2e` (`app/e2e/indicators.spec.ts` switches a kind with Space and a group with Enter).

**Owner-run checks, with Patterns on and the Structure tab open:**
- The Pattern kinds section shows four named groups (reversal patterns, triangles and wedges, flags and pennants, ranges and channels), every kind checked on a new instrument; unchecking a kind removes its lines and rows after a moment, checking it brings them back; None on a group clears the group, All restores it; with every kind off the tab says so and nothing is drawn.
- Reload the app: the switches are as left, per instrument (another instrument still starts with all on).
- VoiceOver: each switch reads as a checkbox with its state and its group name; the All and None buttons say which group they act on.
- Wedges are drawn in the quiet colour (not red for a rising wedge); the table header reads "Side the rule watches"; the history table's last-but-one column counts the detections whose other line broke first.

## Phase 3A owner checks

- Install a model in Sync, and see the offline refusal with the placement hint.
- `nettop` or `lsof` on a worker while it runs shows no network.
- Memory returns after unload.
- A 16 GB Economy run is still an owner check. The spike did not measure context 512 horizon 120.

## Phase 3B owner checks

Pending, owner-run. Measurements already on disk were made on an Apple M3 Pro, 18 GB (19327352832 bytes), macOS 27.2.1. This is not a 16 GB machine. The 16 GB Economy claim stays budget-argued from those peaks. The real 16 GB run remains an owner check. Weights were not downloaded for the measurements. The cache used was `QUANTORA_HF_CACHE=/tmp/quantora-phase3a-kronos-R7t7/hf/hub`. Numbers: [HARDWARE.md](HARDWARE.md). Samples are not calibrated probabilities.

- Run `make setup-models` from the repo root (this uv install uses the network and sits outside the gateway). The stamp `engine/workers/kronos/.venv/.quantora-lock-sha` should equal the SHA-256 of `engine/workers/kronos/uv.lock` (`80dbd22f4a3b9d8f18b1996e4aeafcc9c6d6c40ff2f83a76730a9868cf910278` on the recorded lock).
- `cd engine && QUANTORA_HF_CACHE=<hub dir> uv run pytest -m model -q` (the marker is excluded from `make test`).
- MPS check: `POST /models/kronos-base/load` with `{"backend": "auto"}` and read the backend on the status (MPS when the device is available). Load again with `{"backend": "cpu"}` and compare a seeded draw. On the 18 GB machine, seeded repeats match inside one backend, and CPU differs from MPS (max abs 48170.8; `engine/bench/results/phase3b/spike3_contract.json` key `f_seed`, commit `988d81d`).
- While a forecast runs, `lsof -a -i -P -n -p <worker pid>` (and `nettop -p <pid> -L 1`) shows no non-loopback socket.
- After unload, the worker pid is gone, so `footprint` of that pid is gone. On the 18 GB machine a clean exit of `cpu-c128-h1-b1` left the pid gone (`engine/bench/results/phase3b/spike2_memory.json` key `memory_returned`, commit `988d81d`).
- Real 16 GB Economy run at context 512, horizon 120. Not run on this 18 GB Mac. The budget argument uses the 18 GB cells in [HARDWARE.md](HARDWARE.md), including Economy's pass at batch 5 on CPU (peak 692553312 bytes) and MPS (peak 2155366032 bytes). A budget argument is not a 16 GB measurement.
- `make e2e` was not run. Port 1420 is the user's dev app. Skip `make e2e` when port 1420 is in use.

## Phase 3C owner checks

Spike 6 did not import statsmodels (`engine/bench/results/phase3c/spike6_baselines.json`, status `not_run`). Smoothing and ARIMA are not in the engine. The four numpy baselines are last, drift, moving average, and seasonal naive.

- `cd engine && uv run --with statsmodels python bench/phase3c/spike6_baselines.py` when the wheel is already cached. That command is not part of `make test`.
- `POST /forecasts` with `baseline:last` on stored bars, then `GET /forecasts/{id}`. Change a future bar and read the forecast again: the joined close changes and the stored array does not.
- `POST /evaluations` with `baseline:drift`. The finished evaluation stays uncalibrated, and fewer than 20 classified origins is `small_sample`.
- `POST /forecasts/clear` removes interactive rows, writes an audit row, and leaves evaluation rows.
- `cd engine && QUANTORA_HF_CACHE=<hub dir> uv run pytest -m model -q` still covers the Kronos walk. The marker stays out of `make test`.

## Phase 3D owner checks

Spike 5 passed Chronos-Bolt small on this Mac (macOS 27.2.1, arm64). The file is `engine/bench/results/phase3d/spike5_alternative.json`. The gate is 1 GB and 5 seconds. The measured CPU peak is 543262256 bytes and the measured horizon-48 latency is 0.0104 seconds. 16 GB was not measured. That check stays with the owner.

- `make setup-models` from the repo root. The stamp `engine/workers/chronos/.venv/.quantora-lock-sha` should equal the SHA-256 of `engine/workers/chronos/uv.lock` (`9ca14e39fa36442ff16519b178603a93116085be854f4afe85a12d1928e7a658`).
- Place `amazon/chronos-bolt-small` revision `772f3d25d38aec6d914c8949dab4462e2d46f5d8` in a hub cache. Do not download it from the test. Then `cd engine && QUANTORA_HF_CACHE=<hub dir> HF_HUB_OFFLINE=1 uv run pytest tests/models/real/test_chronos_worker.py -m model -q`.
- Load `chronos-bolt-small` and forecast a short close. The stored row is distribution `quantiles`, channel `close`, shape `[9, H, 1]`. A context of 2049 bars is `models.context_too_long`. A horizon of 65 is refused. Kronos still refuses 513 bars.
- A 16 GB Economy run of this model is still an owner check. The 1 GB gate was measured on this machine, not on a 16 GB machine.

## Phase 3E owner checks

The Lab, the Models screen, and the chart overlay are in the app. Port 1420 is the user's dev app. Do not start a second app on that port.

- Open Forecast Lab. Run `baseline:last` on a stored dataset with a short context. The chart shows a median close. A context longer than the stored bars stays in the field and the run stays disabled until you lower it.
- Run `chronos-bolt-small` on a short close. The chart labels 0.1, 0.5 and 0.9 as quantile levels of the close, and it draws no candles. A Kronos run on the same chart draws a median and a high and low close, and the agreement sentence is on screen.
- Compare with recorded closes with an as-of time in the past. The walk stays uncalibrated. Fewer than 20 classified origins says so.
- Open Models. A loaded Kronos or Chronos row shows MPS or CPU. Install, load and unload match the row's state.
- On the Asset chart, Forecast is off. Turn it on and pick a stored forecast for that instrument, timeframe and source. The lines sit past the last bar. A forecast for another timeframe stays out of the list.
- `GET /evaluations` returns the stored walks, newest first, without the forecast arrays.

## Phase 3F owner checks

The product-path bench is `engine/bench/phase3_workload.py`. The smoke test is in `make test` and runs baselines only. The recorded Economy file is `engine/bench/results/phase3f/workload_economy.json`. Its `git_commit` is `4360c892ccbac21bf8fa0b683b4117ee7e4ed0b4` and `git_dirty` is true. This Mac has 19327352832 bytes. That is not a 16 GB machine.

- Baselines, already recorded: `cd engine && uv run python bench/phase3_workload.py --profile economy --out bench/results/phase3f/workload_economy.json`.
- Weights, when the worker environment and the pinned snapshots are already on disk: `cd engine && QUANTORA_HF_CACHE=<hub dir> HF_HUB_OFFLINE=1 uv run python bench/phase3_workload.py --profile economy --weights --out bench/results/phase3f/workload_economy.json`. Do not download. On the recorded run, Kronos ran (CPU worker peak 657278344 bytes, MPS worker peak 983238480 bytes, context 256, horizon 12, one sample) and Chronos was `skipped_no_weights` because that snapshot was not in the caches the bench searches.
- Ballast, already recorded, and labelled approximated: `cd engine && uv run python bench/phase3_workload.py --profile economy --ballast-gb 2 --out bench/results/phase3f/workload_economy_ballast.json`. The 2 GB hold is in the engine process. It is not a 16 GB measurement.
- `make setup-models` from the repo root. Then `cd engine && QUANTORA_HF_CACHE=<hub dir> uv run pytest -m model -q`. The marker stays out of `make test`.
- A real 16 GB Economy run of Kronos at context 512, horizon 120, and of Chronos-Bolt, is still an owner check. A budget argument and a ballast run are not that measurement.


## Phase 4 owner checks

- Run `cd engine && uv run python tests/live/openai_live_check.py` in your own terminal. It prompts for the key. Then pick tier models and copy prices into Settings -> AI.
- In Hybrid mode, ask a question on the Research screen and compare the cost shown with the Cost Manager and your OpenAI usage page.
- Offline: ask again. The report must be labelled local and no connection may open (Little Snitch or `nettop`). In Sync mode the AI line must say Hybrid is needed.
- Set a tiny cap and confirm a run falls back to the local report with the refusal shown.
- Run `cd engine && uv run python bench/phase4_workload.py --profile economy --out bench/results/phase4f/workload_economy.json` (baselines only is recorded). With weights installed, check one resident model at a time on a 16 GB Mac.
- ChatGPT sign-in: in Hybrid mode choose ChatGPT in Settings -> AI, sign in, then enter model ids for both tiers (use the models your plan offers). Ask a question on Research. Check: the report is AI-written, usage shows tokens not dollars, Quit and reopen keeps you signed in, Sign out removes the Keychain items `chatgpt.*`, and Sync mode refuses the sign-in.
- VoiceOver on the Research screen; check the layout in the running app (not covered by Vitest).

## Phase 4G owner checks (chart assistant)

- In Hybrid mode open an asset, open the Assistant tab and ask "Add RSI and mark the key levels". Check: RSI appears, levels are drawn and labelled "AI-drawn", each action has Undo, "Undo all" works, and quitting and reopening keeps the drawings.
- Click a bar on the chart, then ask "What happened here?". The tab shows the pinned time and price.
- Ask for a forecast. Nothing starts until you click "Run forecast".
- With "confirm each run" on, the first message shows what would be sent and waits; the second does not ask again.
- Sync and Offline: the tab says why AI is off and sends nothing.
- Live ChatGPT backend: the first turn proves the strict schema is accepted (otherwise Auto falls back to the API key and says so).
- VoiceOver on the Assistant tab; light and dark themes; the layout in the running app.
