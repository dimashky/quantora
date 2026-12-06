# Phase 2E: relationships and regimes — design

Status: draft for approval. Builds on 2A–2D (binding for everything not restated: evidence, flagging, resource policy, local-only, stateless-inline pattern of stats/levels/patterns). Spec: `PRODUCT_SPEC.md` §7.8 (regimes), §7.9 (cross-market), §7.5 (no claims beyond OHLCV).

## 1. Intent
First multi-instrument work. Let the researcher see how an instrument moves with others (correlation, beta against a chosen benchmark, how that relationship changed lately) and what environment it is in now and has been in (trend, volatility, momentum, drawdown state), each with plain definitions, sample sizes and limits. Never causation, never a forecast, never a single "market direction".

## 2. Scope
One plan, three pieces: `POST /analysis/correlation`, `POST /analysis/regimes`, and two Evidence-drawer tabs ("Relationships", "Regimes").

Non-goals: lead/lag and cointegration, sector/index data feeds (the benchmark is any instrument the user already has), economic-condition links (§7.9 last examples need external data), liquidity-stress regime (not measurable from OHLCV; stated in the docs, not faked), regime shading on the chart (a later nicety), forecasting evaluation by regime (belongs with the forecasting phases), caching.

## 3. Definitions (float64, deterministic)

**Alignment.** Each instrument uses its own dataset of the chosen timeframe (source = the dataset's primary unless given per instrument; adjust and sessions apply to all). Bars are aligned by **key**: for intraday timeframes the key is the bar open timestamp (exact match); for 1D and above the key is the calendar date of the bar's session (America/New_York session date for equities, UTC date for crypto). Only keys present in **every** requested instrument are used. Returns are log returns between **consecutive common keys** (so a Monday return after a weekend is Friday→Monday for both an equity and a 24/7 asset; nothing is interpolated or filled). The result reports `aligned_bars`, per-instrument bars, and `dropped` counts. Fewer than 30 aligned returns → statistics are null with a plain note. Window cap: at most 20,000 bars per instrument read; at most 12 instruments.

**Correlation** (`POST /analysis/correlation`): body `instrument_ids` (2..12; the first is the **base**), `tf`, `adjust`, `sessions`, `start`, `end`, `window` [60] (rolling length, 10..500), optional `benchmark_id` (must be in the list; default the first other instrument). Response:
- `matrix`: Pearson correlation of aligned log returns for every pair (null where undefined), plus `spearman` matrix (rank correlation, ties averaged), and `n` (aligned returns).
- `pair`: base vs benchmark: `beta` (OLS slope of base returns on benchmark returns), `alpha_per_bar`, `r2`, `corr`, residual stdev; `recent` (last `window` returns), `prior` (the `window` before it), `full`: corr for each with `n`, and `change` = recent − prior with a Fisher-z 95 % interval for each corr (stated to assume independent returns, which overstates certainty; documented); `rolling`: up to 400 points `{ts, corr}` sampled evenly from the rolling-window correlation of the pair (the full series is computed, then thinned for transfer).
- `notes` always include: correlation is not causation; computed on log returns of aligned bars at this timeframe only (correlations differ by timeframe); based on the chosen date range; outliers are not removed.
Evidence block with per-instrument datasets (source, adjust, sessions, flagged counts, provisional).

**Regimes** (`POST /analysis/regimes`, single instrument): per bar, **causal** labels using only data up to that bar:
- `trend`: `up` when close > SMA(50) and SMA(50) rose by more than 0.1 % over 10 bars; `down` mirrored; else `sideways` (null until 60 bars).
- `volatility`: ATR(14)/close percentile within the trailing 250 bars: `high` ≥ 0.8, `low` ≤ 0.2, else `normal` (null until 250 bars... uses all available bars once at least 60, and says so: `min_history` field).
- `momentum`: ROC(12) percentile within the trailing 250 bars: `strong_up` ≥ 0.9, `strong_down` ≤ 0.1, else `none`.
- `drawdown`: from the running 250-bar high: `correction` when the close is ≥ 10 % below it; `recovery` when it was in `correction` within the last 60 bars and is now < 10 % below but not at a new 250-bar high; else `none`.
Response: `current` (the four labels at the last bar with the numbers behind them), `segments` per dimension (runs of one label: start_ts, end_ts, bars, label; at most 200 most recent), `summary` per dimension and label: share of bars, number of segments, mean duration in bars, mean and stdev of log returns **in** that label (labelled with the sample size, ignoring autocorrelation), `definitions_version: "2e"`, evidence, notes: labels describe past conditions using fixed thresholds; they say nothing about what follows; "liquidity-stressed" is not offered because OHLCV cannot show it. No composite regime and no score.

## 4. Chart / UI
Evidence drawer gains two tabs, as real text:
- **Relationships**: a comparison picker (up to 5 other instruments from the user's instruments, keyboard operable), the correlation matrix as a table (with a text-first reading: "BTCUSDT and ETHUSDT: correlation 0.82 over 1,420 aligned daily returns"), the pair block (beta, R², recent vs prior with intervals) and a small SVG rolling-correlation line with its values available as a table, plus the notes.
- **Regimes**: current labels with their numbers in a sentence each, then per-dimension summary tables and the most recent segments list.
Defaults: no comparison instruments selected (the tab explains what to pick); nothing is computed until the tab is open. Colour is never the only cue.

## 5. Engine and resources
Both endpoints are stateless, inline, uncached, under an interactive lease, using the existing bar reader (`read_window`-style, capped) and the SMA/ATR/ROC kernels as pure functions; correlation reads each instrument sequentially (never all in memory at once beyond the aligned return arrays). Strict JSON (null, never NaN), plain-language errors (unknown instrument, no dataset for the timeframe, fewer than 30 aligned returns is a result with nulls and a note, not an error), token/Host checks.

## 6. Approaches considered
Alignment by exact timestamp everywhere was rejected: it makes equity-vs-crypto daily correlation impossible because their daily keys differ. Per-instrument return series aligned afterwards (rather than prices aligned then returned) was rejected: it pairs unrelated multi-day returns across a weekend. Regimes as a cached chunked indicator was rejected for 2E: percentile labels need a trailing-250 window per kernel and 4 label columns for little gain; stateless is cheap (≤ 20,000 bars) and consistent with levels/patterns.

## 7. My calls (open to correction)
Thresholds above (0.1 %, 250/60 bars, 0.8/0.2, 0.9/0.1, 10 %, window 60) are fixed, documented defaults, not parameters, except `window`. Benchmarks are user-chosen instruments. Liquidity-stress is deliberately absent. No regime shading yet.

## 8. Tests and docs
Engine: hand-checkable correlation/beta/Fisher-z cases against independent plain loops; alignment cases (equity 1D vs crypto 1D across a weekend, intraday overlap only in RTH, missing bars, one instrument shorter); fewer-than-30 note; strict JSON; auth; lease leak; regime label hand cases, causality test (appending later bars never changes earlier labels), summary arithmetic. App: vitest for both tabs and hooks (stale-guarded), picker keyboard, accessible tables; one e2e. Docs: ANALYSIS.md, KNOWN_LIMITATIONS, rulings, PROGRESS, VERIFICATION.

## 9. Left to the builder
Exact Spearman tie handling details, the thinning rule for the rolling series, SVG drawing details.
