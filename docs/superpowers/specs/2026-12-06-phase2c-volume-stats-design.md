# Phase 2C: volume analysis and statistics — design

Status: draft for approval. Builds on the 2A design and 2B (stacked on `feat/phase2b-indicators`; 2B is not merged yet). Binding rules of 2A/2B (chunk cache, evidence, flagging, resource policy, local-only) are unchanged. Spec: `PRODUCT_SPEC.md` §7.4.

## 1. Intent
Answer §7.4's questions from candles alone: does volume support the move, did a breakout have participation, does volume differ from its normal for that time of day, did past breakouts fail. Output is evidence with limits, never a verdict: no "bull trap" labels, and the evidence text says what OHLCV cannot show (§7.5).

## 2. Scope
Three new indicators on the existing engine, plus one statistics endpoint and a small panel.

| Id | Definition | Outputs | Needs |
|---|---|---|---|
| `relvol_tod` [n=20] | volume / mean volume of the same time-of-day slot over the previous n sessions (current bar excluded). Slot = bar open in exchange time (equity, America/New_York) or UTC (crypto). Intraday only. Null until a slot has n earlier sessions | `value` | volume, intraday |
| `pv_flow` [n=20] | rolling sum of sign(close − previous close) × volume over n, divided by the sum of volume over n, in [−1, 1]; `div` = +1 when the n-bar price change is up and flow ≤ 0 (rising price, volume not backing it), −1 when price down and flow ≥ 0, else 0 | `flow`, `div` (float, flag-kind) | volume |
| `breakout` [n=20, rv=20] | a bar breaks out up (down) when its close is above the highest high (below the lowest low) of the previous n bars. `value` = the bar's relative volume (volume / mean of previous rv volumes) on breakout bars, null elsewhere; `dir` = +1/−1/0 | `value`, `dir` | volume |

Statistics endpoint `POST /analysis/stats` (same auth, error shape, instrument/tf/source/adjust/sessions/range as `/analysis/series`; range capped as 2A): JSON with
- log-return distribution: count, mean, stdev, skew, excess kurtosis, quantiles (1, 5, 25, 50, 75, 95, 99 %), 20-bin histogram, historical VaR/ES at 95 % (positive loss numbers);
- volume by time of day: mean relative volume per slot (intraday only);
- breakout history: count, share whose close fell back inside the prior range within n bars ("failed" = reversal evidence, not a prediction), and median relative volume of failed vs held breakouts.
Plus the evidence block (same fields as series, kind `calculated`, notes with the OHLCV limits). Stats are computed on demand, single pass, inline only, under an interactive lease and the 20,000-bar window cap of the series route (plan ruling (a); there is no background task path); not cached in 2C (a result is small and cheap relative to the series cache). Nothing is stored.

Non-goals: order-book, volume profile, CVD, open interest (§7.5, need data we do not have); patterns, support/resistance (2D); cross-instrument (2E); new cache layout.

## 3. My calls (open to correction)
- Stats are a separate endpoint, not indicators: they are summaries, not per-bar series, so the one-row-per-bar contract stays intact.
- `relvol_tod` carries per-slot rolling state (≤ n recent volumes per slot; at most 1,440 slots), bounded and chunk-safe; chunked == one-shot bit for bit, tested like all kernels. Equity sessions=rth and sessions=all give separate slot sets.
- Missing-volume bars: all three are null on a missing-volume bar and the bar does not enter any window; null reason `missing_volume` as in 2A/2B. Genuine zero volume is computed and flagged.
- Timeframes ≥ 1D: `relvol_tod` is unavailable (as `vwap`); `pv_flow` and `breakout` work on all.
- Cluster for independence metadata: `volume_flow` for all three.
- Chart: `relvol_tod` and `pv_flow` in sub-panes (reference 1.0 and 0), `breakout` drawn as markers on the price pane (up/down arrows sized by nothing, colour by direction, a shape cue as well as colour) with the relative volume in the legend. Stats shown in a "Statistics" tab of the Evidence drawer (histogram as a plain SVG bar chart, tables, text alternative) — not a new screen.
- Equity 1h/4h derived bars carry regular-hours-only volume; evidence notes repeat the volume scope as 2A does.

## 4. Tests and docs
Golden/hand-checkable cases per definition, hypothesis chunked == one-shot and append tests for the three kernels, quality tests (gap, missing volume, flat), stats tests against numpy-free reference computed in the test, API tests (auth, Host, error shape, the 20,000-bar window cap; stats are inline only), bench extended with the three indicators on Economy. App: vitest for placement, markers, the Statistics tab. Docs: ANALYSIS.md, KNOWN_LIMITATIONS, DATA.md volume notes, rulings, PROGRESS, VERIFICATION owner checks.

## 5. Milestones
2C.1 engine (indicators E1, stats endpoint E2, bench and docs E3); 2C.2 chart (C1 placement and markers, C2 Statistics tab and docs). Banded reviews, one final review.

## 6. Left to the builder
Exact slot keying at DST changes and early closes (document), histogram bin edges (equal width between the 0.5 and 99.5 percentiles, outliers in the end bins), marker drawing details.
