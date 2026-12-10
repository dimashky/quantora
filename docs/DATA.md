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
- **Live chart preview:** Binance shows the open kline and its current close. Alpaca stock and ETF charts stream IEX during its venue hours and switch to 15-minute-delayed SIP during the overnight exchange session in Extended Hours. The price and forming candle carry their feed label. The preview is held in memory. Analysis, forecasts, and exports use saved bars.
- **Revisions:** each sync re-fetches an overlap window (last 3 intraday bars, last 5 daily sessions). Changes are updated and logged as `revised` issues.
- **Sync order (newest first):** a dataset's first sync walks back from now in windows of 1,000 bars (2,000 for equities), each fetched forward page by page, down to the requested start or the provider's earliest date. It stops early after 30 days of empty windows below the oldest bar found. Until a bar is found, each empty window doubles the width of the next, so a symbol with no recent bars (delisted, halted) reaches its history in a few requests. While older history is pending, `coverage.history_floor_ts` holds how far back it goes. A later sync catches up forward first, then continues the walk from the oldest stored bar. The app's follow syncs only catch up. After each window, the first 128 bars above it are validated again with the window's tail, so an outlier or gap at the window edge is still flagged. Datasets synced before this change have no floor and are never walked back.
- **`data.updated` during a sync:** published at most once a second for the range changed since the last one, and once more when the sync ends or stops.
- **Validation (flag, never fix):** OHLC consistency, missing, zero or negative volume, duplicate timestamps, calendar gaps, and outliers (more than 10 times the median absolute 1-bar return over 100 bars).
- **Calendars:** `exchange_calendars` XNYS supplies equity trade dates and regular hours. Since December 6, 2026, Extended Hours also includes the consolidated overnight session from 21:00 on the evening before a trading date to 04:00 New York time. The daytime windows run from 04:00 through 20:00 (17:00 on early-close days), with post-market starting at the regular close. The schedule uses local New York time through DST. Crypto trades 24/7.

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

## Forecast inputs (phase 3B)

The 3A volume rule stays. With `volume: "auto"`, volume is sent only when no context bar is flagged `missing_volume`. The stored zero of a missing-volume bar is never sent as a measurement. A bar flagged `zero_volume` is a measured zero and is sent. `omit` drops the volume column.

**What omitting volume does to price samples.** Measured on an Apple M3 Pro, 18 GB (19327352832 bytes), macOS 27.2.1 (`engine/bench/results/phase3b/spike3_contract.json` key `d_volume`, commit `988d81d`). Omitting volume shifts the horizon median close by 0.81 of the real-volume cross-sample standard deviation (file `shift_over_real_std` -0.8108312423794038; threshold 0.5). The shift is material. Omitted volume matches an explicit zero volume and zero amount exactly at the same seed. Supplying `amount` matches `amount = volume * mean(open, high, low, close)` exactly (file `max_abs_diff` 0.0). Samples are not calibrated probabilities.

**Turnover disclosure.** A forecast records `turnover_kind` as `measured`, `derived_by_model` or `none`. Stored equity datasets keep `turnover_kind=none` (shares, no turnover column). When volume is sent and turnover is not, the official code derives `amount` and the evidence says `derived_by_model`. Crypto sends the stored turnover only when coverage says `measured` and the column has no nulls; the evidence then says `measured`. When volume is omitted, turnover is omitted and the evidence says `none`.

**Wall clock.** Equity forecast timestamps use `America/New_York`. Crypto uses `UTC`. On the same machine and file (key `c_timestamps`), New York versus UTC moves the horizon median close by 3.31, against a two-seed gap of 0.48 (horizon ratios 1.41 versus 0.20). The difference is outside seed noise, so the equity timezone stays `America/New_York`. The measured window crosses the 2026 DST change (`includes_pre_dst_2026_03_06` and `includes_post_dst_2026_03_09`). In that window, 09:30 America/New_York falls at UTC hour 13 and at UTC hour 14 (`utc_hours_of_0930` `[13, 14]`). A missing day (`2026-03-04`) did not raise (`gap.raised` false).

**Future timestamps.** Crypto, and any fixed-width step, uses `bar_end_ms` (month-aware). Equity 1m to 30m uses the session calendar's expected opens for the requested sessions. Equity 1h and 4h are the distinct bucket starts of the future regular 30m opens, anchored at 09:30 America/New_York. Equity 1D is 00:00 America/New_York of each following session day. Equity 1W and 1M are 00:00 America/New_York, stepped by a calendar week (7 days) and a calendar month from the last bar's New York date. Those 1W and 1M stamps are labels for the model's time features. They are not exchange-verified session dates. A horizon the calendar cannot cover is `models.horizon_beyond_calendar`.

## Stored forecasts (phase 3C)

Migration `006_forecasts.sql` adds `forecasts` and `evaluations`. A forecast row holds the resolved request, the model identity, the evidence, the timings, the resources, the float32 array, the channels, the checksum, and `ts_future`. It does not hold the outcome bars.

Outcomes are joined when a forecast is read, at `(instrument_id, timeframe, source, ts_future)`. A timestamp with no stored bar is pending. Editing a bar after the forecast changes that joined close. It does not change the stored array or the context hash, because the context is the bars at or before `as_of`.

Interactive rows keep the last 200 and stop at 256 MB. `POST /forecasts/clear` deletes those rows and writes an audit row (`forecasts` / `clear`). Evaluation rows keep the last 10. Deleting an evaluation deletes its forecast rows. A walk that would pass 256 MB stops with `models.history_full` and leaves the origins it already stored.

A baseline (`baseline:last`, `baseline:drift`, `baseline:ma`, `baseline:seasonal`) is a statistical estimate, evidence kind `statistical_estimate`. Last close, the moving average, and the seasonal naive each store one path. The drift random walk stores seeded sample paths. A model forecast stays `model_forecast`.

The seasonal length is a stated convention, not a fitted period. Daily bars use 5. Weekly uses 4 and monthly uses 12. Intraday uses one session: a UTC day for crypto (1m is 1440 bars) and a regular session for equity (1m is 390 bars). That equity length stays one regular session when `sessions` is `all`. A context shorter than that season repeats the last close and says so.

Walk-forward steps by the horizon, so the future windows do not overlap. The step is stored on the evaluation. A walk scores at most the latest 20,000 stored bars of the named source. The evaluation records that window: its first and last timestamps, the bar count, and whether older bars were left out. Metrics use classified origins only: MAE, RMSE, and directional accuracy on the close. For a sample-path model, interval coverage, when a run has at least two paths, is the share of steps whose actual close sits inside the lowest and highest drawn close. That band widens as the sample count grows. `interval_low` and `interval_high` stay empty on those rows. Fewer than 20 classified origins is `small_sample`. The calibration statement stays uncalibrated. An evaluation stores its id and does not set `calibrated`.

## Chronos-Bolt small (phase 3D)

`chronos-bolt-small` returns the trained quantile levels of the close: 0.1, 0.2, 0.3, 0.4, 0.5, 0.6, 0.7, 0.8 and 0.9. The stored array is `[Q, H, 1]`, distribution `quantiles`, channel `close`. It does not draw paths and it does not forecast volume. A requested sample count is ignored, and the evidence says so. The levels are not calibrated probabilities.

The context cap is 2048 and the horizon cap is 64, the model's `context_length` and `prediction_length` from spike 5. A longer context is refused. The encoder would otherwise keep only the last 2048 steps. A longer horizon is refused. Past 64 steps the model appends its own quantiles and forecasts again unless `limit_prediction_length` is set. The adapter calls `predict` once with that limit on.

On a quantile walk the point close is the stored level nearest 0.5. Interval coverage uses the lowest and highest stored levels. `interval_low` and `interval_high` are those levels (0.1 and 0.9 for this model). They do not change when the requested sample count changes.

The gate is 1 GB of `phys_footprint` and 5 seconds at context 512, horizon 48, on CPU. The measured CPU peak is 543262256 bytes and the measured horizon-48 latency is 0.0104 seconds. Catalog `peak_mb` is 648. MPS peak on the same machine is 599065944 bytes. 16 GB stays an owner check.

