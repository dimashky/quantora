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
