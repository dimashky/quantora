# Data model and integrity

Source: design §5.

## Storage
**DuckDB `market.duckdb`** has one writer lane and a `cursor()` per worker thread. Tables: `instruments`, `bars`, `corporate_actions`, `coverage`, `data_issues`, `symbol_universe`.

**SQLite `app.sqlite`** (WAL): `schema_version`, `settings`, `watchlists`, `watchlist_items`, `tasks`, `audit_log` (pruned after 180 days; configurable).

## Bars
- Logical key: `(instrument_id, timeframe, source, ts)`. Different sources never overwrite each other, and every read names one source (default: the dataset's `primary_source` in `coverage`).
- `ts` is the bar open time in UTC. Daily equity bars are keyed to the session date at 00:00 America/New_York, and daily crypto bars to 00:00 UTC.
- Bars are stored **raw (unadjusted)**. Split adjustment is applied on read: prices are divided by the cumulative ratio and volume is multiplied by it.
- No PK index. A write goes page, then staging, then in-batch dedupe, then anti-join insert plus update of changed rows, in one transaction, ordered by `(instrument_id, timeframe, ts)`.

## Integrity rules
- **No unfinished bars:** stored only when `open_ts + duration <= now - provider_delay`.
- **Revisions:** each sync re-fetches an overlap window (last 3 intraday bars, last 5 daily sessions). Changes are updated and logged as `revised` issues.
- **Sync order (newest first):** a dataset's first sync walks back from now in windows of 1,000 bars (2,000 for equities), each fetched forward page by page, down to the requested start or the provider's earliest date. It stops early after 30 days of empty windows below the oldest bar found. Until a bar is found, each empty window doubles the width of the next, so a symbol with no recent bars (delisted, halted) reaches its history in a few requests. While older history is pending, `coverage.history_floor_ts` holds how far back it goes. A later sync catches up forward first, then continues the walk from the oldest stored bar. The app's follow syncs only catch up. After each window, the first 128 bars above it are validated again with the window's tail, so an outlier or gap at the window edge is still flagged. Datasets synced before this change have no floor and are never walked back.
- **`data.updated` during a sync:** published at most once a second for the range changed since the last one, and once more when the sync ends or stops.
- **Validation (flag, never fix):** OHLC consistency, missing, zero or negative volume, duplicate timestamps, calendar gaps, and outliers (more than 10 times the median absolute 1-bar return over 100 bars).
- **Calendars:** `exchange_calendars` XNYS built with `start="2000-01-01"`, lazily in the background. Pre-market is 04:00-09:30 and post-market 16:00-20:00 America/New_York (post starts at the early close on early-close days). Holidays are not gaps, and crypto trades 24/7.

## Equity timeframes and sessions
- Fetched natively from Alpaca: 1m, 5m, 15m, 30m, 1D, 1W, 1M. Bars of 30m and below carry a `session` tag.
- 1h and 4h equity bars are **derived locally from 30m bars**, regular hours only, anchored at 09:30. The result is its own dataset (`source=derived:alpaca-30m`, `derived_from` set, evidence kind `calculated`).
- Extended hours are shown at 30m and below; the RTH toggle is disabled above that.
- Alpaca 1D bars include extended-hours volume (verified live in M4); see [Live provider verification](#live-provider-verification).
- Crypto: every timeframe is fetched natively with `session=na`.

## Analysis outputs
Indicator values from the analysis engine (`/analysis/series`) are **`calculated`** evidence, never `observed`: they are derived from stored bars of one named source, adjust mode and session filter, and carry that dataset's `volume_scope`. Their evidence (fingerprint, first valid bar, flagged and null counts, notes, provisional state) travels in the Arrow schema metadata. They are stored only in the disposable analysis cache, never in `market.duckdb`. Definitions and rules: [ANALYSIS.md](ANALYSIS.md).

**Volume scope per statistic.** Every volume-based result states the dataset's `volume_scope` in its evidence: `relvol`, `relvol_tod`, `pv_flow`, `breakout` (its relative volume) and the statistics' `volume_by_time` and breakout volume medians. Binance volume is a single venue (base asset in `volume`); Alpaca SIP volume is consolidated, and Alpaca 1D volume includes extended hours; derived 1h and 4h equity bars carry regular-session volume only. `relvol_tod` compares like with like inside one dataset (one slot of one source), never across sources. Return statistics (`/analysis/stats`) use closes only and are not affected by volume scope. OHLCV cannot show order-book activity or who traded.
**Scan results.** Scanner runs (`scan_runs`, `scan_hits`, `scan_skipped` in `app.sqlite`) store the feature values seen at the run time, with each row's caveats (flagged bars, stale bars, provisional, volume scope, last bar time). They are derived from stored bars of each instrument's primary dataset at the chosen timeframe and are never written back to `market.duckdb`; they are kept for the last 10 runs only and are not refreshed when the bars change. `rel_volume` carries the dataset's volume scope on each row. See [ANALYSIS.md](ANALYSIS.md#scanner-phase-2f).

## Units
Crypto volume is in the base asset and turnover in the quote asset. Equity volume is in shares, and no turnover is stored (`turnover_kind=none`).

## Instruments
Delisted or renamed symbols are marked via `status` and never deleted.

## Import and export
Import is a streamed read, then preview, mapping, validation on a staging table and an explicit commit. Data is tagged `source=import:<filename>`, and files over 2 GB need extra confirmation. Export writes CSV or Parquet with a provenance sidecar `.json`.

## Live provider verification
Binance is verified by `uv run pytest -m live` (no key needed). The Alpaca checks need your own key, which the agent never handles: run `cd engine && uv run python -m tests.live.alpaca_live_check` in your own terminal. It asks for the key (hidden), uses a temporary data folder and writes `engine/tests/live/alpaca_live_results.json` (no key in it). Then `uv run pytest -m live` asserts on that file.

| Check | Result |
|---|---|
| Binance BTCUSDT 1D: the last 10 daily bars sync and none is unfinished (2026-12-02) | Passed. The bar for the current UTC day is not stored. |
| Alpaca SIP daily volume, AAPL 2024-07-01, within 1% of the consolidated 60,402,900 shares (Yahoo Finance history) | **Passed** (user run, paper key, 2026-12-02). Alpaca 60,402,929 vs 60,402,900 (error 0.0%), so `volume_scope` stays `consolidated`. |
| Alpaca 4:1 AAPL split of 2020-08-31 returned by the corporate-actions endpoint, with the actual response shape | **Passed.** Ratio 4.0 on 2020-08-31. Shape: `{corporate_actions: {forward_splits: [{cusip, due_bill_redemption_date, ex_date, id, new_rate: int, old_rate: int, payable_date, process_date, record_date, symbol}]}, next_page_token}`, which matches the adapter. |
| Alpaca 1Day volume vs the sum of 1Min volume (regular session, and all sessions) for 2024-07-01: do daily bars include extended hours? | **Yes, daily bars include extended hours.** 1Day volume 60,402,929 vs 60,369,010 for all 1Min sessions (gap 0.06%) and 52,098,435 for regular only (gap 13.7%). |

Consequence: equity daily volume includes pre- and post-market trading, while locally derived 1h/4h bars are regular-session only. Summing derived bars therefore does not reproduce the daily bar's volume. The raw results are in `engine/tests/live/alpaca_live_results.json`.

## Models (phase 3A)

Weight files live under `<data>/models/<id>/<revision>/`. Migration `005_models.sql` stores the install row and per-backend stats. A missing-volume bar is omitted from a forecast; its stored zero is not sent as a measurement.
