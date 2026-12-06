# Phase 2E rulings

Decisions made while building the relationships and regimes endpoints (plan `docs/superpowers/plans/2026-12-07-phase2e-relationships-regimes.md`, task P1). Machine for the benchmarks: Apple M3 Pro, 18 GB RAM, macOS 27.2.1, Python 3.12. Offline, tmp data folder. Chart-side rulings are appended by the chart task.

## Rulings made while writing the plan

- **(a)** Alignment keys: exact open ts for intraday; for 1D and above the session date (America/New_York for equity/etf, UTC for crypto); only keys common to all instruments; returns between consecutive common keys.
- **(b)** `volatility` and `momentum` percentiles use the trailing 250 bars but are emitted once 60 bars exist (field `min_history` states 60; below 250 the percentile is over fewer bars, noted in the evidence).
- **(c)** The base instrument is the first id; `benchmark_id` defaults to the second id.
- **(d)** Fisher-z intervals assume independent returns and use n - 3; reported as such.
- **(e)** The rolling series is computed in full then thinned to at most 400 points by even index stride including the last point.
- **(f)** Spearman uses average ranks for ties.
- **(g)** `recovery` is within 60 bars after leaving `correction`, with the close not at a new 250-bar high and less than 10 % below it.

## Rulings made in P1

- Ruling: `evidence` of the correlation response is a list, one `EvidenceMeta` per instrument in `instrument_ids` order (the plan's global constraint says an evidence block per instrument); the regimes response carries one block. `per_instrument` rows carry `instrument_id` and `symbol` besides `bars` and `dropped`, and their order is the order of `matrix` and `spearman`.
- Ruling: `n` is the number of aligned returns actually used (after the non-finite ones are dropped) and `aligned_bars` the number of common keys; `dropped` per instrument is bars read minus common keys. Several bars of one instrument on one key (a bad daily dataset) collapse to the last one and count as dropped, so a key never repeats.
- Ruling: a return that is not finite (a close of zero or below) is left out for every instrument and a note says how many; the neighbours are not re-linked.
- Ruling: `return_ts` and every rolling `ts` are the first (base) instrument's open time of the bar that ends the return; a rolling point is stamped with the last return of its window.
- Ruling: `recent` and `prior` need a full window of `window` returns; a shorter one is returned with its size `n` and null numbers, with a note naming it. `full` always uses every aligned return. `change` is null unless both recent and prior are defined. With fewer than 30 aligned returns `recent` and `prior` report the size their slice would have and `full.n` is the aligned count.
- Ruling: a constant series has no correlation, so its own diagonal entry in the matrices is null as well as its pairs; the diagonal of any other series is exactly 1.0. When only the benchmark is constant beta, alpha and r2 are null; when only the base is constant beta is 0, alpha the base's value, r2 and the correlation null.
- Ruling: the residual stdev uses n - 2 and is null at n = 2.
- Ruling: thinning keeps indexes `rint(linspace(0, m - 1, 400))` without repeats, so the first and last windows are always included; a rolling point with a constant window is kept with `corr` null.
- Ruling: request checks with plain `analysis.bad_params` errors: an instrument listed twice, a benchmark that is not one of the other listed instruments (so the base cannot be its own benchmark), and `sources` naming an instrument outside the list. A named source without a dataset is 404 `bars.no_data` and says which source.
- Ruling: the percentile of `volatility` and `momentum` is mid-rank (values below plus half of those equal, the bar itself included, over the finite values of the trailing 250 bars), so a window of identical values (constant ATR) is 0.5 and labelled `normal` / `none`, and the lowest of n distinct values is 0.5 / n above zero. The comparisons are done in integers (`score2 = 2 * below + equal`) so the boundaries 0.8, 0.2, 0.9 and 0.1 are exact. Numbers are reported as 0 to 100 (`percentile`), the same scale as the MTF summary.
- Ruling: `volatility` is ATR(14) / close (reported as `atr_pct`, percent); `momentum` is ROC(12) in percent; both come from the existing `atr` and `roc` kernels run as pure functions, as does SMA(50).
- Ruling: trend, volatility, momentum and drawdown labels all start at the 60th bar (`min_history` 60); the numbers behind a label are reported whenever they are defined, label or not.
- Ruling: the exact 0.1 % trend boundary allows 1e-9 percentage points of rounding (a slope of 1001 over 1000 is `sideways`), and the same tolerance applies to the 10 % correction threshold. A close level with the SMA is neither above nor below it.
- Ruling: drawdown is measured on closes: the high is the highest close of the trailing 250 bars (the bar itself included), `drawdown_pct` is how far the close is below it in percent. `correction` needs 10 % or more; `recovery` is any non-correction bar whose last correction bar lies at most 60 bars back and whose close is below the high (a close equal to the high is a new high). Correction bars before bar 60 count towards recovery (the state is causal and computed from bar 1). `bars_since_correction` is 0 while in correction and null when there never was one.
- Ruling: a segment is a run of one label over consecutive bars; an unlabelled bar ends a run. At most the 200 most recent come back per dimension; the summary counts every run. `end_ts` is the open time of the run's last bar.
- Ruling: summary rows exist for every label of a dimension once any bar is labelled (zero-share labels have null means and `n` 0) and the list is empty when no bar is labelled. `mean_return` and `stdev_return` (sample, n - 1; null under 2) are over the log returns ending at the labelled bars themselves, so the return of a bar that earned a label is part of its label's sample; the notes say so. They are not the return that followed.
- Ruling: `segments` is generated as `{[key: string]: Segment[]}` in the app types (a dict keyed by dimension); the four keys are always present.
- Ruling: both endpoints use `check_window` before any lease (a 20,000-bar cap per instrument), read each instrument's dataset one after another and keep only open times and closes; one interactive lease with the same estimate as MTF covers the request.
- Ruling: latency on 20,000 1h bars per instrument, five runs: correlation 3 instruments 0.062 / 0.068 / 0.21 s (min / median / max), 12 instruments 0.356 / 0.381 / 0.401 s, regimes 0.070 / 0.071 / 0.086 s (HARDWARE.md). No limitation recorded for the time.
