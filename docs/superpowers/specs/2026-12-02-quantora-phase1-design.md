# Quantora — Architecture and Phase 1 Plan (rev 4: two independent reviews folded in)

## Context

The user supplied a full product spec (v1.2) for **Quantora**: a private, local-first macOS research terminal. It combines local quant analysis, on-demand local forecasting (official Kronos first) and OpenAI reasoning. It is for research, education and simulation only, with no trading. It must run well on **16 GB Apple Silicon** and scale up on bigger Macs. Spec §20 asks for the whole architecture first and then **only Phase 1** to be built: the app foundation, data, charts, and hardware-adaptive resource management. The user also requires the UI to be **smooth, beautiful and state-of-the-art**.

Starting state: `/Users/kheir/Work/my-space/quantora` is empty and is not a git repo.

### Facts found during recon
| Fact | Consequence |
|---|---|
| This Mac is an **M3 Pro, 18 GB** (the spec's "Balanced" tier), not the M5 Pro with 24 GB | All Phase 1 measurements come from this Mac. 16 GB behaviour is approximated (see §12); the 16 GB and 24 GB tiers stay marked *unverified* until tested on real machines |
| macOS memory-pressure level is **2 (warn)** with 0.8 GB of swap in everyday use | "Warn" must slow work down but never block it (§3) |
| Node 22, pnpm, uv and Python 3.13 are installed; **Rust is not** | Install `rustup` in M0, after asking the user |
| Kronos is **MIT** (code and weights). Kronos-base weights are 409 MB, F32. The code is not a pip package (it lives in the repo's `model/` folder). It pins `pandas==2.2.2` (no cp313 wheels) and takes **at most 512 bars of context**. `sample_count` **averages** its samples | Engine on **Python 3.12**. Phase 3 vendors Kronos at a pinned commit into a separate model-worker environment (§8). It loops single-sample runs to build forecast distributions, and rejects context over 512 bars instead of truncating |
| Alpaca free plan: history since 2016, 200 calls/min, apparently consolidated (SIP) historical bars with only the last 15 minutes withheld. A free account is required | Equities provider. The SIP volume must be **verified live in M4** |
| Binance public klines need no key, cover 1m–1M including 4h, and include a quote-volume field. Their volume is **one exchange only**. `api.binance.com`, `data-api.binance.vision` and Coinbase all answered HTTP 200 from here | Crypto provider. Volume is labelled `single_venue` |
| Tiingo's free intraday volume is IEX-only and it allows 50 requests/hour | Rejected |

### Decisions
**Confirmed by the user:**
- Free official data APIs (Alpaca + Binance) plus file import.
- **Tauri 2 + React/TS** for the desktop shell.
- A smooth, beautiful UI.

**My calls** (open to correction):
- Python 3.12, managed with uv.
- DuckDB for market data and SQLite for app state.
- Raw bars stored, with split adjustment applied when reading.
- **Offline is the default network mode on first launch**; the user turns on sync during onboarding.
- Equities show **regular trading hours by default**, with a toggle for extended hours.
- Each local model runs in its **own worker process** (Phase 3).
- No telemetry of any kind.

| Shell option | Trade-off | Decision |
|---|---|---|
| **Tauri 2 + React/TS** | Uses the system WebKit (about 100–150 MB overhead); needs Rust, but the Rust code stays small | **Chosen** |
| Electron + React/TS | Bundles Chromium (+300–500 MB at baseline), which works against the 16 GB target | Rejected |
| Native SwiftUI | Leanest, but drops React/TS; charts would still need a web view, so two UI stacks | Rejected |

## Scope
**Phase 1 goals** (spec §16): every item in the traceability table in §13.

**Non-goals for Phase 1:**
- Indicators and analysis (Phase 2).
- Torch, Kronos and the ModelScheduler implementation (Phase 3); only the interfaces are designed now (§8).
- OpenAI (Phase 4).
- A signed and packaged `.app` with bundled Python (Phase 8); Phase 1 is a developer build run with `pnpm tauri dev`.
- Backup and restore (Phase 8); all data lives in one folder so a Time Machine copy captures it.

**Anti-goals:**
- Loading whole datasets into RAM.
- Silently changing data: bad data is flagged, never fixed.
- Any network request in offline mode, including fonts or CDNs.
- Secrets in env vars, argv, logs or the engine's disk.
- Storing an unfinished candle as if it were final.
- Assuming 24 GB of memory.
- A janky or templated UI.

---

## 1. Architecture

```
┌──────────────── Tauri 2 shell (Rust, small) ────────────────┐
│ single-instance lock · spawns/supervises engine (proc group) │
│ Keychain (keyring, apple-native) · native window/vibrancy    │
│ hands {port, token} to UI · CSP: 127.0.0.1 only              │
└────────┬───────────────────────────────────────▲─────────────┘
         │ stdin JSON lines: init{token,secrets}, │ stdout: READY port=N
         │ secret.update, shutdown; EOF ⇒ exit    │ (logs → file, not stdout)
┌────────▼───────────────────────────────────────┴─────────────┐
│ Engine: Python 3.12 · FastAPI/uvicorn on 127.0.0.1 · token    │
│  api/        REST + WS /events (OpenAPI → generated TS types) │
│  hardware/   detector, monitor (memory, swap, CPU, GPU, disk) │
│  resources/  ResourceManager, profiles, leases, pressure FSM  │
│  tasks/      priority queue, pause/resume/cancel, persistence │
│  net/        EgressGateway — the ONLY internet path           │
│  data/       providers/ store/ quality/ sync/ importexport/   │
│  ── seams (designed now, built later): analysis/ (P2),        │
│     models/ + model workers (P3), orchestrator/ (P4) ──       │
└──────────────────────────────────────────────────────────────┘
   React UI (WebKit) ⇄ engine: HTTP (JSON + Arrow IPC) and WS
```

**How it stays usable on 16 GB:**
1. Disk is the source of truth. DuckDB runs with a `memory_limit` set by the profile and a `temp_directory` to spill to.
2. Provider sync and file import stream pages: each page is merged and released before the next one starts.
3. The chart holds a capped window of bars, and older bars load lazily as the user scrolls.
4. Every heavy job runs under a ResourceManager lease, and the pressure state machine throttles or holds those leases.
5. No model is ever resident in Phase 1. In Phase 3 models run in separate worker processes, so unloading a model means its process exits and the OS gets **all** of its memory back.
6. There is no general-purpose local LLM at all (spec §5.5).

### Modules
| Module | Responsibility | Phase |
|---|---|---|
| `app/src-tauri` | Window, single instance, engine lifecycle, Keychain | 1 |
| `app/src` | UI screens, engine client, chart worker | 1+ |
| `engine/api` | HTTP routes, WS events, auth, Host/Origin checks | 1 |
| `engine/hardware` | Static hardware facts and live metrics | 1 |
| `engine/resources` | Profiles, pressure state, leases (the base the Phase 3 ModelScheduler builds on) | 1 |
| `engine/tasks` | Background queue, persistence, cancel/pause | 1 |
| `engine/net` | Egress gateway, network modes, rate limiters, retries | 1 |
| `engine/data` | Instruments, bars, coverage, quality, calendars, sync, import/export | 1 |
| `engine/analysis` | Indicators, volume, statistics (spec §4 engines) | 2 |
| `engine/models` | ForecastModel adapters, model workers, ModelScheduler | 3 |
| `engine/orchestrator` | Research Manager, agents, OpenAI client, cost manager | 4 |

### Repo layout
```
quantora/
  app/                     pnpm · Vite · React 19 · TS strict
    src/ screens/ components/ design/ (tokens, fonts) engine/ (client, generated types, worker) state/
    src-tauri/ src/{main,engine,secrets,window}.rs
  engine/                  uv · requires-python ">=3.12,<3.13"
    quantora_engine/{api,core,hardware,resources,tasks,net,data}/
    tests/{unit,integration,fixtures}/   bench/   (live tests: -m live, opt-in)
  docs/ PRODUCT_SPEC.md ARCHITECTURE.md adr/ HARDWARE.md RESOURCE_MANAGEMENT.md
        MODEL_LIFECYCLE.md DEPENDENCIES.md SECURITY.md DATA.md KNOWN_LIMITATIONS.md
        PROGRESS.md superpowers/{specs,plans}/
  Makefile (setup, dev, test, lint, bench, typegen)
```
The data folder is `~/Library/Application Support/Quantora/` and holds `market.duckdb`, `app.sqlite`, `tmp/` (DuckDB spill), `logs/` (rotating JSON logs, 10 × 10 MB) and `cache/` (symbol lists).

---

## 2. Process, security and lifecycle
- **Single instance:** `tauri-plugin-single-instance`. Opening the app a second time focuses the existing window. This guarantees only one engine ever holds the DuckDB file lock.
- **Starting the engine:**
  1. `make setup` runs `uv sync --frozen` once, which creates `engine/.venv`.
  2. At launch, Rust starts **`engine/.venv/bin/python -m quantora_engine` directly**, in a **new process group**, using `std::process::Command`. uv is never invoked at runtime, so the launcher can't resolve or download anything and can't break offline mode. Rust resolves the repo path at build time; the Tauri sidecar mechanism waits for Phase 8.
  3. Meanwhile **the UI shell renders immediately** with a "Starting engine…" state, so engine start-up time (pandas, pyarrow and DuckDB imports) never shows as a blank window. The engine also loads its heavy modules lazily.
  4. The first stdin line is `{"type":"init","token":<256-bit>,"secrets":{…}}`.
  5. The engine binds `127.0.0.1:0` itself, passes the socket to uvicorn, and prints `READY port=N` to stdout.
  6. All engine logs go to files, never to stdout.
  7. Rust waits up to 20 s for READY. Rust passes `{port, token}` to the UI through a Tauri command.
- **Auth and hardening:**
  - HTTP requests carry `Authorization: Bearer`. The WebSocket token goes in `Sec-WebSocket-Protocol`, never in a URL.
  - The engine rejects any request whose `Host` isn't `127.0.0.1:N`, which blocks DNS-rebinding attacks.
  - CORS allows only `tauri://localhost` and the Vite dev origin.
  - Access logs are disabled.
  - The CSP is `default-src 'self'; connect-src 'self' ipc: http://ipc.localhost http://127.0.0.1:* ws://127.0.0.1:*; style-src 'self' 'unsafe-inline'; img-src 'self' data:; font-src 'self'`. Radix's scroll lock injects `<style>` tags, which is why `style-src` allows inline styles. **Fonts are bundled**, with no CDN.
- **Secrets:**
  - Secrets are held only in the Keychain, through the `keyring` crate with the **`apple-native` feature**. Without that feature, keyring v3 silently falls back to an in-memory mock.
  - Alpaca credentials are a **pair, a key ID and a secret key**, plus a key type (paper or live) that decides which trading-API host is used for the asset list.
  - When the user saves a key, Rust writes it to the Keychain and then sends `secret.update` over stdin; the engine keeps it only in memory.
  - Logging redacts secrets: a filter scrubs known key patterns, and a test checks this.
  - KNOWN_LIMITATIONS records that unsigned dev builds may show the Keychain prompt again after each rebuild.
- **Shutdown:**
  1. On quit, Rust sends `shutdown` over stdin.
  2. The engine cancels running tasks at their next checkpoint, runs a DuckDB `CHECKPOINT`, closes SQLite and exits.
  3. After 5 s, Rust sends SIGTERM to the process group, and after another 2 s, SIGKILL.
  4. The engine also exits on stdin EOF, so it can't be orphaned if the app crashes.
- **Engine crash:** Rust restarts it with backoff (1, 2, 4, 8 s, at most 5 tries). The UI shows an "Engine stopped — restarting" banner, and after the final failure a "Restart engine" button and a link to open the logs. Tasks that were running are marked `interrupted`.
- **Schema migrations:** both databases have a `schema_version` table and ordered migration files. Before a migration runs, the database file is copied to `*.pre-vN.bak`. If a migration fails, the engine refuses to start and the UI shows the error plus the backup path.
- **Network modes (spec §13):**
  - `offline` (default on first launch): the gateway refuses every request.
  - `sync`: provider hosts only.
  - `hybrid`: identical to `sync` in Phase 1, since no OpenAI client exists yet.
  The mode is stored in settings and takes effect immediately. If the user switches to offline, in-flight requests are cancelled. KNOWN_LIMITATIONS records that offline mode controls the app's own traffic only; it is not an OS firewall.
- **No telemetry** and no update checks.

## 3. Resource management (spec §14)
- **HardwareDetector** (read once at startup, cached):
  - `hw.optional.arm64` must equal 1, which confirms Apple Silicon and unified memory. **On an Intel Mac the app refuses to start** and says why: the spec targets Apple Silicon only.
  - From `sysctl`: unified memory = `hw.memsize`, the chip from `machdep.cpu.brand_string`, and P and E cores from `hw.perflevel0.physicalcpu` and `hw.perflevel1.physicalcpu`.
  - GPU core count from `system_profiler SPDisplaysDataType -json`.
  - macOS version, data-folder volume and free disk space.
  - MPS shows "checked in Phase 3".
- **SystemMonitor** (every 2 s, published to WS `system.metrics`):
  - `kern.memorystatus_vm_pressure_level` (1 normal, 2 warn, 4 critical).
  - Swap used, plus its change over the last 60 s.
  - Compressed and wired memory, via `vm_stat`.
  - psutil system CPU usage.
  - Per-process memory as **`phys_footprint`**, from `proc_pid_rusage` via ctypes into libproc. That's the figure Activity Monitor shows; RSS is distorted by DuckDB and Arrow memory-mapping. It's reported for the engine and the Tauri process, and every budget and check uses it. The WebKit content process is an XPC service with no parent link to the app, so it shows "n/a" in Phase 1.
  - The top 5 processes by memory, so the user can see what else is competing for RAM (spec §14.2).
  - GPU utilisation from `ioreg -r -d 1 -c IOAccelerator` "Device Utilization %", best effort, shown as n/a if unavailable.
  - Every 60 s: data-folder size and free disk space.
- **Pressure state machine** (starting thresholds, calibrated in M7):
  - The static kernel level can't be the trigger on its own, because this Mac sits at level 2 all the time. The machine reacts to **rates of change**: growth in swap and in compressed memory, and pageouts per second from `vm_stat`.
  - Headroom only **sizes** the budgets; it is never used as a live trigger.

  | State | Enter when | Leave when | Effect |
  |---|---|---|---|
  | Normal | — | — | Profile limits |
  | Elevated | (level ≥ 2 **and** any of: swap +256 MB/60 s, compressed memory +512 MB/60 s, pageouts > 500/s) for 3 samples | 8 consecutive calm samples (hysteresis) | Background concurrency 1; `batch_rows` ÷ 2; interactive work unaffected |
  | Critical | level 4 for 2 samples, **or** swap +1 GB/60 s, **or** pageouts > 2,000/s sustained for 10 s | 8 consecutive samples below the threshold | No new background leases; running leases get `shrink` and hold at their next checkpoint; banner in the UI |
- **Profiles:**

  | | Economy | Balanced | Performance |
  |---|---|---|---|
  | Suggested when RAM is | ≤ 16 GB | < 24 GB | ≥ 24 GB |
  | DuckDB `memory_limit` / threads | 1 GB / 2 | 2 GB / 4 | 3 GB / 6 |
  | Engine memory budget (phys_footprint) | 2.5 GB | 3 GB | 4 GB |
  | Headroom (from spec §14.4) | 5 GB | 5.5 GB | 7.5 GB |
  | `batch_rows` | 50k | 100k | 250k |
  | Background concurrency | 1 | 2 | 3 |
  | Model slots / idle unload (Phase 3) | 1 / immediately | 1–2 / 2 min | 2–3 / 10 min |
  | Default forecast samples (Phase 3) | 10 | 20 | 50 |

  - The user can override the profile.
  - Changing profile takes effect at the next lease, and DuckDB settings change **only between queries**, because changing them mid-query causes out-of-memory errors.
  - The pressure state always overrides the profile.
  - DuckDB's limit covers only its buffer manager, so the engine memory budget is tracked separately.
- **Leases:**
  - Usage: `async with rm.lease(ResourceEstimate(memory_mb, kind=io|cpu|model, priority=interactive|background|maintenance)) as lease:`. The lease exposes `batch_rows`, `should_yield()` and `shrink_events`.
  - A lease is granted when `used + estimate ≤ budget` and the pressure state allows it.
  - **If an estimate exceeds the whole budget**, the task fails fast with a plain explanation ("This import needs about 3.1 GB; Economy allows 2.5 GB. Choose a shorter range or switch profile") instead of risking swap (spec §14.7).
  - **Disclosure:** whenever a task ran with reduced batches or was held because of pressure, the task's `notes` record it and the UI shows it (spec §14.8).

## 4. Background tasks
- An asyncio scheduler with three priority classes: interactive > background > maintenance.
- Blocking DuckDB and IO work runs in a bounded thread pool.
- Each task has a cooperative `CancelToken`, checked at every page boundary.
- Task states: `queued`, `waiting_resources`, `running`, `paused`, `completed`, `failed`, `cancelled`, `interrupted`.
- **Pause:** the task stops at its next checkpoint, releases its lease and keeps its place in the queue. **Resume** re-acquires a lease and continues from its checkpoint (for sync, `coverage.end_ts`).
- Tasks persist in SQLite (`tasks` table: params, state, progress, notes, error). After a restart, tasks that were running become `interrupted` and can be resumed with one click.
- Progress events go out over WS, at most 4 per second per task.
- Task types in Phase 1: `sync_bars`, `import_file`, `export_bars`, `refresh_symbol_universe`, `validate_dataset`.
- No Celery and no Redis.

## 5. Data (spec §12)
### Storage
**DuckDB `market.duckdb`** (single writer lane; one connection with a `cursor()` per worker thread):
- `instruments(id, symbol, name, asset_class[equity|etf|crypto], exchange, provider, provider_symbol, currency, base_asset, quote_asset, tz, price_precision, status[active|delisted|unknown], added_at)`
- `bars(instrument_id, timeframe, source, ts, open, high, low, close, volume, turnover NULL, trade_count NULL, vwap NULL, session[regular|pre|post|na], ingested_at)`
  - **The logical key is `(instrument_id, timeframe, source, ts)`.** Data from different sources never overwrites each other: an import and a provider sync of the same instrument are separate datasets, revisions are only compared within one source, and **every read names one source**. The default is the dataset's `primary_source` in `coverage`, and the Evidence drawer lets the user switch it.
  - `ts` is the **bar open time in UTC**. Daily and longer equity bars are keyed to **session date 00:00 America/New_York**, and crypto daily bars to 00:00 UTC, as documented in DATA.md.
  - Bars are stored **raw (unadjusted)**.
  - There is **no PK index**, which keeps memory use and bulk loads lean. Each write goes page → staging → in-batch dedupe (`QUALIFY row_number()=1`) → anti-join insert plus an update of changed rows, all in one transaction. Rows are inserted ordered by `(instrument_id, timeframe, ts)` so zone maps keep range reads fast.
  - A test guarantees duplicate-free storage.
  - Scale target: hundreds of instruments on daily and hourly bars, and full 1m history for a few dozen.
- `corporate_actions(instrument_id, ex_date, kind[split|dividend], ratio, cash, source)`. A split-adjusted view is computed on read with a cumulative-factor window: **prices are divided by the cumulative ratio and volume is multiplied by it**, with a test on a known split such as AAPL 4:1 in 2020. Dividend adjustment is deferred and recorded in KNOWN_LIMITATIONS.
- `coverage(instrument_id, timeframe, source, is_primary, start_ts, end_ts, bar_count, volume_scope[consolidated|single_venue|unknown], turnover_kind[measured|none], derived_from NULL, last_synced_at, last_error)`: per-dataset provenance.
- `data_issues(id, instrument_id, timeframe, ts_start, ts_end, kind[gap|missing_volume|zero_volume|ohlc_invalid|duplicate_in_source|outlier|revised], detail, detected_at)`.
- `symbol_universe(provider, provider_symbol, name, asset_class, status, fetched_at)`: a cached list of each provider's symbols, so **symbol search works offline**.

**SQLite `app.sqlite`** (WAL): `schema_version`, `settings`, `watchlists`, `watchlist_items`, `tasks`, `audit_log` (egress requests, settings changes, key added or removed (never the value), imports and exports). The audit log is pruned after 180 days; the retention is configurable.

### Integrity rules
- **No unfinished bars.** A bar is stored only when `open_ts + duration ≤ now − provider_delay`. Binance's still-open kline is dropped, and Alpaca's last 15 minutes are excluded.
- **Revisions.** Each sync re-fetches an overlap window (the last 3 bars on intraday timeframes, the last 5 sessions on daily). Changed values are updated, and each change is logged as a `revised` issue (spec §12, historical revisions).
- **Validation, flagged and never fixed:**
  - OHLC consistency (`low ≤ min(open, close)`, `high ≥ max(open, close)`, all prices > 0).
  - Volume that is missing, zero or negative.
  - Duplicate timestamps in the source data.
  - Gaps that the calendar says shouldn't exist.
  - Outliers: a move of more than 10 × the median absolute 1-bar return over 100 bars, flagged only.
- **Calendars.**
  - `exchange_calendars` XNYS provides regular sessions, holidays and early closes. It's built with an explicit `start="2000-01-01"`, because its default window rejects older imports. It's built lazily in the background, never on the startup path, and cached.
  - It has **no** pre/post-market windows, so those are fixed constants: pre 04:00–09:30 and post 16:00–20:00 America/New_York, and on early-close days post runs from the early close to 20:00.
  - Holidays are never flagged as gaps. Crypto is treated as trading 24/7.
- **Equity timeframes and sessions.**
  - Alpaca's 1h bars are aligned to the clock, so a 09:00 bar mixes pre-market and regular hours, and a per-bar session tag would be wrong.
  - **Fetched natively** from Alpaca: 1m, 5m, 15m and 30m (all align with 09:30), plus 1D, 1W and 1M. Each ≤30m bar gets a `session` tag.
  - **1h and 4h equity bars are built locally from the 30m bars, regular hours only, anchored at 09:30.** So 1h runs 09:30, 10:30 … 15:30, and the last bar is a 30-minute partial; 4h runs 09:30 and 13:30.
  - Volume is the sum of the 30m volumes, and the result is stored as its own dataset (`source=derived:alpaca-30m`, `derived_from` set, evidence kind `calculated`). A test checks that derived volume equals the sum of its 30m bars.
  - Extended hours are shown on timeframes of 30m and below. On 1h and above, the RTH toggle is disabled with a tooltip explaining why.
  - In M4 I verify whether Alpaca's 1D bars include extended-hours volume, and document the result in DATA.md.
  - Crypto: every timeframe is fetched natively and tagged `session=na`.
- **Units.** Crypto volume is in the base asset and turnover in the quote asset. Equity volume is in shares, and Alpaca supplies no turnover (`turnover_kind=none`, with nothing estimated or stored). Documented in DATA.md.
- **Delisted and renamed symbols.** Delisted or renamed symbols are marked `status`, never deleted. Survivorship bias is recorded in KNOWN_LIMITATIONS.

### Providers and sync
- **Protocol** (`data/providers/base.py`):
  - `capabilities()` returns timeframes, asset classes, earliest date, `volume_scope`, `has_turnover`, `delay` and `rate_limit`.
  - Methods: `list_symbols()`, `fetch_bars(ref, tf, start, end) -> AsyncIterator[pa.Table]`, `fetch_corporate_actions(ref, start, end)`.
- **Alpaca:**
  - **Bars** come from `data.alpaca.markets` with `/v2/stocks/{sym}/bars`, `feed=sip`, `adjustment=raw` and page tokens. **Splits** come from `/v1/corporate-actions`; the exact shape is verified in M4.
  - The **asset list** comes from the trading API's `/v2/assets`: `paper-api.alpaca.markets` or `api.alpaca.markets`, depending on the key type.
  - Token bucket at 180/min, kept under the 200 limit.
- **Egress allowlist:** `data.alpaca.markets`, `paper-api.alpaca.markets`, `api.alpaca.markets`, `data-api.binance.vision`, `api.binance.com`. Every other host is refused.
- **Binance:** `data-api.binance.vision` first, falling back to `api.binance.com`. Uses `/api/v3/klines` (1000 bars per call) and `exchangeInfo`, which also gives tick size for `price_precision`. Request weight is tracked from the `X-MBX-USED-WEIGHT-1M` header, staying under 80% of the limit. HTTP 429 means back off; HTTP 418 means stop and tell the user.
- **Retries:** both providers retry with exponential backoff plus jitter, honour `Retry-After`, and allow at most 5 tries per page. On network loss the task becomes `interrupted` and can be resumed.
- **Sync** is incremental from `coverage.end_ts` minus the overlap window, or from the user's chosen start date for a first sync. It can run per instrument and timeframe, per watchlist ("Refresh watchlist"), or as an optional launch-time refresh of watchlists when the mode isn't offline (a maintenance-priority task).
- **Import:**
  1. The file is picked through the native dialog (`tauri-plugin-dialog`), which passes its path to the engine.
  2. DuckDB `read_csv`/`read_parquet` reads it as a stream.
  3. The user gets a preview (first 200 rows, inferred columns), a column-mapping step, a timezone and timeframe choice, and an instrument choice.
  4. Validation runs on a staging table and produces a report: counts, issues and date range.
  5. The data is merged only after the user commits.
  6. Imported data is tagged `source=import:<filename>`.
  7. Files over 2 GB need an extra confirmation.
- **Export:** CSV or Parquet for one instrument, timeframe and date range, written with DuckDB `COPY` and a provenance sidecar `.json` (spec §12 data export).

## 6. Engine API (contract)
FastAPI produces the OpenAPI document, and **`openapi-typescript` generates the TS types** (`make typegen`), with a CI-style check that fails when the generated types are stale.

**Endpoints:**
- System: `GET /health`, `GET /system/hardware`, `GET /system/status`.
- Settings: `GET|PUT /settings`, `PUT /settings/profile`, `PUT /settings/network-mode`.
- Instruments: `GET /instruments`, `GET /instruments/search?q=` (searches the local symbol universe), `POST /instruments`, `DELETE /instruments/{id}` (with confirmation; deletes its bars), `GET /instruments/{id}/coverage`.
- Bars: `GET /bars?instrument_id&tf&source&adjust=raw|split&sessions=regular|all` plus **one of** `before=ts&limit`, `after=ts&limit` or `from&to`. Returns **Arrow IPC**, at most 20,000 bars. The options cover scrolling back, scrolling forward into the trimmed window, and refreshing a range after `data.updated`.
- Data issues: `GET /issues?...`, paged.
- Watchlists: full CRUD plus reorder.
- Jobs: `POST /sync`, `POST /import/preview`, `POST /import/commit`, `POST /export`.
- Tasks: `GET /tasks`, `POST /tasks/{id}/{pause|resume|cancel}`.
- Audit: `GET /audit?kind=egress`, paged.

**WS `/events`:** `task.state`, `task.progress`, `system.metrics`, `system.pressure`, `data.updated{instrument_id, tf, range}` (the UI refreshes only the affected chart), and `engine.notice`.

**Errors** use one shape: `{code, message, hint}`. Messages are written for the user, in plain terms.

## 7. UI: smooth, beautiful, current
> **Amended 2026-12-05.** Colour, type, shape and motion are amended by [`2026-12-05-steady-family-restyle-design.md`](2026-12-05-steady-family-restyle-design.md), which is binding where the two differ. The layout, the ⌘K palette, the chart as the hero, the Evidence drawer and the smoothness budgets below still stand.

**Design direction: "Instrument panel at night."** The chart is the hero and the chrome around it stays quiet. The goal is a precision instrument, not a SaaS dashboard.
- **Colour tokens** (dark is the default; a light "Daylight" theme comes from the same tokens):

  | Token | Value | Role |
  |---|---|---|
  | Night | `#101826` | App background |
  | Deep slate | `#172133` | Panels |
  | Hairline | `#243049` | Dividers |
  | Mist | `#C9D2E0` | Secondary text |
  | Snow | `#EEF2F7` | Primary text |
  | Rise | `#2BB3A3` | Up moves |
  | Fall | `#E8586B` | Down moves |
  | Signal amber | `#F2B84B` | Used *only* for evidence and attention: data-quality marks, focus, provenance |

  Rise and Fall can be swapped for a colour-blind-safe blue/orange pair. Every pairing meets WCAG AA contrast, checked by a token test.
- **Type.**
  - Bundled **IBM Plex Sans** for the UI and **IBM Plex Sans Condensed** for tables and axes (both OFL).
  - `tabular-nums` everywhere.
  - Monospace only in raw-data views.
  - Sentence-case labels; the type scale is 12/13/15/18/24.
- **Layout.**

  ```
  ┌─┬──────────────────────────────────────────┬──────────┐
  │ │  AAPL  Apple Inc.  1h ▾   RTH ▾   ⌘K     │ Evidence │
  │R│                                          │ source   │
  │a│     candlesticks (≥70% of the area)      │ coverage │
  │i│     amber marks: gaps / missing volume   │ volume   │
  │l│──────────────────────────────────────────│ scope    │
  │ │     volume pane                          │ issues   │
  ├─┴──────────────────────────────────────────┴──────────┤
  │ ● Offline  Balanced  Pressure: elevated  2 tasks       │
  └───────────────────────────────────────────────────────┘
  ```

  - A ⌘K command palette (cmdk) is the main way to open symbols, change timeframes, run syncs and switch modes.
  - Navigation sits in an icon rail on the left.
  - Panes are resizable, and the layout is saved per asset.
  - Native window: transparent titlebar with the traffic lights inset, and sidebar vibrancy.
  - Content is left-aligned on an 8 px grid.
- **The one memorable element:** the Evidence drawer and the amber provenance marks on the chart. In Phase 3 the same space holds the forecast uncertainty fans.
- **Defaults deliberately avoided:** near-black with an acid accent, monospace labels everywhere, grids of identical cards, gradient washes, and entrance animations everywhere.

**Smoothness engineering** (budgets that are measured, not assumed):
- **Budgets:**
  - 60 fps while panning and zooming 20k bars.
  - Under 100 ms from input to response.
  - No main-thread task over 50 ms.
  - Shell visible ≤ 1 s after launch, and the first chart interactive ≤ 3 s, from local data.
  - All of these are measured on a **`pnpm tauri build --debug`** build, whose frontend is a production Vite bundle with the real CSP, never on the dev server.
- **Data path:** Arrow IPC is decoded in a **Web Worker** into typed arrays and handed to Lightweight Charts v5.
- **Lazy loading:** `subscribeVisibleLogicalRangeChange`, then fetch older bars (`before=`) or newer ones (`after=`), then `setData` with the merged array.
  - After bars are **prepended**, the visible logical range is shifted by the number of prepended bars, so the view doesn't jump.
  - The window is capped at 20k bars per series and trimmed from the far side.
  - `data.updated` re-fetches only the affected range, and only if it overlaps the window.
- **Display timezone:** Lightweight Charts has no timezone support. The worker shifts each bar's UTC timestamp by its own offset for the chosen zone (exchange, local or UTC), handling DST per bar through `Intl`. The axis and crosshair show the shifted time, and the tooltip and Evidence drawer show the real UTC timestamp alongside it.
- **Gap and missing-volume shading** is a custom series primitive.
- `useTransition` keeps the old chart visible while a new timeframe or symbol loads, so there's never a blank flash. Skeletons appear only on the first load.
- Hovering a watchlist row prefetches its bars (TanStack Query cache).
- Long lists (issues, tasks, egress log, coverage, symbol search) are virtualised with TanStack Virtual.
- WS events are batched once per animation frame, and the memory chart updates once per second.
- **Motion:** 140 ms ease-out when panels open, a spring for the drawer, and motion only in response to the user. `prefers-reduced-motion` is respected.
- Radix primitives provide accessible menus, dialogs and tabs styled with our tokens. Every control shows a visible focus ring.

**Screens:**
- **Onboarding (first run):**
  1. A welcome screen explains the network modes.
  2. The user picks a mode; the default is Offline.
  3. Optionally the user adds an Alpaca key, which goes to the Keychain.
  4. The suggested profile is shown with the hardware it was based on.
  5. The user adds a first symbol, or imports a file if they're offline.
- **Asset workspace:** the chart and Evidence drawer described above.
- **Watchlists:** create, rename, reorder and delete lists. Each row shows last price, % change and data freshness.
- **Data:**
  - Providers tab: key status, connection test and rate-limit state.
  - Sync jobs.
  - Import wizard.
  - Export.
  - Coverage table.
  - Issues browser.
- **System monitor (spec §8.9):**
  - Hardware, the active profile (with override) and the pressure state.
  - Memory and swap chart, memory footprint per process, top processes, CPU, GPU and disk.
  - Running and queued tasks, with pause, resume and cancel.
  - Network mode and the egress log.
  - Placeholders for loaded models and the OpenAI budget, marked "available in Phase 3/4".
- **Settings:**
  - Theme and up/down colours.
  - Display timezone: exchange time, local or UTC.
  - Default timeframe, and regular vs extended hours.
  - Profile, network mode, provider keys (add and remove).
  - Audit retention.
- **Dashboard:** watchlist summary, data freshness, recent tasks and pressure state. Market indices and sectors show the ETFs the user follows (SPY, QQQ, sector SPDRs) and say so.
- **Empty and error states:** every empty state names its next action (for example "No bars yet — Sync 1h for AAPL or Import a file"). An action blocked by offline mode says what blocked it and offers to switch mode. Engine-down and migration-failure screens are covered in §2.

## 8. Seams for later phases (designed now; spec §20 items 9–11)
- **Evidence taxonomy (spec §3.5):** `observed | calculated | historical_observation | model_forecast | statistical_estimate | ai_interpretation | assumption`. Every value an engine returns carries `{kind, source, as_of, version}`. In Phase 1, bars are `observed`, with `source` and coverage attached.
- **AnalysisEngine (Phase 2):** pure functions over Arrow tables, `compute(instrument, tf, range, params) -> (pa.Table, EvidenceMeta)`. Results are cached by `(input coverage hash, params, engine version)`, run under leases, and calculate incrementally.
- **ForecastModel (Phase 3):**
  ```python
  class ForecastModel(Protocol):
      info: ModelInfo  # id, variant, version, checkpoint sha256, licence, max_context, uses_volume
      def estimate(self, req: ForecastRequest, backend: Backend) -> ResourceEstimate: ...
      def load(self, backend: Backend) -> None: ...         # Backend = "mps" | "cpu"
      def forecast(self, req: ForecastRequest, cancel: CancelToken) -> ForecastResult: ...  # N sample paths
      def unload(self) -> None: ...
  ```
- **Model lifecycle (spec §8.5):**
  ```
  not_installed → installed(unloaded) → loading → ready ⇄ running → unloading → installed
                                     ↘ failed (from any state)
  ```
  - The ModelScheduler is the ResourceManager with `kind=model` leases, a slot count per profile, and an idle-unload timer.
  - Each model runs in its **own worker process** with its own environment. That isolates Kronos's pinned dependencies, and on unload the process exits, which guarantees the MPS and CPU memory goes back to the OS.
  - If MPS fails, the model falls back to CPU, and the fallback is **recorded in the result**.
  - The model is never swapped automatically for a smaller variant unless the user's settings allow it, and any such swap is disclosed.
  - Downloaded checkpoints are checked against a pinned SHA-256.
  - The full design is written up in `docs/MODEL_LIFECYCLE.md` in M0.
- **Orchestrator (Phase 4):** calls tools only through engine APIs, never the filesystem. All OpenAI traffic goes through the EgressGateway, under the budget enforced by the Cost Manager.

## 9. Dependencies and licences (pinned in M0, checked for current versions via Context7; full list in `docs/DEPENDENCIES.md`)
| Area | Packages | Licence |
|---|---|---|
| Shell | Tauri 2, tauri-plugin-single-instance, tauri-plugin-dialog, keyring (apple-native) | MIT/Apache-2.0 |
| UI | React 19, Vite, TypeScript, TanStack Query + Virtual, Zustand, Radix UI, cmdk, apache-arrow (JS) | MIT/Apache-2.0 |
| Charts | lightweight-charts v5 | Apache-2.0 (attribution required: `attributionLogo`) |
| Fonts | IBM Plex Sans and Sans Condensed | OFL-1.1 |
| Engine | FastAPI, uvicorn, pydantic, duckdb, pyarrow, httpx, psutil, exchange_calendars (brings in pandas) | MIT/BSD/Apache-2.0 |
| Dev | pytest, pytest-asyncio, respx, hypothesis, ruff, mypy, vitest, eslint, prettier, openapi-typescript, clippy | MIT/BSD/Apache-2.0 |
| Data terms | Alpaca market data terms (account required); Binance API terms | Recorded in DEPENDENCIES.md; personal research use |
| Phase 3 (not installed now) | Kronos at a pinned commit, torch, huggingface_hub | MIT/BSD |

## 10. Engineering practice
- **TDD** for all engine logic. Property tests (hypothesis) for merge idempotency and validators.
- **Provider tests** run against **recorded fixtures** with respx and never touch the network. Live tests (`-m live`) are opt-in.
- **Lint and type checks:** ruff and `mypy --strict` on the engine; `tsc --strict`, eslint and prettier on the UI; clippy on Rust. `make lint` must pass at the end of every milestone.
- **Commits:** I commit at the end of each milestone, with conventional messages, on a `main` branch I create with `git init`. Approving this plan approves that.
- **Docs:** ADRs for each significant decision (001 shell, 002 storage, 003 providers, 004 Python 3.12 + model-worker isolation, 005 network modes and egress, 006 design system). `PROGRESS.md` is updated at the end of each milestone.
- Library APIs are checked against current docs through Context7 while implementing.

## 11. Milestones (each ends with its exit check passing, then a commit)
| M | Content | Exit check |
|---|---|---|
| **M0** Scaffold | Ask before installing `rustup`. Then `git init`; repo layout; Makefile; spec copied to `docs/PRODUCT_SPEC.md`; this design copied to `docs/superpowers/specs/2026-12-02-quantora-phase1-design.md`; ADRs; MODEL_LIFECYCLE.md; dependency pins; **break M1–M7 into bite-sized TDD tasks** in `docs/superpowers/plans/` | `make setup && make lint` passes on the empty skeleton; `pnpm tauri dev` opens a blank window |
| **M1** Engine core | Paths, config, JSON logging with redaction, auth + Host check, `/health`, SQLite and DuckDB with migrations and backups, settings API | Tests: auth rejection, Host rejection, migration and backup, redaction |
| **M2** Resources and tasks | HardwareDetector, SystemMonitor, pressure state machine, profiles, leases (including over-budget failure and disclosure), TaskQueue (all states, pause/resume/cancel, persistence, interrupted), WS events | Tests with a fake pressure source cover every transition; a leaked lease fails the test |
| **M3** Data layer | Schema with source-keyed datasets, staging merge, coverage with a primary source, validators, XNYS calendar plus fixed extended-hours windows and session tags, split-adjusted read (prices and volume), RTH 1h/4h derivation from 30m, symbol universe, import (preview, validate, commit), export | Property test: merging twice is identical to merging once; an import never changes a provider dataset; quality fixture (gap, zero volume, bad OHLC, holiday, early close) is flagged correctly; derived volume equals the sum of its 30m bars; a 1M-row import stays within the Economy memory budget (phys_footprint) |
| **M4** Network and providers | EgressGateway with the host allowlist, network modes, rate limiters, retries; Binance and Alpaca adapters (data and trading hosts, key ID plus secret); unfinished-bar rule; overlap and revisions; sync task | Fixture tests pass; offline mode blocks everything (and the audit shows 0 requests); **live checks: Alpaca `feed=sip` daily volume matches a published consolidated figure (otherwise relabel and report); the corporate-actions endpoint shape; whether 1D bars include extended hours** |
| **M5** Shell | Single instance, spawn and READY handshake, Keychain, shutdown sequence, crash restart, native window, generated TS client, shell layout with status bar | `cargo test` (handshake, process-group kill); killing the app leaves no engine process; a second launch focuses the existing window |
| **M5b** Design gate | Tokens, Plex scale, **clickable mockup** of the Asset workspace and System monitor on real bars, in both themes | **You approve** it in the browser pane before M6 |
| **M6** Screens | Onboarding, Asset workspace (worker, lazy loading, primitives, Evidence drawer), Watchlists, Data (wizard, export, coverage, issues), System monitor, Settings, Dashboard, ⌘K, empty and error states | vitest for transforms and stores; every screen can be reached by keyboard only |
| **M7** Verification | Run §12 in full; calibrate pressure thresholds and profile budgets from measurements; HARDWARE.md, KNOWN_LIMITATIONS.md, PROGRESS.md | Every row of the §13 traceability table is ticked with evidence |

## 12. Verification and hardware testing
1. `make test` passes: pytest, vitest and cargo test. `make lint` is clean, and the generated types are fresh.
2. **End to end:** onboarding in Sync mode; add AAPL and SPY (Alpaca) and BTCUSDT (Binance); sync 1D, 1h and 1m; charts render, scrolling back loads older bars, and the Evidence drawer shows source, volume scope and issues.
3. **Offline:** switch to Offline and restart. Charts, watchlists, search, import and export all work. The egress audit shows 0 requests, and sync is refused with a hint.
4. **Memory:** sync about 5 years of BTCUSDT 1m bars (about 2.6M rows, about 2,600 calls) on Economy. Peak engine **phys_footprint** must be ≤ 2.5 GB and DuckDB ≤ 1 GB. Measured with `engine/bench/` (records the machine, macOS version, profile and commit), and the result goes into HARDWARE.md.
5. **Pressure:**
   - The fake source drives every state.
   - **Real pressure** comes from two sources: macOS's `memory_pressure` tool, and a ballast script that holds incompressible random bytes and **re-touches every page each second** so macOS can't quietly swap it out.
   - Under that pressure, background work slows and then holds, a banner appears, and the task notes disclose it.
   - Once the pressure is released, work resumes on its own, and **the app returns to Normal** (checking that the rate-based triggers don't stick).
6. **Approximating 16 GB:** on this Mac, run checks 2–5 on **Economy with 2 GB of re-touched ballast held** (18 − 2 = 16). HARDWARE.md labels these results "approximated", and records 16 GB and 24 GB physical tests as pending.
7. **Data integrity:**
   - Quality fixtures are flagged correctly.
   - The unfinished candle is never stored.
   - A revised bar is updated and logged.
   - Re-syncing the same range creates no duplicates.
   - **Importing a file over an already-synced AAPL range leaves the Alpaca dataset unchanged**, and both datasets can be selected.
   - Derived 1h volume equals the sum of its 30m bars.
   - Split adjustment scales prices and volume correctly.
8. **Persistence and recovery:**
   - After quit and relaunch, data, watchlists, settings and the pane layout are all still there.
   - Killing the engine mid-sync triggers an automatic restart and marks the task `interrupted`; resuming it completes it with no gaps.
   - An injected migration failure leaves the database untouched, the backup exists, and the error screen appears.
9. **UI smoothness:** run on a `pnpm tauri build --debug` build. A Safari Web Inspector trace (Tauri's WebKit) while panning and zooming 20k bars and switching timeframes and symbols shows about 60 fps and no task over 50 ms. The shell is visible ≤ 1 s after launch and the first chart is interactive ≤ 3 s. Screenshots of both themes match the approved mockup.
10. **Security:** run on the same build.
    - No secrets in logs, `ps`, env vars or the data folder (checked with grep).
    - The engine rejects requests with no token or the wrong Host.
    - The CSP blocks remote origins.
    - **Offline mode is checked at the OS level:** `nettop -P -L 0` and `lsof -i -P` on the app, engine and WebKit processes show no connections other than to 127.0.0.1. This also catches traffic that bypasses the gateway.

## 13. Spec traceability (Phase 1 deliverables and completion criteria → where they're covered)
| Spec item | Covered by |
|---|---|
| Desktop shell, navigation | §1, §7; M5–M6 |
| Local database | §5 Storage; M1, M3 |
| Settings | §7 Settings, §6; M1, M6 |
| Asset management, watchlists | §5 instruments and symbol universe, §7; M3, M6 |
| Historical import, provider integration, sync | §5 Providers, sync and import; M3–M4 |
| Candlestick and volume charts that work offline | §7 Asset workspace; check 3 |
| Secure credential storage | §2 Secrets; check 10 |
| Offline functionality | §2 Network modes; check 3 |
| Hardware detection (including unified memory and an Apple Silicon check) | §3 HardwareDetector; M2 |
| Resource Manager, configurable profiles | §3; M2, M6 Settings |
| Background task queue | §4; M2 |
| Memory-pressure monitoring | §3 SystemMonitor and state machine; check 5 |
| Database memory configuration | §3 Profiles; check 4 |
| System monitor UI | §7 System monitor; M6 |
| Data persists between sessions | check 8 |
| Missing or invalid data handled transparently | §5 Integrity; Evidence drawer; check 7 |
| Large operations don't load everything into memory | §1 (16 GB strategy), §5 streaming; check 4 |
| UI stays responsive during background work | §4, §7 smoothness; checks 5 and 9 |
| No cloud backend | §1; check 10 |
| §20: architecture, the 16 GB approach, modules, technology choices, licences, data model, interfaces, resource design, model lifecycle, phased plan, testing strategy, risks | §1, §1, §1, §9, §9, §5, §6 and §8, §3, §8, §11 and §15, §12, §14 |

## 14. Risks and assumptions
- **Alpaca volume:** consolidated SIP volume on the free plan is unconfirmed until M4. If the check fails, the data is labelled `single_venue`, I report it, and we choose between paying for data and accepting the limitation.
- **Alpaca corporate actions:** the corporate-actions API shape is verified in M4. If it's missing on the free plan, Phase 1 shows raw prices only and says so.
- **Binance:** reachable today. Ships with an automatic fallback between hosts. A Coinbase adapter gets built only if Binance becomes unreachable.
- **Dependency conflict:** `exchange_calendars` may require a pandas version that conflicts with Kronos's pin. That's harmless, because Kronos runs in its own worker environment (§8).
- **Unverified hardware:** 16 GB and 24 GB results are approximated or reasoned through until tested on real machines. Thresholds are starting values that get calibrated in M7.
- **Developer build only:** Phase 1 has no signing, packaging or auto-start. The Keychain prompt may reappear after rebuilds.
- **WebKit performance:** Lightweight Charts runs on canvas, and the 60 fps target is checked in M7. If it's missed, the window cap is lowered (20k → 10k bars) before any deeper change.

## 15. Later phases (summary; each gets its own design → plan cycle)
- **Phase 2:** analysis engines (indicators, volume, statistics, multi-timeframe, patterns, regime, scanner) built on the AnalysisEngine seam, with incremental calculation and caching.
- **Phase 3:** Kronos-base in a model worker (CPU reference first, then MPS), the ModelScheduler, Forecast Lab, baselines, and one alternative model.
- **Phase 4:** OpenAI integration with routing, the Research Manager and agents, the validator, reports, and the Cost Manager.
- **Phases 5–8:** fundamentals and sentiment; advanced intelligence; model evaluation and feedback; hardening, packaging, backup, and hardware certification.
