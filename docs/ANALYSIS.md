# Analysis engine (Phase 2A.1, 2B.1, 2C and 2D.1)

Source: `docs/superpowers/specs/2026-12-05-phase2a-analysis-foundation-design.md`, §5 to §9, `docs/superpowers/specs/2026-12-06-phase2b-indicator-catalogue-design.md`, `docs/superpowers/specs/2026-12-06-phase2c-volume-stats-design.md`, `docs/superpowers/specs/2026-12-07-phase2d-structure-design.md`, and the code in `engine/quantora_engine/analysis/`. Where the design and the code differ, this page says what the code does. Everything here is evidence kind `calculated`.

## Request and result
`POST /analysis/series` takes `instrument_id`, `tf`, `source` (default: the dataset's primary), `adjust` (`raw` or `split`, default `split`), `sessions` (`regular` or `all`, default `all`), `start` and `end` (epoch ms, inclusive) and `specs` (`{id, params}`, at most 8). It returns an Arrow IPC table, or `202 {task_id}` when the work is too large to do now: the route first computes up to the interactive ceiling inline, and answers 202 only if chunks are still stale afterwards (see [RESOURCE_MANAGEMENT.md](RESOURCE_MANAGEMENT.md)). `GET /analysis/indicators` lists the registry and `POST /analysis/cache/clear` empties the cache.

- A window holds at most **20,000 bars** (`analysis.window_too_large`, 422). The check runs before any compute.
- The table has `ts` (int64 epoch ms, bar open), one column per output named `<prefix>.<output>`, and `flags` (uint8). The prefix is the indicator id plus its parameters with `.` written as `p`: `sma_50.value`, `bbands_20_2p0.upper`, `macd_12_26_9.hist`, `obv.value`.
- Evidence is JSON in the Arrow schema metadata (key `quantora.evidence`) and in the headers `X-Evidence-Kind: calculated`, `X-Source`, `X-Volume-Scope`, `X-Adjust` and `X-Provisional`.
- `flags` is the bar's own data flags, built by the same code as the bars route (gap, missing volume, zero volume, OHLC-invalid, outlier, revised). Flagged bars are computed as stored; nothing is dropped, interpolated or fixed. A flag marks the bar's own inputs. The influence of a flagged bar on later recursive values is not marked.
- Recursive indicators run over consecutive stored bars, so across a gap they treat the bars on either side as neighbours.

## Indicators
Textbook definitions in float64, with a fixed order of operations. Recursive kernels are pure-Python loops on float lists, so a run split at any bar and resumed from its carried state gives bit-identical values (ruling R1). Parameters are validated and written in canonical form before they enter any cache key; unknown ids or parameter names and duplicate instances are refused with plain-language errors (`analysis.bad_params`, 422).

| Id | Definition | Defaults | Bounds | Outputs |
|---|---|---|---|---|
| `sma` | mean of the last n closes | n=50 | n 2 to 1000 | `value` |
| `ema` | SMA of the first n closes, then alpha = 2/(n+1) | n=20 | n 2 to 1000 | `value` |
| `bbands` | SMA(n) ± k times the population standard deviation | n=20, k=2.0 | n 2 to 1000, k 0.1 to 10 | `mid`, `upper`, `lower` |
| `rsi` | Wilder smoothing of gains and losses | n=14 | n 2 to 1000 | `value` |
| `macd` | EMA(fast) − EMA(slow); `signal` is the EMA of that line; `hist` is the difference | 12, 26, 9 | each 2 to 1000, fast < slow | `macd`, `signal`, `hist` |
| `atr` | Wilder smoothing of the true range | n=14 | n 2 to 1000 | `value` |
| `obv` | cumulative volume, added when the close rises, subtracted when it falls, unchanged on an equal close | none | none | `value`, `restart` |
| `vwap` | cumulative sum of typical price times volume over the cumulative volume; typical price = (high + low + close) / 3 | none | none | `value` |
| `relvol` | the bar's volume over the mean of the n most recent non-missing volumes before the bar | n=20 | n 2 to 1000 | `value` |
| `stoch` | raw %K = 100 (close − lowest low) / (highest high − lowest low) over n bars; `k` = SMA(k) of raw %K; `d` = SMA(d) of `k` | n=14, k=3, d=3 | n 2 to 1000, k and d 1 to 1000 | `k`, `d` |
| `willr` | −100 (highest high − close) / (highest high − lowest low) over n bars | n=14 | n 2 to 1000 | `value` |
| `roc` | 100 (close / close n bars ago − 1) | n=12 | n 2 to 1000 | `value` |
| `cci` | (typical price − SMA(typical price)) / (0.015 × mean absolute deviation about the window mean), over n bars | n=20 | n 2 to 1000 | `value` |
| `cmf` | sum of CLV × volume over the sum of volume, n bars; CLV = ((close − low) − (high − close)) / (high − low), 0 when high = low | n=20 | n 2 to 1000 | `value` |
| `mfi` | 100 − 100 / (1 + positive flow / negative flow) over n flows; a bar's flow is typical price × volume, positive or negative by its typical price against the previous bar's (an equal step counts for neither) | n=14 | n 2 to 1000 | `value` |
| `hv` | sample standard deviation (n − 1) of the last n log returns × sqrt(bars per year) × 100 | n=20 | n 2 to 1000 | `value` |
| `adx` | Wilder's directional movement: `plus_di` and `minus_di` are 100 × smoothed ±DM / smoothed true range; `adx` is the Wilder average of DX = 100 \|+DI − −DI\| / (+DI + −DI) | n=14 | n 2 to 1000 | `adx`, `plus_di`, `minus_di` |
| `supertrend` | bands (high + low) / 2 ∓ mult × ATR(n) (Wilder), carried as final bands; `value` is the lower band in an up-trend and the upper band in a down-trend; `direction` is +1 or −1 | n=10, mult=3.0 | n 2 to 1000, mult 0.1 to 10 | `value`, `direction` |
| `keltner` | EMA(ema) of the close ± mult × ATR(atr) (Wilder) | ema=20, atr=10, mult=2.0 | ema and atr 2 to 1000, mult 0.1 to 10 | `mid`, `upper`, `lower` |
| `ad` | running sum of CLV × volume (the accumulation/distribution line) | none | none | `value`, `restart` |
| `stochrsi` | raw = 100 (RSI − lowest RSI) / (highest RSI − lowest RSI) over `stoch` RSI values; `k` = SMA(k) of raw; `d` = SMA(d) of `k` | rsi=14, stoch=14, k=3, d=3 | rsi and stoch 2 to 1000, k and d 1 to 1000 | `k`, `d` |
| `ichimoku` | `tenkan` and `kijun` = (highest high + lowest low) / 2 over their windows; `senkou_a` = (tenkan + kijun) / 2; `senkou_b` = the same midpoint over its own window; `chikou` = the close | tenkan=9, kijun=26, senkou_b=52 | each 2 to 1000 | `tenkan`, `kijun`, `senkou_a`, `senkou_b`, `chikou` |
| `relvol_tod` | the bar's volume over the mean of the n previous volumes **at the same time of day** (the same slot); the current bar is not in its own mean | n=20 | n 2 to 60 | `value` |
| `pv_flow` | signed volume = sign(close − previous close) × volume (0 on an equal close); `flow` = sum of signed volume over the sum of volume of the n most recent non-missing bars; `div` = +1 when the close rose over those n bars while `flow` ≤ 0, −1 when it fell while `flow` ≥ 0, else 0 | n=20 | n 2 to 1000 | `flow`, `div` |
| `breakout` | `dir` = +1 when the close is above the highest high of the previous n bars, −1 when below the lowest low, else 0 (equality is not a breakout; the current bar is not in its own window); `value` = relative volume (as `relvol`, over the previous rv non-missing volumes) on bars where `dir` is not 0 | n=20, rv=20 | n and rv 2 to 1000 | `value`, `dir` |
| `swing` | pivot highs and lows with window k, **confirmed k bars late**: at bar i the kernel decides bar j = i − k. `high[i]` = high[j] when high[j] is strictly greater than each of the k highs before j and at least each of the k after; `low[i]` = low[j] when strictly below each of the k lows before and at most each of the k after (ruling a: equal highs give one pivot, the first). `lag` is k on every row from the first valid bar | k=5 | k 2 to 50 | `high`, `low`, `lag` |

Each indicator also carries `family` (trend, momentum, volatility, volume), `cluster`, `inputs`, `recursive`, `needs_volume` and `intraday_only`.

`cluster` groups indicators for the chart picker and for the redundancy guidance in the 2B design: **trend_following** (`sma`, `ema`, `macd`, `adx`, `supertrend`, `ichimoku`, `swing`), **oscillator** (`rsi`, `stoch`, `willr`, `roc`, `cci`, `stochrsi`), **volatility_band** (`bbands`, `atr`, `hv`, `keltner`) and **volume_flow** (`obv`, `vwap`, `relvol`, `cmf`, `mfi`, `ad`, `relvol_tod`, `pv_flow`, `breakout`). It is a required field of `GET /analysis/indicators`. `vwap` and `relvol_tod` are `intraday_only` (1m to 4h; the refusal reads "needs intraday bars (4h or shorter), because it works within a day"); `relvol_tod` is also refused on a 24/7 market when a day holds more than 500 bars of the timeframe (crypto 1m, 1,440 a day), with the hint "Time-of-day relative volume needs a timeframe of 5m or higher on 24/7 markets" (every timeframe from 5m up is allowed, and so is equity 1m; the check uses the regular-session bar count, so an equity dataset with extended hours can hold up to about 960 slots a day. The state is slots x n floats, which is why n stops at 60. See KNOWN_LIMITATIONS.md and ruling C12); the other 2B.1 and 2C indicators are available on every timeframe.

### Warm-up and null rules
A null (Arrow null, NaN inside the kernels) is the warm-up marker. Values are never zero-filled.

| Indicator | First value |
|---|---|
| `sma`, `bbands` | bar n |
| `ema` | bar n (the seed) |
| `rsi` | bar n+1 (the first n changes seed the averages) |
| `macd` | `macd`: bar slow; `signal` and `hist`: bar slow + signal − 1 |
| `atr` | bar n (the first true range is high − low; later ones use the previous close) |
| `obv` | the first bar, at 0 |
| `vwap` | the first bar with volume in each session |
| `relvol` | the first bar with n non-missing volumes before it |
| `stoch` | `k`: bar n + k − 1; `d`: bar n + k + d − 2 |
| `willr`, `cci`, `cmf` | bar n |
| `roc`, `mfi`, `hv` | bar n + 1 (`roc` needs the close n bars back; `mfi` needs n flows; `hv` needs n returns) |
| `adx` | `plus_di`, `minus_di`: bar n + 1; `adx`: bar 2n |
| `supertrend` | bar n (the first ATR) |
| `keltner` | the later of bar ema and bar atr |
| `ad` | the first bar with volume, at its own CLV × volume |
| `stochrsi` | `k`: bar rsi + stoch + k − 1; `d`: bar rsi + stoch + k + d − 2 |
| `relvol_tod` | the first bar of a slot that has n earlier non-missing volumes in that slot (n days later on a 1m series, so the first n days are all null) |
| `pv_flow` | `flow` and `div`: the n-th valid bar, counting from the second bar of the series (the first bar has no previous close) |
| `breakout` | `dir`: bar n + 1 (n previous bars needed); `value`: the first breakout with rv earlier non-missing volumes |
| `ichimoku` | `tenkan`: bar tenkan; `kijun` and `senkou_a`: bar kijun (the larger window of the two); `senkou_b`: bar senkou_b; `chikou`: bar 1 |

Bars are counted from 1. These are the defaults' first bars verified in the code (for example `stochrsi` 14/14/3/3 gives 30 and 32, `adx` 14 gives 15 and 28).

Other nulls:
- **RSI of a flat series is NaN (null).** When the average loss is 0, RSI is 100 if the average gain is above 0, and null if the average gain is 0 too (a series that has not moved since its first bar, so RSI is undefined).
- **`relvol` is null** on a bar with missing volume, and when the mean of the n volumes is 0. Bars with missing volume are left out of the n volumes, so the window is the n most recent non-missing volumes, which can reach further back than n bars.
- **`vwap` is null** on a bar with missing volume and while the session's cumulative volume is 0. A missing-volume bar adds nothing to the sums.
- **`obv` is null** on a bar with missing volume.
- **Seeding.** Where a recursive indicator needs a start, it uses the textbook mean seed: `adx` seeds its smoothed +DM, −DM and true range with the means of the first n bar-to-bar changes and its ADX with the mean of the first n DX values (Wilder's mean form); `supertrend` and `keltner` use the same Wilder ATR as `atr` (seeded by the mean of the first n true ranges), and `keltner`'s EMA is seeded by the SMA of the first `ema` closes, as `ema` is; `stochrsi` runs the same Wilder RSI as `rsi`.
- **Flat windows are null, never infinite.** `stoch`, `willr` and `stochrsi` are null when the highest and lowest values of the window are equal (high = low over the whole window, or a constant RSI). For `stoch` and `stochrsi` that null also nulls every smoothing window containing it, so `k` is null for k bars and `d` for k + d − 1 bars after a flat window. `cci` is null for a flat window or when the mean absolute deviation is 0. `roc` is null when the base close is 0. `adx`'s DI, DX and ADX are null while the smoothed true range is 0 (a flat series), and an undefined DX is left out of the ADX seed and recursion. `cmf` is null when its window's volume sums to 0; `mfi` is null when the window has no flow at all (it is 100 when there is positive flow and no negative flow).
- **`adx` DX is 0, not null, when +DI and −DI are both 0** (the smoothed true range is above 0 but there was no directional movement, for example a run of inside bars). This is the TA-Lib convention; the null rule above applies only while the smoothed true range is 0. Ruling B10.
- **`hv` of a constant series is 0**, not null: the returns are all 0, which is defined.
- **`relvol_tod` is null** on a missing-volume bar, while its slot has fewer than n earlier volumes, and when the slot's mean is 0. Missing-volume bars never enter the slot history. Slots are minutes since midnight in New York time for equities and ETFs and in UTC for crypto (`slot_keys`), so DST changes keep 09:30 ET at slot 570 all year; a slot a day does not have (after an early close, or any session without that bar) simply gets no entry that day. Daily and longer bars are refused.
- **`pv_flow` treats the first bar of the series like a missing-volume bar**: it has no previous close, so it is null and not in the window. A missing-volume bar is null and not in the window, but its close still counts as the previous close for the next bar, which is valid. `flow` is null while fewer than n valid bars exist and when the window's volume sums to 0. `div` is null where `flow` is null. The close change in `div` runs from the previous close of the window's oldest bar to the current close, which equals the n-bar change when the bars are contiguous.
- **`breakout.dir` is computed on missing-volume bars** (highs and lows are valid); only `value` is null there, and those bars stay out of the relative-volume mean. `dir` is null for the first n bars; `value` is null off a breakout. A zero mean makes `value` null.
- **Volume windows.** `cmf` and `mfi` are null when **any** bar in their window is missing volume: `cmf` looks at its n bars, `mfi` at all n + 1 bars it reads, including the oldest, whose volume is not used (only its typical price is). That oldest-bar rule is a known simplification kept for a single `volume_window` rule.
- **Null reasons for volume indicators are series-wide.** For an indicator that needs volume, a null counts as `missing_volume` when its window holds a missing-volume bar (the window is 1 bar for `obv`, `vwap`, `relvol` and `ad`, n for `cmf`, n + 1 for `mfi`), whether the bar is in the returned range or up to a window before it (the service reads the missing flags of the bars before the range start), so the count does not change as the user pans. This takes precedence over `warmup`: a warm-up null whose partial window holds a missing bar is `missing_volume`.
- Missing volume is stored as 0 and marked by a `missing_volume` data issue. A genuine zero volume is used as 0 and flagged `zero_volume`.

### OBV restart
After a missing-volume bar the running total is not comparable with the one before it. OBV therefore restarts at 0 on the first bar after a missing-volume bar, and that bar has `obv.restart = 1`. `restart` is computed as a float by the kernel and **cast to uint8 when the result is read** (NaN becomes 0). It is a flag column: it has no `first_valid` entry and no null counts.

### A/D restart
`ad` follows the OBV rule: it is null on a missing-volume bar, and the total restarts at 0 on the first bar after one, flagged `restart = 1` (a flag column, cast to uint8 on read). **Unlike OBV, the restart bar keeps its own contribution**: OBV's restart bar is 0 because it has no previous close to compare with, but an A/D bar's CLV × volume needs only its own high, low, close and volume, so the restart bar's value is its own CLV × volume (ruling in `docs/superpowers/rulings/2026-12-06-phase2b-engine-rulings.md`). If a reader expects OBV's convention, the first bar after a missing-volume bar differs by that one bar's flow.

### Supertrend direction
`direction` is **+1 (up-trend) or −1 (down-trend)** and is a **float column**, not a flag: flag columns are cast to uint8 when read, which would lose the −1. The first bar that has an ATR starts in an up-trend (the TradingView convention). After that the trend flips up when the close is above the final upper band and down when it is below the final lower band. `value` is the lower band in an up-trend and the upper band in a down-trend.

### Ichimoku is unshifted
All five outputs are on the bar they are computed from. There is **no displacement parameter**: the Senkou spans (conventionally drawn kijun bars ahead) and the Chikou span (conventionally drawn kijun bars behind) are not shifted by the engine, so a value never sits on a timestamp it was not computed at, and the series have no timestamps beyond the last bar. `chikou` is simply the close. The chart applies the displacement (kijun bars) by bar index when it draws. The 2B.1 engine work includes no chart.

### Historical volatility annualisation
`hv` multiplies by sqrt(bars per year), taken from the dataset's timeframe and asset class (`analysis/annualise.py`), and the service adds a note to the evidence naming the factor. The table is the number of bars per year:

| Timeframe | Crypto (365 days, 24 hours) | Equity and ETF (252 sessions, regular hours) |
|---|---|---|
| 1m | 525,600 | 98,280 (390 per session) |
| 5m | 105,120 | 19,656 (78) |
| 15m | 35,040 | 6,552 (26) |
| 30m | 17,520 | 3,276 (13) |
| 1h | 8,760 | 1,764 (7) |
| 4h | 2,190 | 504 (2) |
| 1D | 365 | 252 |
| 1W | 52 | 52 |
| 1M | 12 | 12 |

- **Equity 1h is an approximation.** Equity 1h bars are derived from 30m regular-session bars, giving six full hours and a half-hour bucket, so 7 per session slightly overstates a count of full hours (6.5).
- **Overnight gaps are included.** For intraday equity bars the return from a session's last bar to the next session's first bar is a log return like any other, so `hv` includes overnight gaps, while the factor counts only regular-session bars. With `sessions=all`, extended-hours bars are in the data but not in the factor; the same constants are used and the evidence note says so.

### Direction columns are floats
`pv_flow.div` and `breakout.dir` hold +1, −1 or 0 and are **float columns**, not flags, for the same reason as `supertrend.direction`: flag columns are cast to uint8 when read, which would turn −1 into 255 and a null into 0 (ruling C1).

### VWAP anchor
VWAP resets when the session date changes. The date is the New York date for equities and ETFs and the UTC date for crypto, so post-market bars stay with their session and a DST change cannot move a bar. It runs over whichever bars the `sessions` filter keeps, so with `sessions=all` an equity session starts at pre-market. VWAP is refused on timeframes above 4h (`1m` to `4h` only) because it restarts each session. The asset class must be `equity`, `etf` or `crypto`.

## Statistics
`POST /analysis/stats` returns return and volume statistics for one dataset window. The body is the series body (`instrument_id`, `tf`, `source`, `adjust`, `sessions`, `start`, `end`) plus `n` (the breakout lookback, default 20, 2 to 1000). It is **inline only**: it reads one window of at most the same **20,000 bars** as the series route (`analysis.window_too_large`, 422, checked before any read), computes in one pass and returns JSON, with no task, no cache and no lease escalation (ruling C2). The response is strict JSON (`allow_nan` off): an undefined number is `null`, never NaN or Infinity.

Definitions, over the stored bars of the chosen dataset (flagged bars are used as stored and counted in the evidence):
- **Returns.** Log returns of consecutive stored bars; non-finite ones are dropped. `count` is how many there are. Fewer than 3 returns gives `null` for every statistic and for the histogram.
- **Mean and stdev.** The stdev is the **sample** standard deviation (n − 1).
- **Skew and excess kurtosis.** From **population** central moments: skew = m3 / m2^1.5, excess kurtosis = m4 / m2^2 − 3. A constant series (m2 at rounding dust, below 1e-24 of max(1, mean²)) gives `null` for both.
- **Quantiles.** At 0.01, 0.05, 0.25, 0.5, 0.75, 0.95 and 0.99, by numpy's default linear interpolation; keys are the strings "0.01" and so on.
- **Histogram.** 20 equal-width bins between the 0.5 and 99.5 percentiles (21 `edges`, 20 `counts`); returns outside fall in the first or last bin. It is `null` when those two percentiles coincide.
- **`var95` and `es95`.** Historical, as positive numbers for losses: `var95` = −(5% quantile); `es95` = −(mean of the returns at or below that quantile).
- **`volume_by_time`.** Intraday timeframes only (`null` on 1D and above). Per slot (minutes since midnight, New York time for equities and ETFs, UTC for crypto), the slot's mean volume divided by the mean volume of all non-missing bars in the window, with the slot's bar count; above 1 means busier than average at that time of day. Missing-volume bars are left out of both means, and the list is empty when the overall mean is 0. Derived equity 1h and 4h bars carry regular-session volume only.
- **Breakouts.** The `breakout` kernel with the requested `n` and rv = 20. `count_up` and `count_down` count every breakout. A breakout is **reversed** when, within the next n bars, a close comes back inside the prior range (up: close ≤ the previous n bars' highest high; down: close ≥ their lowest low). Only breakouts with n full bars after them are classed; the rest are in neither `reversed_*` nor either median. `median_rel_volume_reversed` and `median_rel_volume_held` are medians of the breakout bar's relative volume among the classed ones (`null` when none, or when the relative volume is undefined). The kernel runs on the requested window only, with no warm-up before its start: the first n bars of the window cannot break out, and relative volume is null until 20 non-missing volumes have been seen, so the counts depend on where the window starts.

**Evidence limits.** The result is `calculated` evidence with the dataset's `volume_scope`, `adjust` and `sessions`, and notes repeating the definitions above. Open, high, low, close and volume cannot show the order book, who traded, or why; the statistics describe what the bars did, never what a participant intended, and "reversed within n bars" is a description of the past, not a prediction. Volume is a single venue for Binance data and regular-session only for derived datasets (see [DATA.md](DATA.md#analysis-outputs)). A small sample (few returns or breakouts) gives numbers that are noisy; check `count`.

## Structure (Phase 2D.1)
Descriptions of where price turned in the past and how several timeframes of one instrument read at the same moment. Evidence kind `calculated`; the responses carry `definitions_version` `"2d.1"`. Nothing here is a prediction, a score or a signal, and the evidence notes say so.

### Swing pivots and the confirmation lag
`swing` (table above) marks a pivot only **k bars after** the pivot bar, because a pivot needs k bars on each side. The value is written on the confirming bar (`high[i]`, `low[i]` refer to bar i − k) and `lag` equals k, so a client can place the marker on the pivot bar without knowing the parameter (ruling b). A pivot therefore never appears before it could have been known: the last k bars of any series have no pivot yet, and a chart that draws the marker on the pivot bar is showing something nobody could have seen until k bars later. The first valid bar is index 2k; state carries the last 2k highs and lows, so a run split at any bar equals a one-shot run.

### Levels
`POST /analysis/levels` takes `instrument_id`, `tf`, `source`, `adjust`, `sessions`, `start`, `end` (at most 20,000 bars, the same window rule as the series route) and `k` (2 to 50, default 5), `tolerance_atr` (above 0 to 10, default 0.5) and `min_touches` (2 to 50, default 2). It is inline only and not cached (ruling c), and returns `levels`, `pivots` (`highs` and `lows`: every confirmed pivot in the window, not only the clustered ones), `definitions_version` and `evidence`.
- **Clustering.** Highs and lows are pooled and sorted by price. A new cluster starts when the next price is further than `tolerance_atr` times ATR from the open cluster's running mean. The ATR is Wilder ATR(14) at the latest-confirmed pivot of the open cluster (ruling e); while it is still warming up, the first valid ATR of the window is used; with none, `levels` is empty. A cluster with fewer than `min_touches` pivots is dropped.
- **A level** has `price` (cluster mean), `band_low` and `band_high` (lowest and highest pivot), `touches`, `first_ts` and `last_ts` (pivot bars), `side` (`support` when the last close is above the band, `resistance` below it, `at` inside it, edges included) and its history.
- **History** counts only bars after the confirmation of the level's second pivot. A **test** is a bar whose range meets the band after a bar whose range did not. Within the next 10 bars, the first close at least one ATR (at that bar) beyond the band settles it: on the side price came from is `held`, on the other side `broke`. A test with neither is counted in `tests` only, so `held + broke` can be less than `tests`.
- **Order and cap.** At most 12 levels, nearest the last close first (distance from the band edge in ATR, 0 inside the band; ties by distance from the level price).
- A window of fewer than 2k + 1 bars returns no levels and zero pivots.

**Evidence limits.** Levels are a clustering of past turning points under chosen parameters; another k or tolerance gives other levels. `held` and `broke` are small counts over a fixed 10-bar horizon and one-ATR exit, weak evidence at low counts, and say nothing about the next test. A level and its band are drawn from every pivot in the window, including touches that came after the tests it counts, so `held` and `broke` describe a level known only in hindsight and lean towards `held` (the counts themselves use only later bars). Open, high, low, close and volume cannot show orders resting at a price.

### Multi-timeframe summary
`POST /analysis/mtf` takes `instrument_id`, `source` (default: each timeframe's primary dataset), `adjust`, `sessions` and `timeframes` (default: every timeframe the instrument has a dataset for, longest first). It reads the **latest 400 bars** of each, inline and uncached, and runs the kernels as pure functions on that window (not through the chunked service, a deviation from the design's wording; see the rulings). A timeframe with no data goes to `omitted` with the reason "no data", and one that has bars but no primary dataset (when no source is named) with "no primary dataset"; the omitted list is ordered longest timeframe first; no data at all, or an unknown source, is 404 `bars.no_data`. Per timeframe:
- `trend`: `up` when the close is above SMA(50) and SMA(50) rose by more than 0.1 % over the last 10 bars (`sma50_slope_pct_10`), `down` when below and it fell by more than 0.1 %, else `flat` (exactly 0.1 % is flat). `null` with fewer than 60 bars. `close_vs_sma50_pct` is reported as a number.
- `adx` (ADX 14), `rsi` and `rsi_zone` (`above_70` for above 70, `below_30` for below 30, else `neutral`; the labels state the number and say nothing about what price does next).
- `atr_pct`: ATR(14) over the close, in percent; `atr_percentile`: the share of the window's ATR values at or below the last one (0 to 100).
- `range_position`: (close − lowest low) / (highest high − lowest low) over the last 100 bars, `null` on fewer bars or a zero range.
- `rel_volume`: the last bar's volume over the mean of the previous 20 non-missing volumes (`null` without volume).
- `flagged_bars`: bars in the window with any gap or quality flag; `provisional`: the timeframe's dataset is still being filled.
- `agreement` lists plain sentences built from the trends: "A, B and C trends agree: up"; or the groups ("A and B trends are up; C trend is down"); or "Only A has enough data to state a trend: up"; all flat reads "A, B: trend is flat on all"; a timeframe without a trend adds "X has too few bars to state a trend" ("X and Y have ..." for several). Flat is reported as a value and never merged with up or down.

**Evidence limits.** The top-level evidence lists the timeframes returned (comma-separated), the source (or "primary per timeframe" when they differ), `volume_scope` `unknown` when it differs between datasets, and flagged counts summed. There is no combined score and no single direction on purpose: timeframes can disagree, and agreement among them describes the past.

## Evidence
`EvidenceMeta` carries:
- `kind` (`calculated`), `engine_version`, `schema_version`.
- The dataset: `instrument_id`, `timeframe`, `source`, `adjust`, `sessions`, `volume_scope`, `derived_from`.
- The range: requested `range_start` and `range_end`, the `series_start` the values were computed from, and `first_valid`, the **series-wide** ts of each output's first non-null value (not only within the window).
- `indicators` (id, canonical key, params, family, inputs) and `input_fingerprint`.
- `flagged_counts`: bars in the window flagged `gap` or by kind.
- `null_counts` per output, by reason: `missing_volume` (null on a flagged bar of a volume indicator), `warmup` (null before `first_valid`) and `undefined` (any other null after it, such as flat-series RSI).
- `notes`: "volume is from a single venue" (Binance), "regular-session volume only" (derived datasets), volume-missing counts, "no volume for this range", reduced batches or pressure holds from the task, and the provisional message.
- `provisional`: active while the dataset's history walk is pending (`coverage.history_floor_ts` set) or a sync task of the same instrument and timeframe is active (queued, waiting, running or paused). Message: "Older history is still syncing; values of trend and momentum indicators may shift slightly." It clears once the walk completes and the next request fingerprints the new bars.

## Chunks and the fingerprint chain
A series is split into spans of **4,096 bars** aligned to multiples of `4096 × bar width` on the epoch clock, not to bar indices, so bars added before the series never move a boundary. Spans without bars are not chunks. Each chunk of each indicator instance is stored with its values and the **carried state** at its end.

`chain_key(chunk) = blake2b-64(previous link, input hash, instance key, engine version, cache schema version)`.
- **Input hash**: computed inside DuckDB over exactly the rows the compute reads (split-adjusted if `adjust=split`, sessions-filtered): an order-independent 64-bit hash of `ts, open, high, low, close, volume, session`, combined with the span's `data_issues` rows, the row count, and the dataset key (instrument, timeframe, source, adjust, sessions). Bars are not moved to Python to validate.
- A stored chunk is valid only when its stored key equals the key computed now.
- **Recursive** indicators (`ema`, `rsi`, `macd`, `atr`, `obv`, `adx`, `supertrend`, `keltner`, `ad`, `stochrsi`) take the previous chunk's **key** as the previous link, so a change anywhere makes that chunk and every later one stale.
- **Rolling and anchored** ones (`sma`, `bbands`, `relvol`, `relvol_tod`, `pv_flow`, `breakout`, `vwap`, `stoch`, `willr`, `roc`, `cci`, `cmf`, `mfi`, `hv`, `ichimoku`) take a 64-bit digest of the previous chunk's carried **state**, the only thing they carry from the past. A changed chunk goes stale, and a later one only if the state it starts from changed. Until the earlier chunk has been recomputed that state is unknown, so `plan` reports such chunks as stale; its stale count is an **upper bound** for rolling indicators.
- `input_fingerprint` in the evidence is the chain key of the first requested instance's last planned chunk (the chunk holding `end`). It covers every bar from the series start to that chunk, and it depends on which instance comes first.
- `ENGINE_VERSION` (now `"3"`; 2B.1 added `periods_per_year` to the kernel input and thirteen indicators, 2C added `slot` to it and three indicators) must be bumped on any kernel or indicator-definition change. `CACHE_SCHEMA_VERSION` (now 2) discards the whole cache at the next open.

**What the hashes rely on.** A chunk's input hash XOR-combines per-row hashes, so two identical rows would cancel out. That is safe because `merge_bars` keeps exactly one row per `ts` (per dataset), and the quality validator never inserts a second `data_issues` row for the same `(kind, start)`. A future writer of bars or issues must keep both invariants. An instrument's asset class and the timezone database are not in the key: the asset class is set once when the instrument is inserted and never changed, and past daylight-saving rules do not change, so neither can alter existing chunks.

**Reading is checked.** Each chunk overlapping the window is read again and its input hash compared with the planned one before its values are used. If a sync landed in between, the compute stops with `PlanOutdated` and plans again, so a result is exactly the data it was planned from. The route and the task make up to 3 attempts, then fail with `analysis.data_changed` (409). When the retries were used up because the cache kept evicting chunks (not because the bars changed), the code is the same and the message says the cache is too small and that the data did not change.

**Prepends and syncs.** The newest-first sync adds older history, which changes the first chunk's hash. Rolling indicators recompute only the chunks whose bars or incoming state changed; recursive indicators recompute from the first changed chunk to the end, when next viewed. Their values then shift slightly, which is why results are marked provisional while history is pending. New bars at the end change only the last chunk (or two): in the bench, 100 appended bars made one chunk per request stale.

## Cache
Stored in `cache/analysis.duckdb`, attached to the market database as catalog `ac` (one memory limit, one thread pool; ruling R2 confirmed concurrent write transactions on the two catalogs). It is disposable: a different schema version, or a file DuckDB cannot read, is deleted and recreated empty. Cache writes use their own lock, never the market writer. The size cap per profile is in [RESOURCE_MANAGEMENT.md](RESOURCE_MANAGEMENT.md) (a 5-year 1m series costs about 21 MB per output column, so the Economy cap holds about 25 columns; more is evicted and recomputed, which costs time, not correctness; see [HARDWARE.md](HARDWARE.md)); eviction is least-recently-used, down to 90% of the cap. Deleting an instrument drops its chunks. `POST /analysis/cache/clear` empties it and writes an audit entry (kind `settings`, action `analysis_cache_clear`, no payload). Chunk payloads are stored uncompressed (schema 2) because fetching from a compressed column was slow (about 46 ms per chunk on the benchmark cache; stored uncompressed, the per-chunk scan cost fell from about 71 ms to about 5.5 ms, about 13 times, and a fetch on a synthetic table from 4.8 ms to 0.19 ms, about 25 times); the file on disk is therefore about 45% larger than the cap's byte count. Design reasons and alternatives: [ADR 007](adr/007-analysis-chunk-cache.md).

## Chart
How the app draws the results (`app/src/screens/AssetWorkspace/`).
- **Menu.** The Indicators menu in the chart toolbar lists the registry by family (trend, momentum, volatility, volume). Choosing one adds it with its resolved default parameters. Parameters are edited in a dialog (Edit on an instance under "On the chart"), because a menu does not let Tab reach inputs. A disabled item stays focusable with `aria-disabled` and shows its reason: intraday-only (VWAP) on a daily-or-longer timeframe, or the cap of 8.
- **Selection.** Up to 8 instances, no duplicate id and params. The selection is saved per instrument in the layout store (`quantora.layout.v1`) and validated on every load; a bad saved value falls back to none. Intraday-only indicators stay in the selection on daily bars but are not drawn, and they count toward the cap.
- **Placement.** Overlays (SMA, EMA, Bollinger, VWAP, Supertrend, Keltner, Ichimoku) draw on the price pane. Others (RSI, MACD, ATR, OBV, relative volume, ADX, Stochastic RSI, stochastic, ROC, CCI, Williams %R, historical volatility, MFI, A/D, CMF) get a sub-pane. Bounded oscillators carry dashed reference lines: 20/80 (stochastic, Stochastic RSI, MFI), -20/-80 (Williams %R), 25 (ADX), ±100 (CCI), 0 (ROC), 30/70 (RSI), 1 (relative volume). Sub-panes take **equal shares**: each takes 18% of the chart height (`SUB_PANE_RATIO`) below the volume pane, and the price pane takes the rest but never less than 30% (`PRICE_PANE_MIN`); when that floor binds, the panes below shrink together.
- **Window.** Indicators are fetched for the visible window (at most 20,000 bars) with the dataset's adjust and the sessions actually in use. A result that does not belong to the drawn window is never painted. Points are matched to bars by UTC `ts`; a count mismatch shows an error instead of a misaligned line.
- **Gaps.** Warm-up and missing-volume nulls are gaps, never zeros.
- **Legend.** A text legend under the OHLC line shows each instance's label and the value at the hovered bar (a dash where there is none). Colour is never the only cue.
- **States.** "Calculating…" is a chip that shows at once. The "Loading indicators…" status row appears only after a 250 ms delay, so a quick answer causes no flicker. For a queued calculation the app asks again **once**, 60 s after the task id first arrives (and on the task's completion event). Amber "provisional" text shows while history syncs. A volume indicator whose values are null **because of missing volume** on every row of the result shows "No volume for this range" (derived from the null counts; its series is cleared); partial missing volume is not marked. A count of flagged bars is shown whenever the result has any, whether or not a volume indicator is selected. The Evidence drawer has an Indicators section (the provisional sentence is shown once).
- **Palette.** Series colours come from the theme tokens. Every pair of series colours, and each series against rise, fall and amber, in the standard and colour-blind sets, must differ by OKLCH hue of at least 25 degrees **or** a contrast of at least 1.4 (`design/contrast.test.ts`). The series colours are the same in the colour-blind set.
- **Ichimoku.** The engine returns unshifted values. The chart moves `senkou_a` and `senkou_b` forward and `chikou` back by the kijun period, by bar index; a displaced point that falls outside the bars is dropped and no future bars are invented. The cloud between the two spans is a primitive on the candles, tinted rise where span A is above B and fall where it is below. The legend reads the displaced values and says "cloud shifted +N bars; projection beyond the last bar not drawn". A series shorter than the displacement draws only what lands inside it.
- **Supertrend.** The `value` column is drawn as two series split by `direction`: bars in an up-trend are solid in the rise colour, bars in a down-trend are dashed in the fall colour, so the direction does not rest on colour alone. The legend appends "up" or "down" for the bar under the crosshair.
- **Not included.** ⌘K indicator commands are a deferred follow-up.
- **Volume indicators (Phase 2C).** `relvol_tod` gets a sub-pane with a dashed reference line at 1 ("normal"), `pv_flow` a sub-pane with a line at 0, and `breakout` has no pane: its markers sit on the candles. Breakout markers are an arrow up below the bar for an upward breakout and an arrow down above it for a downward one; `pv_flow` divergence markers sit on the flow line (up arrow below, down arrow above). Shape and position carry the direction, so the rise and fall colours (which follow the colour-blind setting) are never the only cue; the words are in the legend ("breakout up, relative volume 2.3"), not on the chart.
- **Statistics tab.** The Evidence drawer has four tabs, Evidence, Statistics, Structure and Timeframes (a `tablist`: Left, Right, Home and End move between them). The Statistics tab calls `POST /analysis/stats` for the bars window on screen (same range, dataset and sessions as the indicators) and only while the tab is shown. It is keyed like the indicators: a response for a window that is no longer on screen is dropped, a window change aborts the request, and a data update to the dataset asks again. It shows: the return histogram (20 bins, a dashed line at zero) with the same numbers as a text table beside it, which is the accessible form (the SVG has a summary label only); mean, standard deviation, skew, excess kurtosis, VaR 95% and expected shortfall 95% as a definition list (`n/a` for null, with "too few returns" when there is no histogram); volume by time of day as a table (intraday only; times are ET for equities and ETFs, UTC for crypto; 1.00 is a typical slot); and the breakout block, worded "n breakouts; x reversed within N bars (evidence of past behaviour, not a forecast)", with up and down counts and the median relative volume of held and reversed breakouts. The evidence notes from the engine are listed under "How this was calculated", with a line that OHLCV cannot show the order book. The chart asks with the default lookback of 20 bars. No label says "trap".
- **Swing pivots and level lines (Phase 2D.1).** `swing` has no pane. Its markers sit on the candles, shifted back by `lag` bars by index so each lands on the pivot bar (a shifted index outside the bars is dropped; the newest k bars have none yet). A pivot high is an arrow down above the bar, a pivot low an arrow up below it, and the marker text is the pivot price; the legend at the crosshair reads "pivot high 123.4 (confirmed 5 bars later)". The toolbar's **Structure** toggle (per dataset, off by default) asks `POST /analysis/levels` for the bars on screen and draws up to 12 price lines: support rise-coloured and solid, resistance fall-coloured and dashed, "at" levels solid in the neutral colour. The line title is the side and price, so colour is never the only cue. The pivot distance k is the swing instance's k when one is on the chart, else the registry default.
- **Structure tab.** Reuses the chart's levels request (no second fetch). Shows the pivot counts and a table of the levels: level price, band, touches, side (written out), history, first and last touch date. The history reads "tested n times; held h, broke b (history on this instrument, not a forecast)". Null values read `n/a`; no levels reads "No levels met the touch rule in this range"; with the toggle off the tab says so. The notes from the engine are listed under "How this was calculated".
- **Timeframes tab.** Calls `POST /analysis/mtf` for the open instrument only while the tab is shown, with no source named, so each timeframe uses its own primary dataset. Refetches when the dataset, source, sessions or adjust (always split) change or the instrument gets new data; a response for any other key is dropped. The `agreement` sentences come first, then one real table row per timeframe (trend with the SMA50 slope and the close against SMA50, ADX, RSI with its zone, ATR % with its percentile, range position, relative volume, flagged bars, and a Final or Provisional status), then the omitted timeframes with their reason. There is no score and no direction column, and every cue is text.
- **Tabs.** Each tab panel is focusable (`tabindex` 0) and named by its tab; the Structure and Timeframes panels use no heading that repeats the tab name.
