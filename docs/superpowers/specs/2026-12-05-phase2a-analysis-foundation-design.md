# Phase 2A — Analysis foundation and core indicators on the chart

Status: draft for approval (2026-12-05). Part of Phase 2 (Quantitative and Technical Analysis). Phase 1 design §8 (the AnalysisEngine seam) and §15 are the parent; where this document and Phase 1's §8 differ, this one wins for Phase 2 (the cache key in particular).

## 1. Intent

Phase 2 builds a reliable, memory-efficient analytical foundation before any AI forecasting. It is too large for one plan, so it is split (§2). **2A is the first slice**: the engine that every later analysis will run on, plus the nine most familiar indicators drawn on the chart, so the user gets something useful early and the hard parts (incremental calculation, caching, resource limits, evidence) are proven on the simplest outputs first.

Why this slice: indicators are the most recognisable analysis output, they exercise every hard requirement (recursive state, volume handling, split adjustment, quality flags, 16 GB limits), and the chart already exists to show them.

## 2. Phase 2 split (agreed)

| Plan | Contents | Depends on |
|---|---|---|
| **2A.1 Engine** | Registry, kernels, chunk cache, compute service, API, events, bench; SMA, EMA, Bollinger, RSI, MACD, ATR, OBV, VWAP, relative volume | Phase 1 |
| **2A.2 Chart** | Picker, overlays, sub-panes, legend, Evidence section | 2A.1 |
| 2B | Rest of the catalogue: ADX, Supertrend, Ichimoku, StochRSI, Stochastic, ROC, CCI, Williams %R, Keltner, MFI, A/D, CMF, historical volatility | 2A |
| 2C | Volume analysis and statistics: divergence, breakout participation, time-of-day relative volume, return distributions | 2A |
| 2D | Multi-timeframe, support/resistance, patterns (shared primitive: swing pivots) | 2A, 2C |
| 2E | Correlation and regime detection (first multi-instrument work) | 2A, 2C |
| 2F | Research scanner, 16 GB workload benchmark, whole-branch review | 2A–2E |

Each plan follows the Phase 1 process: approved design, TDD-sized tasks, rulings in `docs/superpowers/rulings/`, review. Incremental calculation and caching are built here and carried by every later plan.

## 3. Goals, non-goals, anti-goals

**Goals**
- A new `engine/quantora_engine/analysis/` package: indicator registry, numeric kernels, chunk cache, compute service.
- Nine indicators (§6) with textbook definitions, reproducible to the bit, checked against independent reference values.
- Incremental calculation: a new candle costs one small tail pass; repeated views cost a cache read.
- Every result carries evidence (§5) and reports where volume is missing or single-venue.
- Heavy work stays inside the 16 GB envelope and honours pressure holds (§8).
- Indicators on the chart: overlays, sub-panes, picker, legend, Evidence section (§10).

**Non-goals (2A)**
- The rest of the indicator catalogue, volume analysis, statistics, multi-timeframe, patterns, correlation, regime detection, the scanner (2B–2F).
- Any forecast, AI use, or new network access.
- Trading signals. Indicators are shown as observations; no "buy/sell" language.
- Time-of-day adjusted relative volume (2C).

**Anti-goals** (failure even if it technically works)
- A stale cached value that looks valid.
- Silent repair, interpolation or dropping of flagged bars.
- Loading a whole dataset into memory.
- An indicator value shown without its source, range and basis.
- A result that differs between a one-shot and an incremental calculation.

## 4. Constraints carried from Phase 1 and the code today

These are facts in the repository that shape the design.

1. **No `analysis/` package and no `EvidenceMeta` exist.** Only the `X-Evidence-Kind` response header in `api/routes/bars.py`. numpy is a transitive dependency (pandas via `exchange_calendars`), not a direct one.
2. **Interactive leases ignore pressure.** In `resources/manager.py`, an interactive lease's `batch_rows` is never halved and `should_yield()` is always false; only background leases hold at Critical. "Honours pressure holds" is therefore true only for background work, and interactive compute must be size-bounded.
3. **`read_bars` returns at most 20,000 rows** (`MAX_LIMIT`), while `batch_rows` is 50k–250k. Compute needs its own paged reader over start/end windows, using the same SQL (sources, sessions, split adjustment).
4. **A new split rewrites the adjusted prices (and volume) of every earlier bar** (`_factor_intervals`, `_adjusted_sql`). Fingerprints are taken on the adjusted values actually read.
5. **Missing volume is stored as 0** and marked only by a `missing_volume` row in `data_issues` (bars have no NULL volume). Flags reach the chart as the `flags` bit column built in `api/routes/bars.py` (`GAP_BIT`, `_KIND_BITS`). Analysis must read the same flags, and a re-run of validation changes them, so **issue rows are part of the input fingerprint**.
6. **Newest-first sync prepends history.** Recursive indicators depend on every earlier bar, so a prepend or a mid-series revision changes all later values of them.
7. **DuckDB `ATTACH` shares the instance's memory limit, threads and temp directory** (DuckDB docs); a second `duckdb.connect` instance gets its own. `MarketDB.apply_limits` changes limits only between queries; `MarketDB.write` serialises writers behind one lock.
8. The chart shifts bar timestamps for the display timezone inside `app/src/engine/bars.worker.ts`; indicator series must take the same path.
9. Volume caveats: derived 1h/4h equity volume is regular-hours-only; Alpaca 1D volume includes extended hours; Binance volume is single-venue.
10. Project rules still bind (CLAUDE.md): local-first, no new network path (`tests/test_no_raw_http.py`), bad data flagged never fixed, `make lint test` pristine, `mypy --strict`, tests use tmp data dirs.

## 5. Evidence and result shape

`compute(instrument, tf, range, specs) -> (pa.Table, EvidenceMeta)`.

**Table:** `ts` (int64 epoch ms, bar open), one column per indicator output (float64 unless stated; named `<instance>.<output>`, e.g. `sma50.value`, `macd12_26_9.hist`), and a `flags` uint8 column holding the bar's *data* flags exactly as the bars route builds them (gap, missing/zero volume, OHLC-invalid, outlier, revised). A flag marks the bar's own inputs; downstream influence of a flagged bar on later recursive values is not marked per bar (documented in ANALYSIS.md). Leading warm-up values are null, never zero, so a null is the warm-up marker and `first valid bar` is reported in evidence. `provisional` is a result-level property in evidence, not a per-bar bit. `obv` has a second output `restart` (uint8, 1 on a restart bar).

**EvidenceMeta** (carried as JSON in the Arrow schema metadata, so the existing worker decode path keeps it):
- `kind: calculated`, `engine_version`, `schema_version`.
- Dataset: `instrument_id`, `timeframe`, `source`, `adjust`, `sessions`, `volume_scope`, `derived_from`.
- Range: requested range, first valid bar per output, the series start the values were computed from.
- Per indicator instance: id, canonical params, family, inputs.
- `input_fingerprint` (chain key of the last chunk used).
- Counts of flagged bars in range by kind; counts of null output by reason.
- `notes`: reduced batches, held for pressure, volume caveats, provisional reason.
- **Provisional:** set while the dataset's history walk is pending (`coverage.history_floor_ts` not null) or a sync of that dataset is running. Message: "Older history is still syncing; values of trend and momentum indicators may shift slightly." It disappears when the walk completes and the next compute re-fingerprints.

## 6. Indicators in 2A

Textbook definitions, float64, fixed operation order. Parameters are validated against bounds with plain-language `EngineError`s (code `analysis.bad_params`) and canonicalised before they enter a cache key.

| Id | Definition (default params) | Outputs | Inputs | Recursive | Notes |
|---|---|---|---|---|---|
| `sma` | mean of the last n closes (n=50; 2–1000) | value | close | no | null until n bars |
| `ema` | seeded with the SMA of the first n closes, then α=2/(n+1) (n=20) | value | close | yes | |
| `bbands` | SMA(n) ± k·σ, σ = population stdev (20, 2.0) | mid, upper, lower | close | no | |
| `rsi` | Wilder smoothing of gains/losses (14); 100 when average loss is 0 | value | close | yes | |
| `macd` | EMA(fast) − EMA(slow); signal = EMA(signal) of that; hist = diff (12, 26, 9) | macd, signal, hist | close | yes | signal seeded as SMA of first `signal` macd values |
| `atr` | Wilder smoothing of true range (14); first TR uses high−low | value | high, low, close | yes | |
| `obv` | cumulative ±volume by close direction (0 on equal closes) | value, restart | close, volume | yes | restart rule below |
| `vwap` | cumulative Σ(typical price × volume) / Σvolume, typical price = (H+L+C)/3 | value | high, low, close, volume | no (anchored) | intraday timeframes only (≤4h). Resets at the first bar of each New York session date for equities and each UTC date for crypto, over whichever bars the `sessions` filter keeps (so with extended hours it starts at pre-market) |
| `relvol` | volume / mean of the previous n volumes (n=20) | value | volume | no | excludes the current bar from the mean; the time-of-day variant is 2C |

Registry metadata per indicator: `family` (trend, momentum, volatility, volume), `inputs`, `recursive`, `needs_volume`, `intraday_only`, params with bounds and defaults. It supports the product rule that similar indicators must not be counted as independent evidence (spec §7.3) in later plans.

**Data-quality semantics (flag, never fix)**
- Bounds (all my call, checked by the tests): periods are integers in 2–1000; Bollinger k in 0.1–10; MACD needs fast < slow; at most 8 specs per request; unknown ids or params are rejected, never ignored.
- Flagged bars (gap, zero/missing volume, OHLC-invalid, outlier, revised) are computed as stored. Their output rows carry the bar's flag bits. Nothing is dropped or interpolated. Recursive indicators run over consecutive stored bars across gaps (documented).
- **Volume indicators** (`obv`, `vwap`, `relvol`) output null on a bar flagged `missing_volume` (since its stored 0 is not a measurement) and that bar is excluded from means and sums. **Genuine zero volume** (flagged `zero_volume` only) is used as 0 and flagged. OBV restarts at 0 on the first bar after a missing-volume bar and flags that bar as a restart (my call; the alternative of carrying on would silently mix two different accumulations).
- Evidence names where volume is missing in the range and the `volume_scope` (`single_venue`, `consolidated`, `unknown`) and session basis (RTH-only derived vs all sessions).
- VWAP is refused on timeframes above 4h with a plain explanation, and on instruments with no usable volume in range.

## 7. Approaches considered

All three assume numpy kernels and the cache-hash ideas below only where stated.

**A. On-demand chunked cache with carried state (chosen by the user).** A request names a window and indicator specs. The engine computes only chunks that are missing or invalid, caches each chunk with the carried state at its end, and extends from that state when new bars arrive.
- Good: only what is viewed is computed; live updates cost one tail pass; prepends cost nothing until the series is next viewed; disk grows with use.
- Trade-off: for recursive indicators, a changed early chunk invalidates everything after it (§9), so the first view after a prepend recomputes from the break; the value is reproducibility and bounded cost, not zero cost.

**B. Full background materialisation per dataset.** Compute whole-history columns in background tasks and store them. Rejected: about 200 MB per ten columns for one 1m dataset, the chart waits for the first run, and every history window the newest-first sync adds forces a full recompute.

**C. Compute on read, memory cache only.** Rejected: fails "incremental calculation and caching" for large datasets and makes the 2F scanner slow.

**Cache location (chosen by the user):** persisted on disk in a separate disposable file, not inside `market.duckdb`.

## 8. Resource policy

- **Estimate before reading.** Cost = bar rows to process × input columns. A request whose uncached cost is at or below the **interactive ceiling** runs inline under an interactive lease. The ceiling is derived from the profile (`batch_rows` × a small factor; set from the bench) and bounds worst-case interactive memory, because interactive leases do not shrink under pressure.
- "Uncached cost" is found by validating the chunk chain first (a DuckDB aggregate scan, no bars moved), so a request fully served from cache never counts against the ceiling. A window deep in a long series after a prepend can therefore exceed the ceiling even though the window is small, because the recursive state must be rebuilt from the break.
- Above the ceiling, the API returns **202 with a task id** and a new background task type `compute_analysis` runs the work. Requests are **deduplicated**: one running task per (dataset, spec set); a repeated request returns the same task id. The chart keeps showing the last values and a "Calculating…" chip with the task's progress. The task: it pages via `lease.batch_rows`, calls `ctx.checkpoint()` after every chunk, honours pause, cancel, shutdown and pressure holds, and records "batches halved" / "held for Ns" in the task notes and in the result's evidence notes. Completed chunks are the checkpoint, so an interrupted task resumes by itself.
- Lease estimate = batch_rows × columns × 8 bytes × a safety factor. An estimate above the whole budget fails fast with the usual plain explanation.
- The compute loop checks the cancel token per chunk and each chunk is one cache transaction, so shutdown fits the 4 s budget. DuckDB cursors are interruptible through the existing queue shutdown.
- Compute and cache I/O never run on the event loop (`asyncio.to_thread`), as for calendar and merge work today.
- Memory is accounted as `phys_footprint` like every heavy job; the bench (§13) is the check.

## 9. Cache design

**File and attachment.** `cache/analysis.duckdb` under the data folder, **attached to the market database's instance** (`ATTACH … AS ac`) so there is one memory limit, one thread pool and one temp directory, and profile limit changes still happen only between queries. Cache writes take their own lock so they never queue behind sync writes. A spike (M0) confirms concurrent write transactions on the two catalogs behave; the fallback is a second instance with a carved-out share of the profile's limit.

**Disposable.** No migrations: a schema or engine-version mismatch drops and recreates the file. It is never backed up, never read by anything but the analysis service, and safe to delete at any time. A size cap per profile (starting values, my call, tuned from the bench: Economy 512 MB, Balanced 1 GB, Performance 2 GB) with LRU eviction keeps it bounded; DuckDB reuses freed blocks, so the file stays near the cap. A "Clear analysis cache" action is audited like other settings changes (name only).

**Chunks.** Fixed ts-aligned spans per timeframe holding about 4,096 bars (aligned to epoch multiples of `bars × tf`), not index-aligned, so a prepend does not move boundaries. A chunk row holds: dataset key, indicator instance key, chunk start, output arrays, the **carried state** at its end (recurrence scalars for recursive indicators; the last w−1 inputs for rolling ones), its chain key, and last-used time.

**Chain-hash validity.** `key(chunk) = H(input_hash(chunk span), key(previous chunk), canonical params, engine_version, schema_version)`.
- `input_hash` is computed **inside DuckDB**, as an order-independent aggregate hash over the same adjusted, sessions-filtered query the compute reads, plus the factor-interval rows and the `data_issues` rows for the span. Bars never move to Python just to validate. Splits, revisions, prepends, validation re-runs, source / adjust / sessions changes and param or version changes all change a key.
- A chunk is valid iff its recomputed key equals the stored key. A 64-bit hash collision would be needed for a stale hit; this is accepted and recorded in the ADR.
- **Honest invalidation:** rolling indicators (`sma`, `bbands`, `relvol`, `vwap` per session) break per chunk; recursive ones (`ema`, `rsi`, `macd`, `atr`, `obv`) break from the first changed chunk to the end of the series, recomputed lazily when next viewed.
- **Sealed vs tail.** Only chunks older than the revision overlap window (last 3 intraday bars / 5 sessions) plus a margin are sealed. The tail is recomputed on every request from the last sealed chunk's state, so a new candle (or a revised recent bar) is one small pass.
- **Windowed requests.** The chart asks for a window. The engine needs the state at the window start: it takes it from the nearest valid chain, recomputing from the first invalid chunk. A deep scroll back after a prepend therefore costs a recompute from the break, in bounded batches.
- **Exactness.** float64, fixed operation order, single-threaded numeric kernels, sliding windows computed without drift-prone running subtraction. Chunked-incremental equals one-shot **bit for bit**; this is a tested property.

## 10. API, events, types

- `POST /analysis/series` — body: `instrument_id`, `tf`, `source` (default primary), `adjust` (default `split`), `sessions`, `start`/`end` (epoch ms) or `before`+`limit`, and `specs[]` (`{id, params}`; at most 8). Returns Arrow IPC with evidence in schema metadata, or `202 {task_id}` when queued. One bar-read pass serves all specs. Token and Host checks and the `{code, message, hint}` error shape apply.
- `GET /analysis/indicators` — the registry (id, label, family, params with bounds/defaults, outputs, needs-volume, intraday-only).
- `POST /analysis/cache/clear` — clears the cache (audited).
- WS event `analysis.updated {instrument_id, tf, source, start_ts, end_ts}` after a background compute (coalesced like `data.updated`); `data.updated` already triggers a chart refetch.
- OpenAPI is regenerated and `make typegen` freshness stays green.

## 11. Chart (2A.2)

- Overlays on the price pane: `sma`, `ema`, `bbands`, `vwap`. Sub-panes (Lightweight Charts v5 panes, as the volume pane is today): `rsi`, `macd`, `atr`, `obv`, `relvol`. At most 8 instances on screen, to protect the smoothness budgets (60 fps, no main-thread task over 50 ms).
- **Picker** in the toolbar and in the ⌘K palette. Selections and params are saved per asset in the layout store. Several instances of one indicator are allowed (SMA 20 and SMA 50). Fully keyboard-operable.
- **Legend:** name, params and the value under the crosshair, as real text (this also serves VoiceOver).
- Indicator data takes the same worker path as bars: Arrow decode, then the display-timezone shift, then the same lazy-window logic, so indicator points line up with visible candles. A refetch follows `data.updated` and `analysis.updated`.
- **States are visible:** a "Calculating…" chip while a task runs (the previous cached values stay); an amber **provisional** mark with its reason; volume indicators greyed with "No volume for this range" instead of drawing zeros; flagged bars carry the same amber marks as the existing gap and missing-volume primitives.
- **Evidence drawer** gains an *Indicators* section: source, range, adjust, sessions, params, engine version, fingerprint, first valid bar, flagged counts, notes.
- New categorical line colours are design tokens in both themes, checked for AA contrast like the existing tokens, including the colour-blind-safe option (Steady-family restyle rules still bind).

## 12. Tests

- **Golden values:** fixtures generated once by an independent implementation in a throwaway environment (not a runtime or dev dependency), committed as CSV with provenance, plus tiny hand-checkable cases for each indicator. Where two independent sources exist, both are compared.
- **Property tests (hypothesis):** chunked == one-shot exactly; appending bars then extending == full recompute; random chunk boundaries.
- **Invalidation matrix:** split added, revision in the overlap window, revision in a sealed chunk, prepend, `data_issues` change, source switch, sessions toggle, adjust toggle, params change, engine version bump. Each must miss the cache; nothing stale may ever be returned.
- **Quality:** gap, zero/missing volume, outlier and OHLC-invalid fixtures propagate flags; no value is repaired; volume indicators null on missing volume; OBV restart flagged.
- **Resources:** lease-leak fixture; background compute holds and resumes under a fake pressure source with notes disclosed; interactive ceiling routes large requests to a task; shutdown while computing; over-budget estimate fails fast.
- **API:** auth and Host rejection, error shape, bad params, 202 path, evidence metadata present and correct, offline mode unaffected.
- **UI:** vitest for picker, legend, worker shift, provisional and no-volume states; a keyboard-only e2e for the picker.

## 13. Benchmark and verification

- `engine/bench/analysis_compute.py` (**no network**): synthesises 2.6M 1m bars into a tmp data dir, computes all nine indicators on Economy; records peak `phys_footprint` (must stay inside the Economy 2.5 GB budget and the cache cap), cold, warm and tail-extend times, and cache size. Result goes into `docs/HARDWARE.md`.
- M0 spikes (rulings recorded): kernel speed (numpy vs pandas `ewm`/`rolling`) on 2.6M bars; ATTACH concurrent-write behaviour; in-DuckDB aggregate-hash cost on 2.6M rows.
- Owner-run checks are added to `docs/VERIFICATION.md`: eye check of every indicator on the DEMO data in both themes, provisional state during a history walk, keyboard-only picker, VoiceOver legend.
- All manual checks use `make seed-dev` data or a tmp data dir. Never the real data folder, never the Alpaca key.

## 14. Documentation and conventions delivered with 2A

`docs/ANALYSIS.md` (definitions, parameters, warm-up, null and flag rules, fingerprint chain), updates to `DATA.md` and `RESOURCE_MANAGEMENT.md`, `DEPENDENCIES.md` (numpy pin), an ADR for the cache design, and `KNOWN_LIMITATIONS.md` entries (prepend makes recursive values provisional and shifts them slightly; VWAP not offered above 4h; relative volume is not time-of-day adjusted; OBV restart rule; hash-collision acceptance). Work happens on a feature branch (e.g. `feat/phase2a-analysis`). Commits are conventional and carry no assistant attribution (CLAUDE.md overrides the default attribution reminder).

## 15. Milestones (each ends with its exit check, then a commit)

| M | Content | Exit check |
|---|---|---|
| M0 | The three spikes | Numbers and decisions recorded as rulings; design amended if a spike fails |
| M1 | Registry, param validation, kernels, golden fixtures, EvidenceMeta | Golden and property tests pass |
| M2 | Cache file and attachment, chunks, chain-hash fingerprints, carried state, eviction | Invalidation matrix passes; chunked == one-shot |
| M3 | Compute service, lease policy, `compute_analysis` task, API, events, typegen | API, pressure, shutdown and lease-leak tests pass |
| M4 | Bench and docs | Bench inside budget on Economy; docs written; `make lint test` pristine |
| M5 (2A.2) | Chart: picker, overlays, panes, legend, states, Evidence section | vitest and keyboard-only e2e pass |
| M6 | Verification and final whole-branch review | Owner checks recorded in VERIFICATION.md |

## 16. Risks

- Recursive recompute after a prepend repeats during an initial history walk. Mitigation: lazy recompute and the provisional flag; revisit if refetch churn is visible.
- Interactive ceiling too high or low. Set from Economy, validated by the bench, adjustable by a ruling.
- ATTACH write behaviour differs from expectation. Fallback in §9.
- Golden fixtures are only as good as the independent implementation. Mitigation: two sources where they exist, hand-checkable cases for the rest.
- Scope: nine indicators plus chart. If M5 slips, 2A.1 still ships useful API output and 2A.2 narrows to overlays first.

## 17. Left to the builder

Chunk size within the stated range; the exact interactive ceiling; kernel implementation per the M0 spike; table and column names in the cache file; Arrow metadata key names; line colours and legend layout within the tokens; the reference implementation used to generate golden fixtures; the exact hash function used for `input_hash` provided it is deterministic across runs and platforms.
