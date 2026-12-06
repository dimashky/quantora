# ADR 007: Analysis chunk cache

Status: accepted

## Context
Phase 2 computes indicators over series of up to millions of bars (5 years of 1m is about 2.6M) on a 16 GB Mac, and recomputes them as bars arrive or older history is prepended. Recursive indicators (EMA, RSI, MACD, ATR, OBV) carry state from the first bar, so a window deep in a series cannot be computed from the window alone.

## Decision
- Indicator values are computed in epoch-aligned chunks of 4,096 bars and cached on disk with the carried kernel state at each chunk's end. A request computes only the chunks that are missing or stale, starting from the stored state of the chunk before.
- The cache is a separate, disposable DuckDB file (`cache/analysis.duckdb`) attached to the market database's instance as catalog `ac`, so there is one memory limit, one thread pool and one temp directory. It has its own writer lock. A schema-version mismatch or unreadable file is deleted and recreated. It is never backed up and is capped per profile with least-recently-used eviction (Economy 512 MiB, Balanced 1 GiB, Performance 2 GiB).
- A chunk is valid when its stored chain key equals the key computed now: a 64-bit hash of the previous link, the chunk's input hash, the indicator instance key, the engine version and the cache schema version. The input hash is computed inside DuckDB over the same adjusted, sessions-filtered rows the compute reads, combined with the span's data-issue rows. Recursive indicators chain on the previous chunk's key; rolling and anchored ones chain on a digest of the previous chunk's carried state.
- Every result read re-checks each chunk's input hash against the plan, so a sync that lands mid-request produces a re-plan, not a wrong result.

### Spike R2 outcome
Task 0 tested ATTACH with two threads holding write transactions open on the main and the attached catalog at once: both committed, and `SET memory_limit` read back through a cursor applied to the shared instance. The fallback (a second DuckDB instance with a carved-out share of the memory limit) was therefore not needed.

### What the input hash relies on
Row hashes are XOR-combined, so identical rows cancel out. This holds only while `merge_bars` keeps one row per `ts` in a dataset and `data_issues` has no duplicate `(kind, start)` rows (the validator skips an existing one). The asset class (insert-only) and the timezone database (past rules are stable) are not in the key because they cannot change for existing chunks. A change to any of these invariants needs a `CACHE_SCHEMA_VERSION` bump or a key change.

### Hash collisions are accepted
Chunk validity rests on 64-bit hashes (the input hash and the chain key). A stale chunk would be served as valid only if a changed chunk hashed to the same value, about 2^-64 per comparison. The cache holds derived values that can be recomputed, nothing in it is precious, and clearing it is one action, so a wider hash (more cost on every plan) was not worth it. A collision is accepted rather than defended against, and is listed in KNOWN_LIMITATIONS.

## Consequences
- A first view of a long series costs one pass over the stale chunks; later views and new candles cost almost nothing. Measured numbers are in [HARDWARE.md](../HARDWARE.md).
- A prepend makes recursive indicators recompute from the break to the end of the series when next viewed, and their values shift slightly. Results are marked provisional while history is pending.
- The cap counts the stored payload and state bytes, not the size of the file on disk (see KNOWN_LIMITATIONS). Chunk payloads are stored uncompressed (schema version 2): a chunk fetch from the ZSTD-compressed column took about 46 ms on the benchmark cache; uncompressed, the per-chunk scan cost fell from about 71 ms to about 5.5 ms (about 13 times) and, on a synthetic table, the fetch alone from 4.8 ms to 0.19 ms (about 25 times). So the file on disk is about 45% larger than the logical bytes the cap counts.
- Changing a kernel or an indicator definition needs an `ENGINE_VERSION` bump; changing the table layout needs a `CACHE_SCHEMA_VERSION` bump. Either discards stale chunks without a migration.

## Alternatives
- **Materialise whole-history columns per dataset in the background:** about 200 MB per ten columns for one 1m dataset, the chart waits for the first run, and every history window the sync adds forces a full recompute.
- **Compute on read with a memory-only cache:** fails on large datasets and would make the later scanner slow.
- **Store the cache inside `market.duckdb`:** mixes disposable values with market data, which is backed up and migrated, and ties cache writes to the market writer.
- **A second DuckDB instance:** needs its own memory share carved out of the profile limit; unnecessary after R2.
- **A wider hash (128 bit):** removes the accepted collision risk at a cost on every plan, for data that can be recomputed.
