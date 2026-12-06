# Phase 2A.1 engine rulings

Spikes from Task 0 (`engine/bench/analysis_spikes.py`). Machine: Apple M3 Pro, 18 GB RAM, macOS 27.2.1, Python 3.12, numpy 2.5.5, duckdb 2.0.1. Offline, tmp dirs only.

## R1. Kernel implementation: pure-Python loop on a float list

`uv run python bench/analysis_spikes.py kernels`, 2.6M float64 values, one pass = EMA(20) + Wilder RSI(14) (three recurrences):

| Option | Time | Bit-identical whole vs 4,096-row pieces with carried state |
|---|---|---|
| Python loop on a float list | 0.29-0.32 s | yes |
| numpy array, scalar loop | 0.48-0.50 s | yes |
| `pandas.Series.ewm(adjust=False)` | 0.07-0.10 s | not applicable: no carried state, so it cannot resume from a chunk boundary |

The two loop variants also agree with each other bit for bit. Ruling: recursive kernels use the **pure-Python loop on a float list** (fastest option that is bit-exact with carry); numpy is used only for array hand-off and the non-recursive kernels. Estimate for all nine indicators (about 7 recurrences, 7/3 of one pass): about 0.7 s cold on 2.6M bars, well inside the 8 s limit. The estimate ignores the vectorised rolling kernels and the DuckDB read; Task 8's bench measures those.

## R2. ATTACH with concurrent write transactions: works

`attach`: a MarketDB-like connection with `ATTACH` of a second file; two threads, each on its own cursor, opened a write transaction (one on the main catalog, one on the attached catalog), held both open together (0.2 s overlap) and committed 2,000 inserts each. No errors; both commits landed. `SET memory_limit = '1GB'` read back through a cursor as `953.6 MiB`, so the limit is shared by the attached catalog. Ruling: Task 5 proceeds as written (attach the cache catalog; no second-instance fallback).

## R3. Cache-hash cost: well under the limit

`hash`: 2.6M synthetic bars, `SELECT bit_xor(hash(ts, open, high, low, close, volume)) FROM bars WHERE ts >= ? AND ts < ?` per 4,096-row span, 106 spans sampled: median 0.47-0.50 ms, p95 0.56-0.58 ms, max 0.81 ms (one run saw 3.76 ms on the first query). The limit is 5 ms. A full-table hash takes about 4 ms. Ruling: hash each chunk's span directly, no batching. The hash is order-independent (`bit_xor`) and 64-bit; collisions are accepted per the Global Constraints.

## R4. Benchmark results and the interactive ceiling: ceiling unchanged, one cache problem found

`uv run python bench/analysis_compute.py --profile economy --bars 2600000 --tf 1m` (Task 11; 2026-12-06, commit 7ccba64, same machine; offline, tmp data folder; result in `engine/bench/results/analysis_compute_economy.json`). 2.6M bars, 636 chunks, nine indicators (14 outputs) in two requests, run as `compute_analysis` tasks.

Before the fix (first run, commit 7ccba64; the fix is described below):

| Measure | Result | Limit |
|---|---|---|
| Peak `phys_footprint`, whole run | 418.6 MB (cold compute 418.6, warm 143.5, append 147.1, synthesis 120.1; baseline 73.1) | Economy budget 2,560 MB |
| Cold compute, all chunks | 32.65 s | none set |
| Warm: plan / no-op task | 0.13 s / 0.21 s | |
| Window read of 20,000 bars (both requests) | 3.5 s cold, warm and after the append | |
| 100 appended bars | 1.24 s, one chunk per request recomputed | |
| Cache after cold (stored / on disk) | 294.9 MB (281.3 MiB) / 366 MB (349 MiB) | cap 512 MiB |

Ruling: **`interactive_ceiling_rows` stays `batch_rows` (50,000 / 100,000 / 250,000), and the cache caps stay (512 MiB / 1 GiB / 2 GiB).** Memory is not the constraint: the whole-run peak is 16% of the budget, and a batch of 12 chunks adds little to the baseline. The ceiling is set by latency. Cold compute is about 12 microseconds per row for nine indicators, so a ceiling of 50,000 rows is about 0.6 s of inline work on Economy (about 3 s at 250,000 on Performance), an acceptable wait for a request that otherwise becomes a task. The cache is 55% of its cap for a 5-year 1m series with every indicator, so one large dataset fits, but a second does not (two datasets at 55% of the cap are 110%): two 5-year 1m datasets with every indicator thrash on Economy, each switch evicting about 44% of a series, which the next view recomputes. Corrected after the final review (listed in KNOWN_LIMITATIONS). No value changed, so no test changed (`test_interactive_ceiling_values` still holds the three values).

**Fix (follow-up to Task 11, commit 51bbae2, `CACHE_SCHEMA_VERSION` 2).** The bench found that reading cached chunks was slow: a 20,000-bar window of cached values took 3.5 s, and the series-wide `first_valid` scan 45.5 s for one never-valid output (636 chunk fetches at about 71 ms). Profiling: the key lookup is 0.3 ms, but fetching one chunk's `payload` BLOB took about 46 ms on the bench cache because DuckDB stores the column ZSTD-compressed. Result: the per-chunk scan cost fell from about 71 ms to about 5.5 ms (about 13 times; 45.5 s to 3.53 s over 636 chunks). Verified on a synthetic table (DuckDB 2.0.1): the fetch alone went from 4.8 ms to 0.19 ms (about 25 times), with the file 1.9 times larger. Fix: `payload BLOB USING COMPRESSION uncompressed` in the `ac.chunks` DDL (cache catalog only; the market database is untouched), and `CACHE_SCHEMA_VERSION` 1 to 2 so existing caches are discarded and rebuilt. Guard: `test_payload_is_stored_uncompressed` reads the applied compression from `pragma_storage_info`. The scan now runs once per spec instead of once per output, and stops when every output has a value (`test_first_valid_scan_fetches_each_chunk_once_per_spec`).

Re-run (`bench/analysis_compute.py --profile economy --bars 2600000 --tf 1m`, commit 51bbae2): peak 412.4 MB; cold 31.44 s; warm read of the 20,000-bar window 0.44 s (was 3.5 s; 0.43 s after the append); append 0.51 s; first_valid scan 3.53 s (was 45.5 s); cache 294.9 MB counted, 428 MB on disk (was 366 MB), cap unchanged.

Accepted: the cap counts logical bytes, so on-disk size is about 45% above it (about 742 MiB at the 512 MiB cap on Economy). The remaining 3.5 s scan applies only to a never-valid output on a 2.6M-bar series (about 5.5 ms a chunk, dominated by decoding the Arrow payload). Storing the first valid index per spec in the cache would remove it; not built (it needs a cache layout change and design).

## R5. Task 8 checkpoint granularity: per batch, accepted

`compute_analysis` calls `checkpoint()` once per batch of `lease.batch_rows // 4096` chunks (12 on Economy, 24 on Balanced, 61 on Performance; halved under memory pressure), not once per chunk as the design text (§8) says. Ruling: accepted. A checkpoint persists resume state and is where pause and pressure holds take effect, so those lag by at most one batch (about 12 chunks, about 0.6 s of compute on Economy at the measured rate). **Cancel and shutdown poll the cancel token before every chunk**, so they stop within one chunk and the 4 s shutdown budget holds. Nothing is lost on a stop: completed chunks are the checkpoint, and a resumed task plans again and finds them valid.

## Deferred (from this task)
- Persisting the first valid index per spec (R4: the never-valid scan is 3.5 s on 2.6M bars).
- The cache cap is logical, not on-disk bytes (on disk about 45% larger).
