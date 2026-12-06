# Analysis engine (Phase 2A.1)

Source: `docs/superpowers/specs/2026-12-05-phase2a-analysis-foundation-design.md`, §5 to §9, and the code in `engine/quantora_engine/analysis/`. Where the design and the code differ, this page says what the code does. Everything here is evidence kind `calculated`.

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

Each indicator also carries `family` (trend, momentum, volatility, volume), `inputs`, `recursive`, `needs_volume` and `intraday_only`.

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

Other nulls:
- **RSI of a flat series is NaN (null).** When the average loss is 0, RSI is 100 if the average gain is above 0, and null if the average gain is 0 too (a series that has not moved since its first bar, so RSI is undefined).
- **`relvol` is null** on a bar with missing volume, and when the mean of the n volumes is 0. Bars with missing volume are left out of the n volumes, so the window is the n most recent non-missing volumes, which can reach further back than n bars.
- **`vwap` is null** on a bar with missing volume and while the session's cumulative volume is 0. A missing-volume bar adds nothing to the sums.
- **`obv` is null** on a bar with missing volume.
- Missing volume is stored as 0 and marked by a `missing_volume` data issue. A genuine zero volume is used as 0 and flagged `zero_volume`.

### OBV restart
After a missing-volume bar the running total is not comparable with the one before it. OBV therefore restarts at 0 on the first bar after a missing-volume bar, and that bar has `obv.restart = 1`. `restart` is computed as a float by the kernel and **cast to uint8 when the result is read** (NaN becomes 0). It is a flag column: it has no `first_valid` entry and no null counts.

### VWAP anchor
VWAP resets when the session date changes. The date is the New York date for equities and ETFs and the UTC date for crypto, so post-market bars stay with their session and a DST change cannot move a bar. It runs over whichever bars the `sessions` filter keeps, so with `sessions=all` an equity session starts at pre-market. VWAP is refused on timeframes above 4h (`1m` to `4h` only) because it restarts each session. The asset class must be `equity`, `etf` or `crypto`.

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
- **Recursive** indicators (`ema`, `rsi`, `macd`, `atr`, `obv`) take the previous chunk's **key** as the previous link, so a change anywhere makes that chunk and every later one stale.
- **Rolling and anchored** ones (`sma`, `bbands`, `relvol`, `vwap`) take a 64-bit digest of the previous chunk's carried **state**, the only thing they carry from the past. A changed chunk goes stale, and a later one only if the state it starts from changed. Until the earlier chunk has been recomputed that state is unknown, so `plan` reports such chunks as stale; its stale count is an **upper bound** for rolling indicators.
- `input_fingerprint` in the evidence is the chain key of the first requested instance's last planned chunk (the chunk holding `end`). It covers every bar from the series start to that chunk, and it depends on which instance comes first.
- `ENGINE_VERSION` (now `"1"`) must be bumped on any kernel or indicator-definition change. `CACHE_SCHEMA_VERSION` (now 2) discards the whole cache at the next open.

**What the hashes rely on.** A chunk's input hash XOR-combines per-row hashes, so two identical rows would cancel out. That is safe because `merge_bars` keeps exactly one row per `ts` (per dataset), and the quality validator never inserts a second `data_issues` row for the same `(kind, start)`. A future writer of bars or issues must keep both invariants. An instrument's asset class and the timezone database are not in the key: the asset class is set once when the instrument is inserted and never changed, and past daylight-saving rules do not change, so neither can alter existing chunks.

**Reading is checked.** Each chunk overlapping the window is read again and its input hash compared with the planned one before its values are used. If a sync landed in between, the compute stops with `PlanOutdated` and plans again, so a result is exactly the data it was planned from. The route and the task make up to 3 attempts, then fail with `analysis.data_changed` (409).

**Prepends and syncs.** The newest-first sync adds older history, which changes the first chunk's hash. Rolling indicators recompute only the chunks whose bars or incoming state changed; recursive indicators recompute from the first changed chunk to the end, when next viewed. Their values then shift slightly, which is why results are marked provisional while history is pending. New bars at the end change only the last chunk (or two): in the bench, 100 appended bars made one chunk per request stale.

## Cache
Stored in `cache/analysis.duckdb`, attached to the market database as catalog `ac` (one memory limit, one thread pool; ruling R2 confirmed concurrent write transactions on the two catalogs). It is disposable: a different schema version, or a file DuckDB cannot read, is deleted and recreated empty. Cache writes use their own lock, never the market writer. The size cap per profile is in [RESOURCE_MANAGEMENT.md](RESOURCE_MANAGEMENT.md); eviction is least-recently-used, down to 90% of the cap. Deleting an instrument drops its chunks. `POST /analysis/cache/clear` empties it and writes an audit entry (kind `settings`, action `analysis_cache_clear`, no payload). Chunk payloads are stored uncompressed (schema 2) because fetching from a compressed column was slow (about 46 ms per chunk on the benchmark cache; stored uncompressed, the per-chunk scan cost fell from about 71 ms to about 5.5 ms, about 13 times, and a fetch on a synthetic table from 4.8 ms to 0.19 ms, about 25 times); the file on disk is therefore about 45% larger than the cap's byte count. Design reasons and alternatives: [ADR 007](adr/007-analysis-chunk-cache.md).

## Chart
How the app draws the results (`app/src/screens/AssetWorkspace/`).
- **Menu.** The Indicators menu in the chart toolbar lists the registry by family (trend, momentum, volatility, volume). Choosing one adds it with its resolved default parameters. Parameters are edited in a dialog (Edit on an instance under "On the chart"), because a menu does not let Tab reach inputs. A disabled item stays focusable with `aria-disabled` and shows its reason: intraday-only (VWAP) on a daily-or-longer timeframe, or the cap of 8.
- **Selection.** Up to 8 instances, no duplicate id and params. The selection is saved per instrument in the layout store (`quantora.layout.v1`) and validated on every load; a bad saved value falls back to none. Intraday-only indicators stay in the selection on daily bars but are not drawn, and they count toward the cap.
- **Placement.** Overlays (SMA, EMA, Bollinger, VWAP) draw on the price pane. Others get a sub-pane. Sub-panes take **equal shares**: each takes 18% of the chart height (`SUB_PANE_RATIO`) below the volume pane, and the price pane takes the rest but never less than 30% (`PRICE_PANE_MIN`); when that floor binds, the panes below shrink together.
- **Window.** Indicators are fetched for the visible window (at most 20,000 bars) with the dataset's adjust and the sessions actually in use. A result that does not belong to the drawn window is never painted. Points are matched to bars by UTC `ts`; a count mismatch shows an error instead of a misaligned line.
- **Gaps.** Warm-up and missing-volume nulls are gaps, never zeros.
- **Legend.** A text legend under the OHLC line shows each instance's label and the value at the hovered bar (a dash where there is none). Colour is never the only cue.
- **States.** "Calculating…" is a chip that shows at once. The "Loading indicators…" status row appears only after a 250 ms delay, so a quick answer causes no flicker. For a queued calculation the app asks again **once**, 60 s after the task id first arrives (and on the task's completion event). Amber "provisional" text shows while history syncs. A volume indicator whose values are null **because of missing volume** on every row of the result shows "No volume for this range" (derived from the null counts; its series is cleared); partial missing volume is not marked. A count of flagged bars is shown whenever the result has any, whether or not a volume indicator is selected. The Evidence drawer has an Indicators section (the provisional sentence is shown once).
- **Palette.** Series colours come from the theme tokens. Every pair of series colours, and each series against rise, fall and amber, in the standard and colour-blind sets, must differ by OKLCH hue of at least 25 degrees **or** a contrast of at least 1.4 (`design/contrast.test.ts`). The series colours are the same in the colour-blind set.
- **Not included.** ⌘K indicator commands are a deferred follow-up.
