# Phase 2 review (2A to 2F)

This is a whole-of-Phase-2 review against `docs/PRODUCT_SPEC.md` §7.3 to §7.9 and §8.6, written after 2F (research scanner and workload benchmark) on branch `feat/phase2f-scanner` at `4486f56`. It was written from the code and docs at that commit. The 2F branch findings and fix-wave list are in `.superpowers/sdd/2026-12-08-phase2f-scanner/final-review.md`; they are referred to here as "2F I1" to "2F I5". All five, the `reused` flag and the interrupted-scan sentence were addressed in the 2F fix wave that followed this review (see PROGRESS.md); the text below describes the branch as it was at `4486f56`.

How to read the status column:
- **done** means a shipped endpoint and/or screen covers the bullet.
- **partly** means part of the bullet is covered and the line says what is missing.
- **deferred** means it is planned for a later phase.
- **out of scope** means the data or the product rules exclude it.

## Summary

- The analytical core asked for in §7.3, §7.7 and §8.6 is built. That covers all 22 indicators the spec names (plus `relvol_tod`, `pv_flow`, `breakout` and `swing`), the multi-timeframe summary and the local batch scanner. It is built under one evidence model: `calculated` evidence, flags kept and never fixed, provisional marking and notes. Nothing blends evidence into a score.
- §7.4 is covered as measurements (relative volume, price–volume divergence, breakout participation, how often breakouts reversed). It deliberately has no "trap" labels. §7.6 has four of the seven shape families; triangles, flags and wedges are deferred to 2D.3. §7.8 has six of the eight regimes, while liquidity stress is out of scope and forecasting-by-regime waits for Phase 3. §7.9 has correlation and its changes but no sector or macro data.
- The honesty audit found **no forecast, buy, sell, avoid, trap or causal wording** in engine responses, UI strings or docs. Three wordings sit at the edge: the pattern status "Confirmed", the columns "Favourable move" and "Adverse move", and the MACD output name `signal`. Two benchmark claims in HARDWARE.md are wrong or unsupported (2F I3, I4).
- The resource rules hold on every analysis path. Every heavy path takes a lease, background work halves under pressure and holds at critical, and inline paths are capped at 20,000 bars. The workload benchmark peaked at 1,101 MiB against Economy's 2,560 MiB budget on an 18 GB Mac. Two weak spots: one 5-year 1m chart with 8 heavy indicators fills about 94 % of the Economy analysis cache, and the 16 GB claim is still argued from budgets.

## (a) Coverage

### §7.3 Technical analysis

Registry: `engine/quantora_engine/analysis/registry.py` and `GET /analysis/indicators`. Definitions are in `docs/ANALYSIS.md` §Indicators; the chart is `app/src/screens/AssetWorkspace/`. Every indicator below is computed through `POST /analysis/series` (chunked, cached).

| Bullet | Status | Pointer / note |
|---|---|---|
| SMA | done | `sma` |
| EMA | done | `ema` |
| MACD | done | `macd` (`macd`, `signal`, `hist`) |
| ADX | done | `adx` (`adx`, `plus_di`, `minus_di`) |
| Supertrend | done | `supertrend`; chart splits up/down by dash and colour |
| Ichimoku Cloud | done | `ichimoku` (unshifted in the engine; the chart displaces it; no projection past the last bar, KNOWN_LIMITATIONS) |
| RSI | done | `rsi` |
| Stochastic RSI | done | `stochrsi` |
| Stochastic Oscillator | done | `stoch` |
| Rate of Change | done | `roc` |
| CCI | done | `cci` |
| Williams %R | done | `willr` |
| ATR | done | `atr` |
| Bollinger Bands | done | `bbands` |
| Historical volatility | done | `hv` (fixed bars-per-year annualisation; approximate across sessions, KNOWN_LIMITATIONS) |
| Keltner Channels | done | `keltner` |
| OBV | done | `obv` (restarts after missing volume) |
| VWAP | done | `vwap` (intraday only, session-anchored) |
| Relative Volume | done | `relvol`, plus `relvol_tod` (time-of-day) |
| Money Flow Index | done | `mfi` |
| Accumulation/Distribution | done | `ad` |
| Chaikin Money Flow | done | `cmf` |
| Correlated indicators are not counted as independent evidence | partly | Every indicator carries a `cluster` (trend_following, oscillator, volatility_band, volume_flow), and the picker shows it (`IndicatorPicker.tsx:49`). Nothing anywhere adds indicators up into evidence (no score), so nothing double-counts. There is no explicit "these overlap" warning when two indicators of one cluster are chosen. |
| Incremental and cached computation | done | 4,096-bar chunks with carried state and a fingerprint chain (`analysis/chunks.py`, `analysis/cache.py`, ADR 007, ANALYSIS.md §Chunks). Appended bars restale one or two chunks. Capped LRU cache. |

### §7.4 Volume analysis and market traps

| Bullet | Status | Pointer / note |
|---|---|---|
| Whether volume supports a price movement | done | `pv_flow` (`flow`, `div`) and `relvol`; Statistics tab |
| Whether a breakout has meaningful participation | done | `breakout` (`value` = relative volume on breakout bars); the scanner preset "Breakout with participation" |
| Rising prices with declining volume | done | `pv_flow.div` (−1 when the close rose while flow ≤ 0) |
| Falling prices with unusual volume | partly | Expressible with scanner conditions (`ret_1`/`ret_5` ≤ x and `rel_volume` ≥ y) and visible with `relvol` on the chart. There is no dedicated measure or view. |
| Volume differs significantly from history | done | `relvol`, `relvol_tod`, `volume_by_time` in `POST /analysis/stats`, scanner `rel_volume` |
| Whether previous breakouts subsequently failed | done | `POST /analysis/stats` breakouts: `reversed_*`, and the median relative volume of held against reversed (`analysis/stats.py`) |
| Volume indicators contradicting price | done | `pv_flow.div`; OBV, A/D and CMF on the chart. The user does the comparison. |
| Bull traps / bear traps | out of scope (by rule) | Not labelled on purpose. The spec forbids presenting patterns as confirmed outcomes, and a "trap" is only known afterwards. Reversed breakouts are counted instead (ANALYSIS.md §Chart: "No label says 'trap'"). |
| False breakouts | partly | Counted historically as "reversed within n bars" (stats). The current bar is never classed. |
| Volume divergence | done | `pv_flow.div` markers on the flow pane |
| Accumulation-like / distribution-like patterns | partly | `ad`, `cmf` and `obv` lines exist. No rule names an accumulation or distribution pattern. That is a deliberate choice: no defined, testable rule yet. |
| Liquidity-related anomalies | partly | Zero and missing volume and outliers are flagged in `data_issues` (`data/quality.py`). There is no spread or depth data, so liquidity proper is out of scope. |
| Explain evidence and limits; no confirmed future outcomes | done | Evidence notes on every endpoint ("describes what happened, not what will happen", `analysis/stats.py:41-42`); UI copy "evidence of past behaviour, not a forecast" |
| Volume analysis independent of Kronos | done | No model code exists; volume analysis is plain kernels |

### §7.5 Market microstructure

The section is about "future versions". Phase 2 has OHLCV only.

| Bullet | Status | Pointer / note |
|---|---|---|
| Order book depth; bid/ask spreads; trading imbalance | out of scope | No data source (Alpaca free plan, Binance klines) |
| Volume profiles | deferred | Not built. `volume_by_time` is by time of day, not by price. A price-bucket profile from OHLCV would have to be labelled estimated. |
| Cumulative Volume Delta | out of scope | Needs trade-side data; candles cannot give it honestly |
| Open interest; funding rates; liquidation data | deferred | Would need new Binance futures endpoints through the gateway allowlist |
| Measured vs candle-estimated information is distinguished | done | Evidence kind is computed (`observed` for provider bars, `calculated` for analysis, `derived:` sources). `volume_scope` on every result. |
| No order-book or intent claims from OHLCV | done | Notes on stats, levels and patterns: "Open, high, low, close and volume cannot show order-book activity or who traded" |

### §7.6 Pattern recognition

`POST /analysis/patterns` (`analysis/patterns.py`, definitions version `2d.2`). Chart toggle "Patterns"; the tables are in the Structure tab.

| Bullet | Status | Pointer / note |
|---|---|---|
| Head and shoulders | done | `head_shoulders` |
| Inverse head and shoulders | done | `inverse_head_shoulders` |
| Double tops and bottoms | done | `double_top`, `double_bottom` |
| Triangles | deferred | 2D.3. They need fitted trendlines on pivots (2D design §2 non-goals). |
| Flags | deferred | 2D.3 |
| Wedges | deferred | 2D.3 |
| Consolidation ranges | done | `range` |
| Trend channels | done (weak) | `channel`, but the R² ≥ 0.6 rule matches about 87 % of random-walk bars, so its history is a base rate (KNOWN_LIMITATIONS; owner sign-off pending) |
| Historical breakout and reversal patterns | done | `breakout` kernel, stats reversals, pattern confirmation and outcome |
| Mathematical methods, not LLM screenshots | done | Fixed numeric rules on `swing` pivots and ATR |
| Transparent definitions and measurable history | done | `rules` text per kind, `history` (followed / opposed / neither, medians, `small_sample` under 20), no look-ahead (ANALYSIS.md §Patterns) |

### §7.7 Multi-timeframe analysis

| Bullet | Status | Pointer / note |
|---|---|---|
| Weekly, daily and hourly trends may differ; a shorter timeframe may show rising volatility | done | `POST /analysis/mtf` (`analysis/mtf.py`): trend, ADX, RSI zone, ATR % and percentile, range position, relative volume per timeframe; Timeframes tab |
| Explain differences rather than one direction | done | `agreement` sentences list groups ("A and B trends are up; C trend is down"); no combined score or direction column |

### §7.8 Market regime detection

`POST /analysis/regimes` (`analysis/regimes.py`, `2e`). Regimes tab.

| Bullet | Status | Pointer / note |
|---|---|---|
| Trending markets | done | trend `up` / `down` |
| Sideways markets | done | trend `sideways` |
| High-volatility / low-volatility markets | done | volatility `high` / `low` (ATR % percentile over the trailing 250 bars) |
| Strong momentum periods | done | momentum `strong_up` / `strong_down` (ROC(12) percentile) |
| Liquidity-stressed markets | out of scope | OHLCV cannot show liquidity stress; not offered, and the API says so (ANALYSIS.md §Regimes) |
| Market corrections | done | drawdown `correction` (≥ 10 % below the 250-bar high close) |
| Recovery periods | done | drawdown `recovery` |
| Forecasting performance evaluated per regime | deferred | Phase 3 (no forecasts exist yet). The regime labels are causal (no look-ahead, tested by truncation), so they are ready to be joined to forecasts. |

### §7.9 Cross-market analysis

`POST /analysis/correlation` (`analysis/relationships.py`, `2e`). Relationships tab. Scanner `corr_change`.

| Bullet | Status | Pointer / note |
|---|---|---|
| Assets compared with market indices | partly | Any instrument can be the comparison or benchmark, and an index ETF (for example SPY) works. There is no index data proper, and the benchmark is "the first chosen" with no chooser. |
| Company vs its sector | deferred | No sector classification in the instrument data |
| Correlations between asset classes | done | Equity–crypto alignment on session dates (1D/1W/1M) and exact open times intraday; equity 1h/4h never align with crypto (documented) |
| Economic conditions vs markets | deferred | No macro data source |
| Changes in observed correlations | done | `pair.recent` against `prior` with Fisher-z intervals, `rolling`, scanner `corr_change` / `abs_corr_change` |
| Correlation distinguished from causation | done | Notes and UI: "Correlation is not causation"; intervals flagged as too narrow (independence assumption) |

### §8.6 Research scanner

`POST /analysis/scan` and its runs and features routes (`analysis/scan.py`, `analysis/scan_task.py`). Scanner screen `app/src/screens/Scanner/`.

| Bullet | Status | Pointer / note |
|---|---|---|
| Unusual volume | done | `rel_volume`; preset "Unusual volume" (≥ 2) |
| High volatility | done | `atr_pct`, `atr_percentile` (0 to 1); preset ≥ 0.9 |
| Significant historical price changes | done | `ret_1`, `ret_5`, `ret_20`, `abs_ret_5`, `dist_high_250_pct`, `dist_low_250_pct` |
| Technical indicator conditions | partly | A fixed feature set (RSI, ADX, close against SMA(50), breakout, ATR). The other registry indicators (MACD, stochastic, CMF and so on) are not scannable. |
| Changes in company fundamentals | out of scope | No fundamentals data (design non-goal) |
| Correlation changes | done | `corr_change`, `abs_corr_change` against a benchmark; preset "Correlation break" |
| Scanning happens locally | done | Reads local datasets only; never syncs; no network path (`test_scan_makes_no_network_calls`) |
| Large scans in batches, not all in memory | done | Batches of 8 (4 under pressure) with one instrument's 400 bars resident; tested behaviourally; up to 2,000 instruments |
| Observations, not trading instructions | done | Copy "Observations on the latest data; they describe the past and are not recommendations."; no score; a forbidden-words test on the screen |

Known 2F defects that affect this section are in the fix wave: `stale_bars` is wrong under regular sessions (2F I1), and `<`/`<=` presets sort weakest-first, so a 500-row truncation drops their most extreme matches (2F I2).

## (b) Evidence-honesty audit

**Method.** Case-insensitive grep for `will`, `buy(s)`, `sell(s)`, `avoid`, `signal(s)`, `trap(s)`, `bullish`, `bearish`, `cause(s|d)`, `predict*`, `forecast*` and `confirmed` over:
- `engine/quantora_engine/analysis/` and `api/routes/analysis.py` (every response note and error string);
- `app/src/screens`, `app/src/shell` and `app/src/shared` (tests and fixtures excluded);
- `docs/*.md`.

Each hit was then read in context. Nothing was changed.

**No forbidden claims found.** Every occurrence is a negation, a code identifier or a standard indicator name:
- `will`:
  - `analysis/stats.py:41-42` "this describes what happened, not what will happen" (a negation);
  - `StructurePanel.tsx:208` and `AssetWorkspace/index.tsx:765` are code comments, not rendered text;
  - `PRODUCT_SPEC.md:676` is the spec's own negated example.
- `predict*` / `forecast*`: all negations:
  - `levels.py:46` "they are not predictions";
  - `mtf.py:41` "not predictions and not a combined signal";
  - `patterns.py:124` "not predictions";
  - `StatsPanel.tsx:284` "(evidence of past behaviour, not a forecast)";
  - `StructurePanel.tsx:335, :386` "(measured history, not a forecast)";
  - `EvidenceDrawer.tsx:801` "Not a signal."
- `cause`: only `relationships.py:3` "Nothing here shows cause", and the note "Correlation is not causation: a high value does not mean one instrument moves the other." (`relationships.py:49`). Regimes notes say the summary returns are of the labelled bars, "partly what produced the label, not what followed it" (ANALYSIS.md §Regimes).
- `buy`, `sell`, `avoid`: only in ANALYSIS.md:211 and :230, both stating that the scanner has none. The Scanner test enforces their absence (`Scanner.test.tsx:499-502`).
- `trap`: ANALYSIS.md:277 "No label says 'trap'". PROGRESS.md:28 "traps focus" means the UI focus trap.

**Borderline wording (listed, not fixed):**
1. **"signal" as the MACD output.** `registry.py:155-156` (`macd.signal`), the chart line style (`Chart.tsx:416-421`), ANALYSIS.md:23 and :58. It is the textbook name of the line, but the column `macd_12_26_9.signal` and the legend may read as a trading signal to a newcomer. Consider labelling it "signal line (EMA of MACD)" in the legend. The many `signal` hits in hooks are `AbortSignal`.
2. **Pattern status "Confirmed".** `StructurePanel.tsx:203` and the column header at `:354` (the chart draws confirmed patterns solid and labels only the unconfirmed and pending ones in words). It means "a close went through the neckline" (ANALYSIS.md §Patterns), not a confirmed outcome. The table's history sentence says "not a forecast", but the status cell itself has no definition. Suggest "Neckline broken" or a footnote.
3. **"Favourable move" / "Adverse move".** `StructurePanel.tsx:356-357`. These are trading-perspective words, measured in the direction the rule names. "Move in the rule's direction" and "Move against it" would be neutral.
4. **Scanner `atr_percentile` is 0 to 1 while MTF and Regimes report 0 to 100** under the same name (KNOWN_LIMITATIONS). This is not dishonest, but it invites misreading.
5. **Docs claims that are not supported** (2F I3, I4):
   - HARDWARE.md:115 calls a non-existent discrepancy "not investigated" and misplaces the "batches halved" note.
   - HARDWARE.md:116 says "no request starved" without the stated multiple that design §6 requires (the worst single request was 11.5x its solo median, about 0.2 s absolute).
6. **The e2e assertion** that claims to check DEMO's skip reason matches only by joining two paragraphs (2F I5). The engine's real sentence is never asserted.

## (c) Resource audit

The rules come from CLAUDE.md and RESOURCE_MANAGEMENT.md: every heavy job runs under a lease; background work halves `batch_rows` under elevated pressure and holds at critical; interactive leases never shrink or hold; footprint is `phys_footprint`, never RSS; inline paths are bounded.

| Path | Lease | Pressure behaviour | Bound | Verdict |
|---|---|---|---|---|
| `POST /analysis/series` inline | interactive, `estimate()` (32 MB floor) | none (interactive) | ≤ `batch_rows` uncached rows (50k Economy), 20,000-bar window | ok |
| `compute_analysis` task | background, `estimate()` | halves chunks per batch; holds at critical at checkpoint | per batch | ok (2A rulings R4, R5) |
| `/analysis/stats`, `/levels`, `/patterns`, `/regimes` | interactive, 32 MB floor | none | 20,000 bars, checked before the lease | ok |
| `/analysis/mtf` | interactive, nominal estimate | none | 400 bars × at most 9 timeframes | ok |
| `/analysis/correlation` | interactive, estimate sized for one instrument | none | ≤ 12 × 20,000 bars of (ts, close), about 4 MB | ok (estimate is nominal but far above use) |
| `scan_run` task | one background 32 MB lease for the run; batch size from `lease.batch_rows` before each batch | 8 → 4 at elevated; hold at critical at the per-batch checkpoint; pause releases the lease | one instrument's ≤ 400 bars resident; hits capped at 500 | ok. The deviation from "lease per batch" is accepted (2F review); on Economy a scan delays background chart computes for its whole run. |
| `prepare` (scan request) and `GET /analysis/scan/runs*` | none | n/a | metadata queries; ≤ 500 hits per run | ok (light) |
| Analysis cache | n/a | n/a | LRU to 90 % of 512 MiB / 1 GiB / 2 GiB (logical bytes; file about 45 % larger) | see below |

**Cache cap behaviour.** In the 2F benchmark, one 5-year 1m series (2.6M bars) with the 8 heaviest indicators left the cache at 481.7 of 512 MiB on Economy, about 94 %, with no eviction during that workload. A second large 1m series will evict about half of the first when viewed. This is documented ("Two large 1m datasets thrash the Economy analysis cache", KNOWN_LIMITATIONS), and the cost is recomputation time, not correctness (`CacheEvicted` retries, then a plain 409). The cap is logical, and on disk it is about 742 MiB at the Economy cap.

**Workload benchmark** (`engine/bench/phase2_workload.py`, `docs/HARDWARE.md`; Apple M3 Pro, 18 GB, offline, tmp folder):

| | Economy runs 1 / 2 / 3 | Balanced |
|---|---|---|
| Whole-run peak `phys_footprint` (budget) | 612 / 985 / 1,101 MiB (2,560) | 1,088 MiB (3,072) |
| Scan, 500 instruments × 1D, cold | 4.7 / 4.8 / 4.8 s, peak 198–371 MiB | 5.3 s |
| Scan after one appended bar | 4.5 / 5.1 / 5.1 s | 8.0 s (batches halved to 4 under elevated pressure: 113 batches against 63) |
| Chart workload alone (8 indicators, 20k-bar window of 2.6M 1m bars, cold) | 31.3–33.1 s | 32.4–34.4 s |
| Interactive requests alone | stats 12 ms, levels 12–14, patterns 19–21, MTF 17–20, correlation(6) 59–66 | similar |
| Combined: scan / chart | 6.1–6.2 s / 42.5–50.4 s (chart `waiting_resources` for the whole scan, one background slot) | 7.1 s / 39.3 s (concurrent) |
| Requests during the tasks, median × solo | 1.04–1.39 | 1.2–1.5 |
| Worst single request × solo median | up to 11.5 (≤ about 0.2 s absolute) | up to 9.8 |
| Pressure | `elevated` in 1 of 3 runs, never `critical`, no hold | `elevated` 287 of 568 samples |

Reading:
- Peaks are within budget by more than 2x.
- The peak varies by about 500 MiB between identical runs. The variation sits in the chart scenario and was not investigated.
- The combined chart slowdown of 10 to 18 s coincides with about 210 back-to-back request rounds competing for DuckDB's 2 threads. That is plausible but untested.
- No starvation criterion was stated (2F I4).
- The 16 GB claim is argued from budgets (engine ≤ 2.5 GiB plus 5 GiB of headroom). The WebView and Tauri processes are not in this benchmark, so a real 16 GB run remains an owner check.

**Earlier Phase 2 benchmarks** (HARDWARE.md) cover the 2A chart bench, the 2D levels and patterns timings and the 2E correlation and regimes timings on 20,000 random-walk bars. They are inline-bounded and were not re-run here.

## (d) Owner checks, consolidated

Each item is from `docs/VERIFICATION.md` or a rulings file. None has been done unless marked otherwise.

**Phase 1 (M7), still pending**
1. Check 3: offline on a relaunch, `nettop`/`lsof` showing loopback only.
2. Check 8.1: app relaunch persistence (needs a tmp data folder).
3. Check 9: Safari Timelines while panning, zooming and switching timeframe and symbol (no main-thread task over 50 ms).
4. VoiceOver on Asset, Watchlists and the import wizard.
5. Eye checks of the relaunch, engine-down banner, migration screen and pressure banner.
6. Web Inspector CSP `fetch` refused (check 10).

**Phase 2 eye and VoiceOver checks** (both themes and colour-blind mode unless noted)

7. 2A.2: DEMO 30m with SMA, RSI and OBV; VoiceOver reads the legend and state messages; the provisional mark appears and clears; Safari Timelines with 8 indicators.
8. 2B.2: the Ichimoku cloud and legend; Supertrend solid and dashed; the new sub-panes' reference lines.
9. 2C:
   - `relvol_tod` plausibility on a liquid equity;
   - stats plausibility (daily and intraday), and the 20,000-bar refusal;
   - breakout and divergence markers by shape;
   - the Statistics tab and VoiceOver on it.
10. 2D.1:
   - swing markers on the pivot bar;
   - levels plausibility;
   - MTF omitted and too-few-bars wording;
   - level lines and the Structure tab;
   - the Timeframes tab;
   - VoiceOver on the four tabs.
11. 2D.2:
   - pattern drawings (solid for confirmed, dashed otherwise, labels, removal on toggle and dataset switch);
   - colour-blind distinction;
   - the Patterns section and small-sample text;
   - VoiceOver on the toggle and tables.
12. 2E:
   - Relationships picker flow and cap of 5;
   - equity against crypto daily;
   - pair block wording;
   - rolling chart and its table;
   - Regimes sentences and tables;
   - narrow drawer scroll;
   - VoiceOver on six tabs, the combobox and Remove buttons.
   - VERIFICATION.md:208 still says the 2E e2e step is "not yet run". S2 reports that `make e2e` passed in full (32 + 2) on this branch, so update that line once confirmed.
13. 2F screen:
   - the Scanner in both themes and colour-blind mode;
   - VoiceOver on the results table and the condition groups;
   - **the rail at 1024 × 680 with seven entries** and no overflow;
   - a real-data run of Unusual volume on a watchlist with 60+ bars, and Open into the Asset workspace.

**16 GB Mac runs**

14. 2A.2: memory and smoothness with 8 indicators on a large window.
15. 2F: `cd engine && uv run python bench/phase2_workload.py --profile economy` exits 0 on a real 16 GB Mac. Then scan the real library while a chart with 8 indicators is open, and check that the Stats and Levels panels stay responsive.

**Sign-offs on rulings** (owner decisions, not checks)

16. **A single Patterns toggle** for all six kinds instead of per-kind toggles (2D.2 ruling I4, a departure from binding design §6).
17. **The loose channel rule** (R² ≥ 0.6 matches about 87 % of a random walk; channel history is a base rate) is kept until 2D.3 (2D.2 I2).
18. **Benchmark = first chosen** in Relationships, with no chooser (2E ruling).
19. **The comparison picker is a native `<select>`**; its popup ignores the theme tokens (2E ruling).
20. New from 2F:
   - scanner `atr_percentile` is 0 to 1 against 0 to 100 elsewhere;
   - one lease per scan rather than per batch;
   - Cancel and Pause need no confirmation;
   - the sort direction for `<`/`<=` presets (2F I2) — accept highest-first, or have it follow the operator.

## (e) Known gaps and recommended next work

In suggested order:

1. **The 2F fix wave**, listed in `final-review.md`:
   - `stale_bars` under regular sessions;
   - sort direction for `<`/`<=`;
   - the `reused`/`resumed` flag on `POST /analysis/scan` (stop resuming a paused scan for a different request);
   - the HARDWARE.md corrections and a stated starvation criterion;
   - the e2e assertion;
   - a sentence for an interrupted scan.
2. **2D.3 triangles, flags and wedges** (§7.6), built on fitted trendlines over pivots. Do it together with the **channel rework**: a specificity criterion so the random-walk base rate drops well below 87 %, plus an invalidation rule for shape patterns.
3. **Per-kind pattern toggles.** The engine already accepts `kinds`, so this is app-only: a menu or checkbox group under Patterns, saved per dataset. It also answers sign-off 16.
4. **A benchmark chooser** in Relationships, and a scanner benchmark default (sign-off 18). It removes the "remove and add again" workaround. Also consider an adjustable rolling window.
5. **⌘K indicator commands** (deferred since 2A.2 ruling R5): add, remove and edit indicators from the command palette, so the chart is fully keyboard-driven without the menu.
6. **The scanner `reused` flag** (item 1), then **saved scans** and **scanning more registry indicators** (MACD, stochastic, CMF and others), to close §8.6 "technical indicator conditions". Keep AND-only and no blended score.
7. **The evidence wording** from audit (b) items 1 to 3: "signal line", "neckline broken" and neutral move labels. Also unify `atr_percentile` scales at the next definitions-version bump.
8. **§7.4 "falling prices with unusual volume"** as a named, documented measure (stats or scanner preset), worded as an observation.
9. **Bench hygiene:**
   - scope the `dirty` flag to `engine/`;
   - sample DuckDB `memory_usage` next to `phys_footprint` to explain the 500 MiB peak variance;
   - make `make bench` run the documented commands.
10. **Deferred engine items still open from earlier rulings:**
   - persist the first-valid index per spec (a 3.5 s never-valid scan on 2.6M bars);
   - remove `stoch`'s unused `tail_close` state (an `ENGINE_VERSION` bump);
   - move the shared kernel helpers into a common module;
   - smarter retries under heavy cache eviction;
   - compact `relvol_tod` state.
11. **Phase 3 hooks.** Forecast evaluation per regime (§7.8) can join forecasts to the causal regime labels. Volume analysis is already independent of any model (§7.4).
