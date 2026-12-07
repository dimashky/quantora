# Phase 2F rulings

Decisions made while building the research scanner (plan `docs/superpowers/plans/2026-12-08-phase2f-scanner.md`). Screen and benchmark rulings are appended by their tasks.

## Rulings made while writing the plan

- **(a)** Feature definitions as design section 3: window = latest 400 stored bars; `atr_percentile` mid-rank like regimes; `dist_*_250_pct` over up to 250 bars, percent relative to the close; `breakout` = the 2C rule with n = 20 on the last bar; `corr_change` = recent-60 minus prior-60 Pearson of aligned log returns against the benchmark using the 2E alignment.
- **(b)** A feature that needs more bars than the instrument has is null; an instrument with fewer than 60 bars is `skipped` with a reason.
- **(c)** `stale_bars` is approximate (see the S1 ruling below).
- **(d)** `between` is inclusive; there is no `abs` operator, so `abs_ret_5` and `abs_corr_change` are derived features.
- **(e)** Results keep at most 500 rows ordered by the chosen sort feature, highest first, nulls last.
- **(f)** One scan at a time: a second request while a `scan_run` is active returns the active task id.
- **(g)** Pruning keeps the 10 newest runs by `created_at`.

## Rulings made in S1

- Ruling: `stale_bars` = `max(0, (newest_last_ts - last_ts) // TF_MS[tf])`, where `newest_last_ts` is the largest end time among the primary datasets of the instruments being scanned (read from `coverage` when the scan is requested and stored in the task params, so a resumed scan uses the same value) and `last_ts` is the instrument's own last bar. Whole bars of nominal length; `1M` uses the 28-day nominal length. Approximate for equity daily bars; documented in ANALYSIS.md and KNOWN_LIMITATIONS.md.
- Ruling: `compute_features` takes the benchmark as a `BenchmarkFrame` (open times and closes) instead of the plan's `benchmark_returns`, because the 2E alignment needs open times to match keys. It also takes `flagged_bars` and `newest_last_ts` as keyword arguments, so it stays pure.
- Ruling: the benchmark need not be a member of the universe; it must exist (404 otherwise) and have a primary dataset at the scan's timeframe (422 otherwise). A correlation feature in a condition or as the sort without a benchmark is 422. A benchmark given with no correlation feature is ignored for filtering (the correlation columns are still filled). The benchmark's own row has null correlation features.
- Ruling: `atr_percentile` is 0 to 1 (so the preset `>= 0.9` reads as the top tenth), over the finite ATR(14)/close values of the window with mid-rank ties; it needs 60 bars. This differs from the multi-timeframe summary's 0 to 100 and is stated in KNOWN_LIMITATIONS.md. Likewise `dist_high_250_pct`, `dist_low_250_pct` need 60 bars and use up to 250.
- Ruling: `scanned` counts instruments whose features were computed (they may or may not match); skipped instruments (fewer than 60 bars, no dataset at the timeframe, unreadable, deleted mid-scan) are counted in `skipped_count` only. `matched` counts every match including rows beyond the 500 kept; progress counts all instruments to walk (those with a dataset).
- Ruling: the default sort is the first condition's feature that is not a caveat field (`flagged_bars`, `stale_bars`, `last_ts`); with only caveat fields it is symbol order. The effective sort is stored in the run's `config.sort`. During the run only the best 500 hits are kept (so state and memory stay bounded); the order is deterministic (value, then symbol, then id), so a resumed scan gives identical hits.
- Ruling: the task holds one 32 MB lease for the whole run (the queue's lease), not one per batch; "a lease per batch" is realised by reading `lease.batch_rows` before every batch, so the batch size follows pressure at that moment (8 normally, 4 elevated, minimum 1). The batch size scales with `lease.batch_rows / profile.batch_rows`.
- Ruling: the universe (ids, skipped members, newest last bar) is resolved once when the scan is requested and stored in the task params, so a resumed scan walks the same list. `{kind: "all"}` means every instrument with a primary dataset at the timeframe, ordered by symbol; a watchlist is walked in its own order, and members without a dataset are listed as skipped ("no 1D bars"). A request whose universe has no instrument with data is a plain 422.
- Ruling: an instrument whose bars cannot be read is skipped with the reason "The bars could not be read." (logged) rather than failing the scan; an instrument interrupted by cancel or shutdown is not counted, so a resume reads it again.
- Ruling: `GET /analysis/scan/runs/{id}` for a pruned or unknown id is 404 `scan.not_found` with the hint to run the scan again.
- Ruling: the scan audit row has kind `scan`, action `run` and detail `{run_id, matched, scanned, skipped}`; it is written in the same transaction as the run.

## Rulings made in S2 (scanner screen)

- Ruling: the scan on screen is whichever `scan_run` task the engine lists as active (queued, waiting, running, paused), latched until it ends, so reopening the screen finds a running scan and opens its run on completion. Its configuration is read from the task's `params.config`; Run stays disabled while it is active, whatever the form holds.
- Ruling: a POST answered with a task whose configuration differs from the one sent (tf, adjust, sessions, universe, benchmark, conditions) shows "A scan was already running, so this one was not started" with that scan's own configuration.
- Ruling: opening a run is stale-guarded (abort plus a request sequence), so an answer for an earlier request is dropped even after the screen returned to the same run.
- Ruling: the benchmark select appears only when a condition or the sort uses `corr_change` or `abs_corr_change`; any instrument may be chosen. Sort offers the non-caveat features; blank means the first condition.
- Ruling: caveat text per row joins "N flagged bars", "N bars stale" and "provisional" with semicolons, and says "None" when there is nothing to report, so no cell is empty or colour-only. Missing values read "n/a".
- Ruling: Cancel and Pause need no confirmation (a scan writes nothing until it completes). An interrupted or cancelled scan shows a plain sentence and no run.
- Ruling: the keyboard e2e shows the skipped state on the seeded DEMO data (fewer than 60 bars at 30m); a result row's Open is covered by vitest.
- Ruling: the workload bench's scan is universe all, 1D, with a benchmark and `abs_corr_change` as the sort, and two conditions every instrument passes, so the correlation features and the full 500-row hit list are exercised (worst case for work, not a typical scan).
- Ruling: the bench runs in process through the app's `TestClient`; the chart workload is `POST /analysis/series` with a cleared cache over a 20,000-bar window of the 2.6M-bar 1m series; requests are issued one at a time while the tasks run, grouped by the scan and chart task states at the start of each round.
- Ruling: synthetic equity bars use a weekdays-only calendar; about 10% of instruments carry volume 0 with a `missing_volume` issue; the pass criterion (peak footprint) covers the whole run including library synthesis; the smallest scan batch is reported excluding the final remainder batch.
- Ruling: results from runs made while an app test run was active were discarded; the committed runs were made with none active (checked before and after each).


## Rulings made in the fix wave (after the final review)

- Ruling (amends (e), review I2): the sort direction follows the question. `ScanBody.sort_dir` (`asc` or `desc`) is optional; when absent it is ascending if the first condition on the effective sort feature is `<` or `<=`, and descending otherwise (`>`, `>=`, `between`, or no condition on that feature). Nulls stay last and ties go by symbol and id. The resolved direction is stored in `config.sort_dir`, so the 500 rows kept are the most extreme matches in the direction asked (the lowest 500 for *RSI low* and *Near 250-bar low*). Runs stored before this change have no `sort_dir` and read as descending, which is how they were ordered.
- Ruling (review I1): when `sessions` is `regular`, the `stale_bars` reference (`newest_last_ts`) is the newest regular-session (or 24/7 `na`) bar among the universe's primary datasets, found with one DuckDB aggregate when the scan is requested (the last 7 days before each dataset's end first, then the whole dataset if that finds nothing). With `sessions` `all` it stays the coverage end.
- Ruling (amends (f) and the S2 "already running" ruling): `POST /analysis/scan` answers `202 {task_id, reused, resumed}`. When a scan is active and the new request resolves to the same `config` (body plus the resolved `sort` and `sort_dir`; so a request that names the default sort explicitly is the same question), the active task is returned with `reused: true`, and resumed with `resumed: true` if it was paused. A request that resolves to a different config is refused with 409 `scan.busy` ("A scan is already running, so this one was not started."); a paused scan is no longer resumed for a different question. The universe's membership is not compared: it was resolved when the active scan was requested.
- Ruling (review minor 3): `POST /tasks/{id}/resume` of a `scan_run` is refused with 409 `scan.busy` ("Another scan is running, so this one was not resumed.") while any other scan is active, so an interrupted scan resumed from System Monitor cannot run beside another. The check sits in the tasks route (`scan_task.check_resumable`); the queue stays generic.
