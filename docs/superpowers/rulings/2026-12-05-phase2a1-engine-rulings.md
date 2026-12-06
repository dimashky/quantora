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

| Measure | Result | Limit |
|---|---|---|
| Peak `phys_footprint`, whole run | 418.6 MB (cold compute 418.6, warm 143.5, append 147.1, synthesis 120.1; baseline 73.1) | Economy budget 2,560 MB |
| Cold compute, all chunks | 32.65 s | none set |
| Warm: plan / no-op task | 0.13 s / 0.21 s | |
| Window read of 20,000 bars (both requests) | 3.5 s cold, warm and after the append | |
| 100 appended bars | 1.24 s, one chunk per request recomputed | |
| Cache after cold (stored / on disk) | 294.9 MB (281.3 MiB) / 366 MB (349 MiB) | cap 512 MiB |

Ruling: **`interactive_ceiling_rows` stays `batch_rows` (50,000 / 100,000 / 250,000), and the cache caps stay (512 MiB / 1 GiB / 2 GiB).** Memory is not the constraint: the whole-run peak is 16% of the budget, and a batch of 12 chunks adds little to the baseline. The ceiling is set by latency. Cold compute is about 12 microseconds per row for nine indicators, so a ceiling of 50,000 rows is about 0.6 s of inline work on Economy (about 3 s at 250,000 on Performance), an acceptable wait for a request that otherwise becomes a task. The cache is 55% of its cap for a 5-year 1m series with every indicator, so a second large dataset fits before eviction starts. No value changed, so no test changed (`test_interactive_ceiling_values` still holds the three values).

The bench found two connected problems, **reported, not fixed here** (they need a cache change and a `CACHE_SCHEMA_VERSION` bump, which is outside Task 11):
1. **Reading cached chunks is slow.** A 20,000-bar window of already cached values takes about 3.5 s (about 6 chunks times 9 instances). Profiling a 600,000-bar cache: the key lookup is 0.3 ms (the primary key works), but fetching the `payload` BLOB of one chunk takes 46 ms, because the column is stored ZSTD-compressed and a point fetch decompresses its segment. In an uncompressed copy of the table the same fetch takes 0.3 ms. Fix to evaluate: create `ac.chunks` with `payload` uncompressed (or compress it in Python), then re-run the bench.
2. **The series-wide `first_valid` scan (ledger, Task 7) costs 45.5 s for one output that is never valid** (636 chunk fetches at about 71 ms). A normal output finds its first value in chunk 0 and stops, so ordinary reads pay only problem 1. Once chunk fetches are cheap this scan should be about 0.2 s (636 fetches at 0.3 ms, an estimate, not measured); scanning once per spec, or storing the first-valid index, remains a clean-up.

Also noted: the cap counts stored bytes, and the file on disk was 24% larger (366 MB vs 295 MB), so at the cap the file would be about 635 MB. Not changed (KNOWN_LIMITATIONS).

## R5. Task 8 checkpoint granularity: per batch, accepted

`compute_analysis` calls `checkpoint()` once per batch of `lease.batch_rows // 4096` chunks (12 on Economy, 24 on Balanced, 61 on Performance; halved under memory pressure), not once per chunk as the design text (§8) says. Ruling: accepted. A checkpoint persists resume state and is where pause and pressure holds take effect, so those lag by at most one batch (about 12 chunks, about 0.6 s of compute on Economy at the measured rate). **Cancel and shutdown poll the cancel token before every chunk**, so they stop within one chunk and the 4 s shutdown budget holds. Nothing is lost on a stop: completed chunks are the checkpoint, and a resumed task plans again and finds them valid.

## Deferred (from this task)
- Payload compression and the `first_valid` scan (R4 problems 1 and 2).
- The cache cap is logical, not on-disk bytes.
