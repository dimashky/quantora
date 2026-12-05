# Phase 2A.1 — Analysis Engine Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Build the `analysis/` engine package: nine indicators computed incrementally from a disposable on-disk chunk cache, served over a new API with evidence, under the resource rules.

**Architecture:** A request names a dataset, a window and indicator specs. The service splits the series into ts-aligned chunks of about 4,096 bars, validates a hash chain per chunk (inputs hashed inside DuckDB), recomputes only stale chunks from the carried state of the previous chunk, and stores each chunk in `cache/analysis.duckdb`, attached to the market database instance. Small uncached work runs inline under an interactive lease; larger work runs as a `compute_analysis` background task.

**Tech Stack:** Python 3.12, numpy (new direct pin), DuckDB, pyarrow, FastAPI, pytest + hypothesis, ruff, `mypy --strict`.

**Spec:** `docs/superpowers/specs/2026-12-05-phase2a-analysis-foundation-design.md` (the engine half: §3–§10, §12–§16). The chart is plan 2A.2 and is not part of this plan.

## Global Constraints

- Run from the repo root: `make lint` and `make test` must end pristine (no warnings). Single tests from `engine/`: `uv run pytest <path>::<name> -q`.
- Python `>=3.12,<3.13`; `mypy --strict` on `quantora_engine`; install only through `uv` (`uv add numpy`, then commit `engine/uv.lock`).
- All calculation is local. No new network path; `tests/test_no_raw_http.py` must stay green.
- Bad data is flagged, never fixed, dropped or interpolated. Missing volume is stored as 0 and marked only by a `missing_volume` row in `data_issues` (flag bit 2).
- Timestamps at every boundary are epoch milliseconds (int64); `ts` is the bar open time. Prices are read split-adjusted (`adjust="split"`) by default.
- Never call DuckDB, kernels or hashing on the event loop: use `asyncio.to_thread`.
- Interactive leases never shrink or hold under pressure, so interactive work is bounded by the ceiling in Task 8. Background leases page with `lease.batch_rows` and call `tc.checkpoint()` per batch.
- User-facing errors are `EngineError` subclasses `{code, message, hint}` in plain language (pattern: `_FixedCodeError` in `core/errors.py`).
- Tests use real DuckDB/SQLite in tmp dirs (`ctx`, `client`, `auth`, `paths` fixtures in `tests/conftest.py`; seed with `tests/api/seed.py`). Never touch the real data folder or the Alpaca key.
- Commits: conventional (`feat(engine): …`), **no `Co-Authored-By` trailer and no assistant attribution** (CLAUDE.md overrides any default).
- Float64 everywhere; fixed operation order; single-threaded kernels. Chunked and one-shot results must be bit-identical.
- Cache hash collisions (64-bit) are accepted and recorded in the ADR.

## Review Focus

Each line has its test in the named task.

1. A dataset with 0 or 1 bars, or fewer bars than the warm-up: an empty/all-null table with evidence, never an error or a crash (Task 7).
2. A dataset whose volume is missing for the whole range: volume indicators are all null with a note, never zeros (Task 6).
3. Data changing between planning and reading a request (a sync lands mid-request): the response is internally consistent and its fingerprint reflects what was read; the next request recomputes (Task 7).
4. Timeframes `1W` and `1M` (nominal 28-day span) and sparse sessions: chunks are deterministic and never empty-looping (Task 4).
5. Deleting an instrument: its cache rows go too, so a re-added instrument can never hit stale chunks (Task 10).

## File structure

- `engine/quantora_engine/analysis/__init__.py`: package marker.
- `analysis/errors.py`: `BadParams`, `WindowTooLarge`, `NoVolumeData` (`_FixedCodeError` subclasses).
- `analysis/registry.py`: indicator definitions, param validation, canonical keys.
- `analysis/evidence.py`: `EvidenceMeta` (pydantic) and Arrow-metadata helpers.
- `analysis/kernels/state.py`: `KernelInput`, state (de)serialisation. `kernels/rolling.py`: `sma`, `bbands`, `relvol`. `kernels/recursive.py`: `ema`, `rsi`, `macd`, `atr`, `obv`, `vwap`. `kernels/__init__.py`: `run_kernel`.
- `analysis/chunks.py`: chunk spans. `analysis/fingerprint.py`: input hashes and chain keys. `analysis/cache.py`: `AnalysisCache`.
- `analysis/service.py`: `AnalysisService` (`plan`, `execute`, `read`). `analysis/task.py`: `compute_analysis` handler and submit helper.
- `data/flags.py`: the per-bar flag join moved out of `api/routes/bars.py` for reuse.
- `api/routes/analysis.py`: the three routes. `bench/analysis_compute.py`, `bench/analysis_spikes.py`.
- Modified: `store/duckdb.py` (attach cache, cache write lane), `resources/profiles.py` (cache cap), `context.py` (wire service and task), `api/app.py` (router), `api/events.py` (coalesce), `api/routes/instruments.py` (cascade), OpenAPI/TS types, docs.

---

### Task 0: Branch, spikes and rulings (M0)

**Files:**
- Create: `engine/bench/analysis_spikes.py`, `docs/superpowers/rulings/2026-12-05-phase2a1-engine-rulings.md`
- Modify: `engine/pyproject.toml`, `engine/uv.lock`, `docs/DEPENDENCIES.md`

**Interfaces:** Produces rulings R1–R3 that later tasks cite: R1 kernel implementation (pure-Python loop vs numpy vs pandas `ewm`), R2 whether `ATTACH` write transactions on both catalogs work concurrently (else second-instance fallback), R3 the cost of `bit_xor(hash(...))` over 2.6M adjusted bars.

- [ ] **Step 1:** `git switch -c feat/phase2a-analysis`, then commit the design doc and this plan (`docs: phase 2A design and engine plan`).
- [ ] **Step 2:** `cd engine && uv add numpy`; add numpy to `docs/DEPENDENCIES.md` (version from `uv.lock`, BSD-3). Run `make lint test`: pristine.
- [ ] **Step 3:** Write `bench/analysis_spikes.py` with three subcommands, each printing a one-line result, all in a tmp dir and offline: `kernels` times a sequential EMA(20) and Wilder RSI(14) over 2.6M float64 values three ways (Python loop on a float list, numpy with a preallocated array and scalar loop, `pandas.Series.ewm(adjust=False)`) and checks the first two are bit-identical when run whole vs in 4,096-row pieces with carried state; `attach` creates a MarketDB-like connection, `ATTACH`es a second file, runs a write transaction on each catalog from two threads at once and asserts both commit and `SET memory_limit` is shared (read back `current_setting('memory_limit')` through a cursor); `hash` seeds 2.6M synthetic bars and times `SELECT bit_xor(hash(ts, open, high, low, close, volume)) FROM bars` per 4,096-row ts span.
- [ ] **Step 4:** Run all three. Decision rules: R1 pick the fastest bit-exact-with-carry option; all nine indicators must finish in ≤ 8 s cold on 2.6M bars (est. from per-recurrence timings), else write the shortfall in the ruling and stop to ask the user. R2 attach works ⇒ proceed with Task 5 as written, else implement the fallback (second instance, share of the profile limit) and tell the user. R3 per-span hash must be ≤ 5 ms (4,096 rows) or the ruling says how to batch it.
- [ ] **Step 5:** Write the three rulings with the numbers and machine info (chip, RAM, macOS). Commit: `chore(engine): numpy pin and phase 2A.1 spikes`.

### Task 1: Registry, params and evidence types

**Files:**
- Create: `analysis/__init__.py`, `analysis/errors.py`, `analysis/registry.py`, `analysis/evidence.py`; Test: `tests/analysis/__init__.py`, `tests/analysis/test_registry.py`, `tests/analysis/test_evidence.py`

**Interfaces — Produces:**
```python
class ParamSpec(BaseModel): name: str; kind: Literal["int","float"]; default: float; min: float; max: float
class OutputDef(BaseModel): name: str; kind: Literal["float","flag"]
class IndicatorDef(BaseModel):
    id: str; label: str; family: Literal["trend","momentum","volatility","volume"]
    inputs: tuple[str, ...]; outputs: tuple[OutputDef, ...]; params: tuple[ParamSpec, ...]
    recursive: bool; needs_volume: bool; intraday_only: bool
class Spec(BaseModel): id: str; params: dict[str, float] = {}
@dataclass(frozen=True) class ResolvedSpec: id: str; params: dict[str, float]; key: str; prefix: str  # key "sma(n=50)", prefix "sma_50"
REGISTRY: dict[str, IndicatorDef]; INTRADAY_TFS: frozenset[str]  # 1m..4h
def validate_specs(specs: list[Spec], *, tf: str) -> list[ResolvedSpec]
def column_names(rs: ResolvedSpec) -> list[str]   # f"{prefix}.{output}"
class EvidenceMeta(BaseModel): ...  # fields exactly as design §5
def to_schema_metadata(e: EvidenceMeta) -> dict[bytes, bytes]; def from_schema_metadata(md) -> EvidenceMeta
```
Registry content is the design §6 table (ids `sma ema bbands rsi macd atr obv vwap relvol`; defaults and bounds there; outputs `value`; bbands `mid upper lower`; macd `macd signal hist`; obv `value restart`).

- [ ] **Step 1: Failing tests** in `test_registry.py`: `test_defaults_fill_and_canonical_key` (`validate_specs([Spec(id="sma")], tf="1D")[0].key == "sma(n=50)"` and prefix `sma_50`); `test_params_order_independent` (bbands `{"k":2,"n":20}` equals `{"n":20,"k":2.0}` key); `test_unknown_id_or_param_rejected` (code `analysis.bad_params`, message names the id/param); `test_bounds` (n=1 and n=1001 rejected; Bollinger k=0.05 rejected; non-integer n for int params rejected); `test_macd_fast_must_be_below_slow`; `test_more_than_8_specs_rejected`; `test_duplicate_spec_rejected`; `test_vwap_refused_above_4h` (tf `1D`: error hint says VWAP needs intraday bars) and accepted on `1h`. `test_evidence.py`: `test_metadata_roundtrip` through `pa.schema(...).with_metadata(to_schema_metadata(e))`.
- [ ] **Step 2:** Run: FAIL (module missing).
- [ ] **Step 3:** Implement per Interfaces. Canonical key: params sorted by name, ints without `.0`, floats via `repr`. `BadParams` default code `analysis.bad_params`, status 422; plain-language messages with a `hint`.
- [ ] **Step 4:** Run the two test files: PASS. `uv run mypy quantora_engine` clean.
- [ ] **Step 5:** Commit `feat(engine): analysis registry and evidence types`.

### Task 2: Kernel contract and rolling kernels

**Files:**
- Create: `analysis/kernels/__init__.py`, `kernels/state.py`, `kernels/rolling.py`; Test: `tests/analysis/test_kernels_rolling.py`

**Interfaces — Produces:**
```python
@dataclass(frozen=True) class KernelInput:
    ts: NDArray[np.int64]; high: NDArray[np.float64]; low: ...; close: ...; volume: ...
    volume_missing: NDArray[np.bool_]; anchor: NDArray[np.int64]   # anchor = session key for vwap
State = dict[str, Any]                       # JSON-able; floats stored as float.hex()
def encode_state(s: State) -> str; def decode_state(raw: str) -> State
def run_kernel(rs: ResolvedSpec, x: KernelInput, state: State | None) -> tuple[dict[str, NDArray[np.float64]], State]
```
Contract: output arrays have `len(x.ts)` entries aligned to the input; NaN means null (warm-up or undefined). `state=None` means "series start". Rolling kernels carry the last `w-1` inputs they need as `{"tail_close": [...hex]}` (and `tail_volume`).

- [ ] **Step 1: Failing tests:** hand-checkable cases (`test_sma_hand_values`: closes 1..6, n=3 → `[nan, nan, 2, 3, 4, 5]`; `test_bbands_population_stdev`: closes `[2,4,4,4,5,5,7,9]`, n=8, k=2 → mid 5, upper 9, lower 1; `test_relvol_excludes_current_bar`: volumes `[10,10,10,30]`, n=3 → last value 3.0; `test_relvol_missing_volume_bar_null_and_excluded`); `test_state_roundtrip_exact` (encode/decode keeps float bits); `test_rolling_chunked_equals_whole` as a hypothesis property over random closes, random n in 2–30 and random split points (`np.array_equal(..., equal_nan=True)` and `.tobytes()` equality).
- [ ] **Step 2:** Run: FAIL.
- [ ] **Step 3:** Implement. Compute each window with `numpy.lib.stride_tricks.sliding_window_view(concat(tail, new), n)` and `mean/std(ddof=0)` along the last axis, so each value depends only on its own window (that is what makes chunking exact). `relvol` uses the previous n volumes (window ends at i-1) and nulls bars whose own volume is missing and drops missing bars' volumes from the mean (count only non-missing; null if fewer than n valid), null if the mean is 0.
- [ ] **Step 4:** PASS, mypy clean. **Step 5:** Commit `feat(engine): rolling indicator kernels`.

### Task 3: Recursive kernels

**Files:** Create `analysis/kernels/recursive.py`; modify `kernels/__init__.py`; Test: `tests/analysis/test_kernels_recursive.py`

**Interfaces:** Consumes Task 2's `KernelInput`, `State`, `run_kernel`. Produces kernels `ema rsi macd atr obv vwap` registered in `run_kernel`. Implementation per ruling R1. State per kernel: ema `{"count": int, "sum": hex, "value": hex}` (SMA seed accumulates until n bars); rsi `{"prev_close", "count", "avg_gain", "avg_loss", "seed_gain", "seed_loss"}`; macd holds ema-fast, ema-slow, signal states and a seed buffer of macd values; atr `{"prev_close","count","value","seed_sum"}`; obv `{"value","prev_close","after_missing": bool}`; vwap `{"anchor","cum_pv","cum_v"}`.

- [ ] **Step 1: Failing tests (hand values):** `test_ema_seeded_with_sma` (closes 1..6, n=3: nan,nan,2,3,4,5 because α=0.5 on a linear ramp keeps value=close−1); `test_rsi_wilder_constant_up_is_100`; `test_rsi_flat_series_is_null` (zero average gain and zero average loss ⇒ NaN, documented in ANALYSIS.md); `test_rsi_hand_case` (the 14-bar Wilder worked example pinned as literal numbers in the test with its source comment); `test_macd_columns_and_signal_seed` (macd valid from slow-1; signal from slow-1+signal-1; hist = macd−signal); `test_atr_first_tr_is_high_minus_low`; `test_obv_equal_close_adds_zero`; `test_obv_restarts_after_missing_volume` (output `value` NaN on the missing bar, next bar value 0, `restart`=1 there, accumulation continues after); `test_vwap_resets_each_anchor_and_ignores_missing_volume_bars`; `test_vwap_zero_cumulative_volume_is_null`. Property tests (hypothesis) for every kernel: `test_recursive_chunked_equals_whole` (random series, random split points, byte-identical, including through `encode_state/decode_state` between pieces).
- [ ] **Step 2:** FAIL. **Step 3:** Implement `ema, rsi, macd, atr, obv, vwap` with `(rs, x, state) -> (outputs, state)` signature, fixed operation order, no running subtraction. **Step 4:** PASS, mypy clean, plus the R1 speed target measured by `uv run python bench/analysis_spikes.py kernels` against the real kernels. **Step 5:** Commit `feat(engine): recursive indicator kernels`.

### Task 4: Golden fixtures and chunk spans

**Files:**
- Create: `analysis/chunks.py`, `tests/analysis/fixtures/golden_input.csv`, `golden_expected.csv`, `tools/make_golden.py` (committed, not run in CI), `tests/analysis/test_golden.py`, `tests/analysis/test_chunks.py`

**Interfaces — Produces:**
```python
CHUNK_BARS = 4096
def chunk_span_ms(tf: str) -> int                  # CHUNK_BARS * TF_MS[tf]; 1M uses TF_MS's nominal 28 days
def chunk_start_for(ts_ms: int, tf: str) -> int    # floor to a multiple of chunk_span_ms (epoch-aligned)
def chunk_starts(first_ts: int, last_ts: int, tf: str) -> list[int]
```

- [ ] **Step 1:** `tools/make_golden.py`: a 400-bar seeded random-walk OHLCV series (equity-like, with two missing-volume bars) and independent pandas implementations of all nine definitions (run with `uv run --no-project --with pandas --with numpy python tools/make_golden.py`; the header comment records versions and date). Run it once; commit both CSVs.
- [ ] **Step 2: Failing tests:** `test_golden_values_match` runs `run_kernel` for every indicator at default params over the CSV and `np.testing.assert_allclose(rtol=1e-12, atol=1e-12, equal_nan=True)` against expected; `test_chunk_start_aligned_and_monotonic` for every tf in `TF_MS`; `test_chunk_starts_cover_range_without_gaps` (first and last ts of random ranges are inside the first and last chunk, consecutive starts differ by exactly the span, finite loop for `1W` and `1M`); `test_prepend_does_not_move_boundaries` (starts for `[t0, t1]` are a suffix of starts for `[t0 - k*span, t1]`).
- [ ] **Step 3:** Implement chunks. **Step 4:** PASS (if golden mismatch: fix the kernel, never loosen the tolerance without a ruling). **Step 5:** Commit `test(engine): golden indicator fixtures; feat(engine): chunk spans`.

### Task 5: Flags module, cache file and the attached cache store

**Files:**
- Create: `data/flags.py`, `analysis/cache.py`; Modify: `store/duckdb.py`, `api/routes/bars.py`, `resources/profiles.py`, `docs/RESOURCE_MANAGEMENT.md`; Test: `tests/data/test_flags.py`, `tests/analysis/test_cache.py`, `tests/store/test_duckdb_cache_attach.py`, extend profile tests

**Interfaces — Produces:**
```python
# data/flags.py  (moved from api/routes/bars.py: _FLAGS_SQL, GAP_BIT, _KIND_BITS and the join in _flagged)
GAP_BIT: int; KIND_BITS: dict[str, int]; MISSING_VOLUME_BIT: int  # == KIND_BITS["missing_volume"]
def flag_page(db: MarketDB, page: pa.Table, instrument_id: int, tf: str, source: str) -> pa.Table  # adds `flags` uint8
# store/duckdb.py
MarketDB.attach_cache(path: Path, schema_version: int) -> None   # ATTACH ... AS ac; on version mismatch/corruption drop + recreate
MarketDB.cache_write(fn: Callable[[DuckDBPyConnection], T]) -> T # own lock, one transaction, same shutdown rules as write()
# resources/profiles.py: Profile.analysis_cache_mb: int = 512 / 1024 / 2048 (economy/balanced/performance)
# analysis/cache.py
@dataclass(frozen=True) class ChunkKey: instrument_id: int; tf: str; source: str; adjust: str; sessions: str; spec_key: str; chunk_start: int
@dataclass class StoredChunk: chain_key: int; n_rows: int; values: pa.Table; state: State
class AnalysisCache:
    def __init__(self, db: MarketDB, cap_mb: Callable[[], int]) -> None
    def get_keys(self, base: ChunkKey, starts: list[int]) -> dict[int, int]       # chunk_start -> stored chain_key (no payload read)
    def get(self, key: ChunkKey) -> StoredChunk | None; def put(self, key: ChunkKey, chunk: StoredChunk) -> None   # put evicts LRU over the cap
    def clear(self) -> int; def drop_instrument(self, instrument_id: int) -> int; def size_bytes(self) -> int
```
Cache table `ac.chunks` stores values as Arrow IPC bytes (BLOB), state as JSON text, `bytes`, `last_used`; `ac.meta(schema_version)`.

- [ ] **Step 1: Failing tests.** `test_flags.py`: `test_flag_page_matches_bars_route` seeds bars plus issues (gap, missing/zero volume, outlier) and asserts the flags equal what `GET /bars` returns for the same page (take expected values from the existing route test fixtures); the existing `tests/api/test_bars_api.py` must pass unchanged. `test_duckdb_cache_attach.py`: `test_attach_creates_file_and_catalog`; `test_version_mismatch_recreates_empty`; `test_corrupt_file_is_replaced_not_fatal`; `test_cache_write_does_not_block_on_market_write_lock` (hold `db.write` in a thread, `cache_write` completes); `test_limits_apply_to_attached_catalog` (per R2). `test_cache.py`: `test_put_get_roundtrip_bit_exact`; `test_get_keys_returns_only_stored`; `test_eviction_lru_under_cap` (cap 1 MB, insert > 1 MB, oldest `last_used` rows gone, newest kept, `size_bytes() <= cap`); `test_clear_and_drop_instrument`. Profile test: three caps 512/1024/2048.
- [ ] **Step 2:** FAIL. **Step 3:** Implement: move the flag SQL into `data/flags.py` and have the route import it (behaviour identical); add `attach_cache`/`cache_write` to `MarketDB` (attach after migrations, inside the existing open path; DETACH/close on `close()`); `AnalysisCache` over `cache_write` and cursors. **Step 4:** Full `make test` for the engine: PASS. **Step 5:** Commit `feat(engine): analysis cache store, flags module`.

### Task 6: Input fingerprints and the compute core

**Files:** Create `analysis/fingerprint.py`, `analysis/service.py` (core only); Test: `tests/analysis/test_fingerprint.py`, `tests/analysis/test_service_core.py`

**Interfaces — Produces:**
```python
# fingerprint.py
def input_hashes(db: MarketDB, instrument_id: int, tf: str, source: str, adjust: str, sessions: str,
                 starts: list[int]) -> dict[int, tuple[int, int]]   # chunk_start -> (input_hash, n_bars)
def chain_key(prev: int, input_hash: int, spec_key: str, engine_version: str, schema_version: int) -> int  # 64-bit, deterministic across runs (blake2b digest_size=8)
ENGINE_VERSION: str          # "1" — bump on any kernel or definition change
# service.py
@dataclass(frozen=True) class SeriesRequest: instrument_id: int; tf: str; source: str; adjust: str; sessions: str; start: int; end: int; specs: tuple[ResolvedSpec, ...]
class AnalysisService:
    def __init__(self, db: MarketDB, cache: AnalysisCache, instruments: InstrumentRepo, coverage: CoverageRepo) -> None
    def plan(self, req: SeriesRequest) -> Plan
    def execute(self, plan: Plan, *, max_chunks: int, should_stop: Callable[[], bool] = ...) -> int   # chunks computed this call
```
`Plan`: ordered chunk list from the chunk of the dataset's first bar to the chunk of `req.end`; per chunk and spec: `chain_key`, `stale: bool`, `n_bars`; `stale_chunks: int`; the next-to-compute cursor and the in-memory carried state between `execute` calls.

`input_hash` is `bit_xor(hash(ts, open, high, low, close, volume, session))` over the **adjusted, sessions-filtered** rows of the span (reuse `_adjusted_sql`/`_factor_intervals` from `data/bars.py`; do not re-implement adjustment) xor-combined with `bit_xor(hash(kind, ts_start, ts_end))` over `data_issues` rows of the dataset overlapping the span. An empty span hashes to a fixed value.

- [ ] **Step 1: Failing tests (`test_fingerprint.py`)** each asserting the hash of the affected span changes and every other unaffected earlier span does not: `test_new_bar_changes_only_last_span`; `test_revised_bar_changes_its_span`; `test_split_added_changes_earlier_spans` (adjusted values of earlier bars differ); `test_issue_change_changes_span` (re-run validation adds an outlier row); `test_source_adjust_sessions_are_part_of_the_key`; `test_hash_is_stable_across_processes` (fixed literal for a tiny fixed dataset). `test_service_core.py` (all with seeded datasets from `tests/api/seed.py`): `test_chunked_incremental_equals_one_shot` (hypothesis: random bar counts, then append bars and `execute` again; stored values byte-equal to a one-shot kernel run over the whole series); `test_new_bar_recomputes_only_last_chunk` (counts via a spy on `run_kernel`); `test_recursive_break_recomputes_to_the_end` (revise a bar in chunk 2 of 5: chunks 2–5 recomputed for `ema`, only chunk 2 for `sma`); `test_prepend_invalidates_recursive_but_not_rolling_tail_chunks`; `test_params_change_misses` and `test_engine_version_bump_misses` (monkeypatch `ENGINE_VERSION`); `test_nothing_stale_is_served` (matrix: split, revision, prepend, issue change, source switch, sessions toggle, adjust toggle: after each change `plan()` reports `stale_chunks > 0` for the affected specs).
- [ ] **Step 2:** FAIL. **Step 3:** Implement. Reading bars per chunk: `read_bars(..., start=chunk_start, end=chunk_start+span-1, sessions=…, adjust=…)` (a chunk holds ≤ 4,096 bars, under the 20,000 cap), then `flag_page`; `KernelInput.volume_missing = flags & MISSING_VOLUME_BIT`; `anchor` per Task 3's vwap (New York session date for equity/etf, UTC date for crypto; DST-day test in Task 3 fixtures). The first chunk has `state=None`. `execute` stops early when `should_stop()` or after `max_chunks`; each chunk is one `cache_write`. No separate "sealed" flag: the chain key already makes the partial last chunk and any revised chunk stale. **Step 4:** PASS, mypy clean. **Step 5:** Commit `feat(engine): input fingerprints and incremental chunk compute`.

### Task 7: Windowed read, evidence and data-quality semantics

**Files:** Modify `analysis/service.py`, `analysis/evidence.py`; Test: `tests/analysis/test_service_read.py`

**Interfaces — Produces:**
```python
def read(self, plan: Plan, *, provisional: bool, notes: list[str]) -> tuple[pa.Table, EvidenceMeta]
```
The table has `ts` int64, columns `column_names(rs)` for each spec (float64 with nulls; `obv_….restart` uint8), and `flags` uint8 from `flag_page` over the window's bars. Requires `req.start..req.end` to hold ≤ 20,000 bars, else `WindowTooLarge` (`analysis.window_too_large`, hint: ask for a shorter range).

- [ ] **Step 1: Failing tests:** `test_empty_and_short_series` (0 bars, 1 bar, fewer bars than warm-up: correct schema, nulls, evidence `first_valid` null, no exception — Review Focus 1); `test_missing_volume_range_gives_null_volume_indicators_and_note` (all bars flagged missing volume: `obv/vwap/relvol` all null, evidence notes name it, nothing is 0 — Review Focus 2); `test_flagged_bars_computed_as_stored_and_flagged` (gap, outlier, ohlc_invalid fixtures: values equal the kernel over the stored data, `flags` bits set, nothing dropped); `test_zero_volume_used_as_zero_and_flagged`; `test_evidence_fields` (kind `calculated`, source, `volume_scope` from coverage, adjust, sessions, `derived_from` for a derived 1h dataset, engine version, fingerprint equals the last chunk's chain key as hex, flagged counts, null counts by reason, `first_valid` per output); `test_provisional_note_copy` (exact message from design §5); `test_data_changes_between_plan_and_read` (append bars after `plan`, before `read`: the result matches the plan's data exactly, the fingerprint is the plan's, and a fresh `plan` is stale — Review Focus 3); `test_window_too_large`.
- [ ] **Step 2:** FAIL. **Step 3:** Implement `read` from the cached chunks named in the plan (assemble and slice to the window; fall back to the values computed in this `execute` call if a chunk was evicted in between); counts and notes as tested. **Step 4:** PASS. **Step 5:** Commit `feat(engine): windowed analysis read with evidence`.

### Task 8: Resource policy and the `compute_analysis` task

**Files:** Create `analysis/task.py`; Modify `context.py`, `api/events.py`; Test: `tests/analysis/test_task.py`

**Interfaces — Produces:**
```python
COMPUTE_TASK = "compute_analysis"
def interactive_ceiling_rows(profile: Profile) -> int            # = profile.batch_rows (starting value; tuned by Task 11)
def estimate(req: SeriesRequest, batch_rows: int, priority: Priority) -> ResourceEstimate  # io kind; memory_mb = max(32, ceil(batch_rows * (6 + n_outputs) * 8 * 4 / 1e6))
def compute_handler(ectx: EngineContext) -> TaskHandler
def submit_compute(ectx: EngineContext, req: SeriesRequest) -> str   # reuses an active task with identical params; loop thread only
# EngineContext gains: .analysis_cache, .analysis (AnalysisService); registers COMPUTE_TASK
# events: "analysis.updated" {instrument_id, tf, source, start_ts, end_ts}, coalesced per (instrument_id, tf, source)
```
Handler: plan once; loop `execute(plan, max_chunks=max(1, lease.batch_rows // CHUNK_BARS), should_stop=tc.token.is_cancelled)` then `await tc.checkpoint({"chunks_done": n})` and `tc.progress(frac)`; on pressure holds the lease notes are already recorded by `checkpoint`; at the end publish `analysis.updated` and `tc.set_result({"chunks": n})`. A resumed or interrupted task re-plans (done chunks are valid, so nothing repeats).

- [ ] **Step 1: Failing tests:** `test_submit_reuses_identical_active_task`; `test_handler_computes_all_stale_chunks_and_publishes_event`; `test_background_task_holds_under_critical_pressure_and_resumes` (fake pressure to Critical via `rm.on_pressure`, task `running` stops advancing, resumes on Normal, task notes contain "held for"; follow the pattern in `tests/tasks`); `test_batches_halved_note_under_elevated`; `test_cancel_stops_between_chunks_and_cache_stays_consistent`; `test_shutdown_while_computing_within_budget` (ctx.stop() completes ≤ 4 s with a long task); `test_over_budget_estimate_fails_fast_with_plain_message` (tiny profile); `test_interactive_ceiling_values` per profile; lease-leak is covered by the autouse fixture.
- [ ] **Step 2:** FAIL. **Step 3:** Implement and wire into `EngineContext.__init__` next to the other `queue.register` calls; add `analysis.updated` to the coalescing map in `api/events.py`. **Step 4:** PASS. **Step 5:** Commit `feat(engine): compute_analysis task and resource policy`.

### Task 9: API routes

**Files:** Create `api/routes/analysis.py`; Modify `api/app.py` (include router), the CORS expose list (search for where `EXPOSED_HEADERS` is consumed), `openapi.py` outputs; Test: `tests/api/test_analysis_api.py`, extend `tests/test_openapi.py`

**Interfaces — Produces:**
```
GET  /analysis/indicators            -> list[IndicatorDef]
POST /analysis/series                -> Arrow IPC (media type application/vnd.apache.arrow.stream), evidence in schema metadata,
                                        headers X-Evidence-Kind=calculated, X-Source, X-Volume-Scope, X-Adjust, X-Provisional (true|false), or
                                        202 {"task_id": str} when uncached work exceeds the interactive ceiling
POST /analysis/cache/clear           -> {"cleared_bytes": int}; audited (kind "settings", detail names the action only)
body of series: {instrument_id, tf, source?, adjust="split", sessions="all", start, end, specs: [{id, params}]}
```
Flow in the route (async): validate specs → `to_thread(plan)` → if `stale_chunks * CHUNK_BARS <= interactive_ceiling_rows(profile)` run `execute` + `read` inside `async with rm.lease(estimate(..., "interactive"))` via `to_thread`; else `submit_compute` and return 202. Provisional = coverage `history_floor_ts` not null or an active `sync_bars` task for the same instrument and tf. Default `source` = the dataset's primary coverage row; an unknown instrument or no dataset → 404 `bars.no_data`-style error.

- [ ] **Step 1: Failing tests:** `test_indicators_lists_nine_with_bounds`; `test_series_returns_arrow_with_evidence_and_headers`; `test_series_requires_token_and_host` (reuse the security test pattern); `test_series_bad_params_error_shape` (`{code, message, hint}`); `test_series_202_when_over_ceiling_then_result_after_task` (monkeypatch ceiling to 0, poll `/tasks/{id}` to completed, repeat the request: 200 and identical bytes to a run with the ceiling raised); `test_series_provisional_while_history_floor_set`; `test_series_window_too_large_422`; `test_series_works_offline` (network mode offline); `test_cache_clear_audited`; `test_openapi_includes_analysis_routes`.
- [ ] **Step 2:** FAIL. **Step 3:** Implement; then `make typegen` and commit regenerated `app/src/engine/openapi.json` and `schema.d.ts`; `make typegen-check` clean. **Step 4:** PASS. **Step 5:** Commit `feat(engine): analysis API`.

### Task 10: Instrument deletion cascade

**Files:** Modify `api/routes/instruments.py` (the delete route) and/or `InstrumentRepo`; Test: `tests/api/test_instruments_api.py` addition

- [ ] **Step 1: Failing test:** `test_delete_instrument_clears_analysis_cache` (compute a series, delete the instrument, `cache.size_bytes()` has no rows for that id; re-add the same symbol and compute again recomputes — Review Focus 5).
- [ ] **Step 2:** FAIL. **Step 3:** Call `ctx.analysis_cache.drop_instrument(id)` in the same code path that deletes bars. **Step 4:** PASS. **Step 5:** Commit `fix(engine): clear analysis cache with an instrument`.

### Task 11: Benchmark, tuning, docs (M4)

**Files:** Create `engine/bench/analysis_compute.py`, `docs/ANALYSIS.md`, an ADR (next number in `docs/adr/`); Modify `docs/HARDWARE.md`, `docs/DATA.md`, `docs/RESOURCE_MANAGEMENT.md`, `docs/KNOWN_LIMITATIONS.md`, `docs/PROGRESS.md`, `docs/VERIFICATION.md`, rulings file

- [ ] **Step 1:** Write the bench (offline): `--profile economy --bars 2600000 --tf 1m` synthesises bars into a tmp data dir, runs all nine indicators over the full series cold, warm and after appending 100 bars; prints peak `phys_footprint` (use `hardware/footprint.py`), wall times, cache size; fails non-zero if peak exceeds the profile budget or cache size exceeds its cap. A unit test `tests/bench/test_analysis_bench_smoke.py` runs it with `--bars 20000`.
- [ ] **Step 2:** Run on Economy against a tmp dir. Record in HARDWARE.md and as a ruling: peak memory, times, cache size, and the interactive ceiling chosen (adjust `interactive_ceiling_rows` and the cap values only through that ruling and a test update).
- [ ] **Step 3:** Docs: ANALYSIS.md (definitions, params and bounds, warm-up, null and flag rules, OBV restart, VWAP anchor, fingerprint chain, provisional rule), ADR (cache design incl. R2 outcome, hash-collision acceptance), DATA.md (analysis outputs are `calculated`), RESOURCE_MANAGEMENT.md (cache cap row, task type, interactive ceiling), KNOWN_LIMITATIONS.md entries (prepends shift recursive values; VWAP not above 4h; relvol not time-of-day adjusted; OBV restart; hash collisions), PROGRESS.md (M0–M4), VERIFICATION.md (engine-side owner checks: none needing the chart yet).
- [ ] **Step 4:** `make lint test`: pristine, no warnings. **Step 5:** Commit `docs: phase 2A.1 analysis engine, benchmark and rulings`.

### Task 12: Final check and review hand-off

- [ ] **Step 1:** `make lint test` from the repo root; paste the tail of the output into the PROGRESS entry only if anything differs from "pristine".
- [ ] **Step 2:** `uv run pytest -q tests/test_no_raw_http.py tests/analysis tests/api/test_analysis_api.py`: PASS.
- [ ] **Step 3:** Request a whole-branch review (superpowers:requesting-code-review) against the design doc and this plan; fix findings as separate `fix(engine): …` commits.
- [ ] **Step 4:** Do not merge or push; report the branch to the user and start the 2A.2 chart plan on their word.

## Self-review notes

- **Spec coverage:** §3 goals → Tasks 1–9; §5 evidence → 1, 7; §6 indicators and quality rules → 1–3, 6, 7; §8 resource policy → 8, 9; §9 cache (attach, disposable, caps, chain, tail, exactness) → 0, 5, 6, 7; §10 API/events/types → 8, 9; §12 tests → spread through 1–10; §13 bench → 0, 11; §14 docs → 11; chart (§11) is 2A.2.
- **Deliberate narrowing from the spec:** the series API takes `start`/`end` only (no `before`+`limit`); the chart derives them from its loaded window. The separate "sealed" notion is replaced by the chain key itself (the partial last chunk and any revised chunk mismatch automatically), which gives the same behaviour with less machinery (`test_new_bar_recomputes_only_last_chunk`).
- **Type consistency:** `ResolvedSpec`, `SeriesRequest`, `Plan`, `ChunkKey`, `StoredChunk`, `KernelInput`, `State`, `COMPUTE_TASK` are defined once (Tasks 1, 2, 5, 6, 8) and reused by those names.
