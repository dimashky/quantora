# ADR 002: DuckDB for market data, SQLite for app state

Status: accepted

## Context
Market data is large and columnar (hundreds of instruments on daily and hourly bars, full 1m history for a few dozen). App state is small and transactional (settings, watchlists, tasks, audit log).

## Decision
Use **DuckDB** (`market.duckdb`) for bars and related tables, with a profile-set `memory_limit` and a spill directory. Use **SQLite** in WAL mode (`app.sqlite`) for app state. Both have ordered migrations with a pre-migration backup.

## Consequences
- Disk is the source of truth, and memory use is bounded by the profile.
- DuckDB allows a single writer, so writes go through one writer lane.
- Two engines to maintain, with a shared migration runner.
- Bars are stored raw, with no PK index, and split adjustment is applied on read.

## Alternatives
- **A single SQLite database:** weaker for analytical scans over bars.
- **A single DuckDB database:** a poorer fit for frequent small transactional writes.
- **Parquet files only:** no transactions or easy upserts.
