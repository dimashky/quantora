# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## What this is

Quantora is a private, local-first macOS research terminal for Apple Silicon. It is for research, education and simulation only: no trading, no telemetry, no cloud backend. It must run well on a 16 GB Mac.

- `docs/PRODUCT_SPEC.md` is the product spec.
- `docs/superpowers/specs/2026-12-02-quantora-phase1-design.md` is the binding Phase 1 design. When the plan and the design disagree, the design wins.
- `docs/superpowers/plans/` holds the implementation plans. Each plan's **Global Constraints** section is binding.
- `docs/superpowers/rulings/` records the decisions made while executing plans, and the items deferred for later.

**Status:**
- **Done:** Phase 1. The engine (Python, `engine/`), the Tauri 2 shell and React UI (`app/`, Plan B), and Plan C (the Steady-family restyle and M7 verification, branch `feat/phase1-m7`). Phase 3A through 3E are on local main (`4360c89`).
- **Done on its branch, pending the owner's merge:** Phase 3F, the closing forecast benchmark and docs (`feat/phase3f-close`). Owner checks are in `docs/VERIFICATION.md`.
- **Done on its branches, pending the owner's merge:** Phase 4A to 4F (`feat/phase4a-llm-platform` to `feat/phase4f-close`, stacked): LLM platform, research pipeline, Research UI. ChatGPT sign-in (4E) is an opt-in second backend.
- **Done on its branches, pending the owner's merge:** Phase 4G, the chart assistant (`feat/phase4g-*`, stacked on the Phase 4 branches).
- **Pending:** owner-run M7 checks (offline relaunch, Safari Timelines, VoiceOver, app-side eye checks) and the Phase 3 owner checks, listed in `docs/VERIFICATION.md`.
- `docs/PROGRESS.md` tracks milestones.

## Commands

Run these from the repo root. The engine uses uv, with Python pinned to `>=3.12,<3.13`.

```bash
make setup    # uv sync --frozen (the only install path; everything is pinned in engine/uv.lock)
make lint     # ruff check + ruff format --check + mypy --strict on quantora_engine
make test     # pytest, excluding live tests (~45 s)
```

**Single tests.** Run them from `engine/`:

```bash
uv run pytest tests/data/test_sync.py -q
uv run pytest tests/data/test_sync.py::test_sync_full_then_incremental -q
uv run pytest -k "gateway and offline" -q
```

**Test markers:**
- `live` hits real provider APIs. It is excluded by default through `addopts`; run it with `uv run pytest -m live -q`.
- `slow` tests still run under `make test`.
- The Alpaca live tests assert on `tests/live/alpaca_live_results.json`. That file is produced by `tests/live/alpaca_live_check.py`, which the **user** runs in their own terminal; it prompts for the key with getpass.
- **Never** ask for, read or handle the user's Alpaca key yourself.

**Memory benchmark.** `make bench` is still a placeholder; run the benchmark directly:

```bash
cd engine && uv run python bench/memory_sync.py --profile economy --symbol BTCUSDT --tf 1m --years 5
```

It makes real network calls and takes about 11 minutes. Always run it against a tmp data dir.

**Environment.** `QUANTORA_DATA_DIR` overrides the data folder (default `~/Library/Application Support/Quantora/`). The test fixtures always point it at a tmp dir. Never run anything against the user's real data folder.

## Engine architecture (`engine/quantora_engine/`)

### Process model

The Tauri shell (Plan B) spawns `engine/.venv/bin/python -m quantora_engine` and talks to it over **stdin JSON lines**, handled in `core/control.py`:
- First the shell sends `init{token, secrets}`.
- After that it can send `secret.update` and `shutdown`.
- EOF on stdin means the shell is gone, so the engine shuts down.

On startup, the engine binds `127.0.0.1:0` and prints one line to stdout: `READY port=N`. After that, stdout carries only `SECRET {json}` lines: a changed ChatGPT token handed to the shell for the Keychain (`chatgpt.*` names only). Nothing else. Logs go to JSON files under `<data>/logs/`, redacted.

All HTTP routes require `Authorization: Bearer <token>` and a `Host` of `127.0.0.1:<port>`. The loopback WebSockets `/events` and `/live-candle` carry the token in `Sec-WebSocket-Protocol` (`quantora.v1, token.<t>`).

Middleware order in `api/app.py` matters (outermost first): Host check → CORS → InternalError (any exception becomes a 500 `engine.internal` in the error shape) → Token.

### `context.py` (`EngineContext`)

This is the composition root, and where cross-cutting changes start. It owns:
- the stores, settings cache, resource manager and pressure machine;
- the system monitor, task queue, event bus, egress gateway and providers.

It registers the task handlers (`import_file`, `export_bars`, `sync_bars`, `refresh_symbol_universe`).

Some state has exactly **one** path that changes it. Reuse these rather than writing settings directly:
- `update_settings(patch)`: the audited settings write.
- `apply_profile(name)`: profile changes.
- `set_network_mode(mode)`: network-mode changes. Call it on the event loop only.

`stop()` has to fit the shell's shutdown budget: the engine must be gone in ≤4 s, because the shell sends SIGTERM at 5 s and SIGKILL at 7 s. For that reason:
- the queue's shutdown interrupts running DuckDB cursors;
- `checkpoint`/`close` use bounded lock waits;
- `__main__` exits with `os._exit` after the databases are closed.

### Two databases

- **`store/duckdb.py` `MarketDB` (`market.duckdb`).** Holds market data: instruments, bars, coverage, data_issues, corporate_actions and symbol_universe.
  - Writes are single-lane: `db.write(fn)` holds `_write_lock`. Reads use `with db.cursor() as cur`, one per thread.
  - Profile memory and thread limits are applied only between queries.
  - Extension autoinstall and autoload are off, so DuckDB can never reach the network on its own.
- **`store/sqlite.py` `AppDB` (`app.sqlite`, WAL).** Holds app state: settings, watchlists, tasks and audit_log.
- **Migrations** are ordered `.sql` files in `store/migrations/{app,market}/`, applied by `store/migrate.py`. A pre-migration `*.pre-vN.bak` backup is taken first. Add a new numbered file; never edit an applied one.

### Bars are source-keyed datasets

The logical key is `(instrument_id, timeframe, source, ts)`, and the bars table has no primary key.
- **Writes.** `data/bars.merge_bars` does an idempotent staged merge in one transaction. Changed OHLCV values are returned as `revised_ts` and logged as `revised` issues.
- **Sources** look like `alpaca`, `binance`, `import:<filename>` or `derived:<primary>-30m`. Sources never overwrite each other.
- **Reads always name one source.** The default is the dataset's `is_primary` row in `coverage`.
- **Evidence kind** is computed, never stored: a `derived:` source is "calculated"; anything else is "observed".
- **Timestamps.**
  - Stored as UTC `TIMESTAMPTZ`; every API boundary uses **epoch milliseconds** (int64).
  - `ts` is the bar's **open** time.
  - Equity daily, weekly and monthly bars are keyed to 00:00 America/New_York of the session date. Crypto daily bars are keyed to 00:00 UTC.
- **Prices are stored raw.** `read_bars(adjust="split")` applies split factors at read time: prices are divided and volume multiplied.
- **Equity 1h/4h bars are never fetched.** `data/derive.derive_rth` builds them from 30m regular-session bars into `derived:<primary>-30m`, emitting only complete buckets. Derived bars inherit their 30m inputs' quality issues.
- **Quality.**
  - `data/quality.validate_bars` flags gap, zero/missing volume, OHLC-invalid, duplicate and outlier bars into `data_issues`.
  - **Bad data is flagged, never fixed or dropped.** The only bars excluded are unfinished ones, using `providers/base.final_cutoff` and the provider's delay.
- **Calendar.**
  - `data/calendar.SessionCalendar` wraps XNYS from `exchange_calendars`.
  - Extended hours use pre-market 04:00–09:30 ET and post-market from the regular close to 20:00 ET. Since December 6, 2026, overnight runs from 21:00 on the previous evening to 04:00 ET for each trading date, and post-market ends at 17:00 ET on early-close days.
  - `get()` can block for about 1 s while it builds. **Never call calendar, validation, merge or derive work on the event loop**; use `asyncio.to_thread`.

### Network

`net/gateway.EgressGateway` is the **only** path to the internet.
- `tests/test_no_raw_http.py` fails if anything outside `net/` imports httpx, requests, aiohttp or urllib.request.
- The network modes are `offline` (the default; it sends nothing), `sync` and `hybrid` (the same as sync in Phase 1).
- REST egress uses an exact HTTPS host allowlist. The stock preview uses the fixed Alpaca IEX and delayed SIP WSS endpoints through the same gateway. Both paths refuse redirects and disable proxy environment variables.
- **Audit.** Every attempt is audited with kind `egress`. Refusals are audited with kind `egress_blocked`. Query values and headers are never logged.
- **Retries and rate limits.** Retries and Retry-After are handled in the gateway. Adapters rate-limit with `net/ratelimit` (`TokenBucket`, `WeightTracker`), and their waits go through `gateway.sleep()` so that switching to offline aborts them.

### Providers

`data/providers/base.py` defines the `Provider` protocol, `BarPage`, `Capabilities`, `CorporateAction`, `TF_MS`, `final_cutoff` and `bar_end_ms` (month-aware).
- **`binance.py`:**
  - Uses public klines, with a fallback host.
  - Volume is single-venue: base asset in `volume`, quote asset in `turnover`.
- **`alpaca.py`:**
  - Uses SIP bars, verified consolidated.
  - Excludes the last 15 minutes.
  - 1Day bars **include** extended-hours volume.
  - Fetches splits from `/v1/corporate-actions`.
  - Credentials come from the in-memory `core/secrets.SecretStore` under the names `alpaca.key_id`, `alpaca.secret_key` and `alpaca.key_type`.

### Tasks and resources

- **`tasks/queue.TaskQueue`.** Tasks are persisted in SQLite and run under three priorities: interactive > background > maintenance.
  - **States:** queued, waiting_resources, running, paused, awaiting_confirmation, completed, failed, cancelled, interrupted.
  - **Handlers** get a `TaskContext` with:
    - `lease` (use `lease.batch_rows` as the page size);
    - `checkpoint(state)`, which persists resume state and honours pause and pressure holds;
    - `progress`, `note` and `wait_for_confirmation`.
  - **Exits.** Raise `TaskInterrupted` for a resumable stop (offline mode, network loss). After a restart, `recover()` turns running tasks into `interrupted`.
- **`resources/`.**
  - Profiles: economy, balanced and performance.
  - Pressure: `PressureMachine` drives normal, elevated and critical states from swap, compressed memory and pageout deltas.
  - Leases: `ResourceManager.lease(ResourceEstimate(...))`. Every heavy job runs under a lease.
  - Memory is measured as `phys_footprint` (`hardware/footprint.py`), never RSS.
- **`data/sync.py`.** Incremental, resumable sync. It holds one page in memory at a time and starts from the coverage end minus an overlap window. It publishes `data.updated {instrument_id, tf, source, start_ts, end_ts}` on the event bus.

### Errors and events

- **Errors.** User-facing errors are `core/errors.EngineError(code, message, hint)` subclasses. The API returns `{"code", "message", "hint"}`, with messages in plain language.
- **Events.** The `api/events.EventBus` carries `task.state`, `task.progress`, `system.metrics`, `system.pressure`, `data.updated` and `engine.notice`. `EventBus.publish` must be called on the event loop thread.

## AI layer (Phase 4)

- `llm/` is the only place that imports LangChain or openai (lazily). Calls go through `LlmClient.call`: route, size cap, cache, reserve, call, settle, audit. LLM hosts are reachable only in Hybrid mode.
- `cost/` holds the caps. Spend is micro-dollars in the `llm_calls` ledger. A call over any cap is refused, never sent.
- `research/` is a fixed pipeline (`task.py`). Tools are a fixed registry; the model never runs code. Every claim cites evidence ids; the validator removes the rest. A local template report is the fallback.
- `assistant/` is the Asset-view chat (ADR 010). One strict `AssistantTurn` per call; actions are proposals the engine validates (`assistant/actions.py`) and the app re-validates. Drawings live in `chart_drawings`. A forecast is never started without the owner's click.

## Conventions

- **Secrets** never go to disk, env vars, argv, logs, the audit log or exception text. Audit secret changes by name only.
- **Tests** use real DuckDB and SQLite in tmp dirs, and `respx` for HTTP; nothing touches the network.
  - The fixtures `ctx`, `client`, `auth`, `paths` and `engine_log` are in `tests/conftest.py`.
  - An autouse fixture fails any test that leaks a resource lease.
- **Output** from `make lint test` must be pristine, with no warnings.
- **Commits.**
  - Use conventional messages (`feat(engine): …`, `fix(engine): …`).
  - A commit must not mention co-work with AI or Claude. No `Co-Authored-By` trailer, no "Generated with Claude" line, and no other attribution to an assistant, in the message or the body. This overrides any plan that asks for a co-author trailer.
  - The plans are executed task by task (TDD, then review). See the plan file before starting plan work.
- **Known limitations** go in `docs/KNOWN_LIMITATIONS.md`. Data semantics, such as units, sessions and provider findings, go in `docs/DATA.md`.
