# Quantora Phase 1: Engine Foundation Implementation Plan (M0–M4)

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Build the local Python engine for Quantora Phase 1: storage, resource management, tasks, network gateway, data providers, sync, import and export, all served over an authenticated localhost API.

**Architecture:** A single Python 3.12 process (FastAPI + uvicorn on 127.0.0.1) owns `market.duckdb` and `app.sqlite`. Every heavy job runs as a task under a ResourceManager lease, and every outbound request goes through the EgressGateway. Tauri (Plan B) starts the engine and talks to it over stdin/stdout.

**Tech Stack:** Python 3.12 (uv), FastAPI, uvicorn, pydantic v2, duckdb, pyarrow, httpx, psutil, exchange_calendars. Tests use pytest, pytest-asyncio, respx and hypothesis. Lint uses ruff and `mypy --strict`.

**Spec:** `docs/superpowers/specs/2026-12-02-quantora-phase1-design.md` (the design, §-numbers below refer to it). The product spec is `docs/PRODUCT_SPEC.md`.

**Follow-on plans:** Plan B covers the Tauri shell and UI (M5, M5b, M6), and Plan C covers verification (M7). Each is written when the work before it is done, because B builds on the engine API and C on the finished app.

## Global Constraints
- Python `>=3.12,<3.13`. Every dependency is pinned in `uv.lock`, and `uv sync --frozen` is the only install path.
- All engine code goes under `engine/quantora_engine/`, and tests under `engine/tests/`.
- Only `quantora_engine/net/` may import `httpx`, `requests`, `urllib.request`, `aiohttp` or `socket.create_connection` (enforced by a test).
- Timestamps are stored as UTC `TIMESTAMPTZ`, and the API exchanges epoch **milliseconds** as int64.
- Logs go to files in `<data>/logs/` as JSON lines, never to stdout. stdout carries only the `READY port=N` line.
- Secrets never touch disk, env vars, argv or logs.
- Errors that reach the API use the shape `{"code": str, "message": str, "hint": str | None}` in plain, user-facing language.
- Bad data is flagged in `data_issues` and never silently changed.
- Data folder: `~/Library/Application Support/Quantora/`, overridable with env `QUANTORA_DATA_DIR`, which **tests always set to a tmp dir**.
- Profile values (design §3):

  | Profile | DuckDB memory / threads | Engine budget | batch_rows | Background concurrency | Headroom |
  |---|---|---|---|---|---|
  | economy | 1024 MB / 2 | 2560 MB | 50_000 | 1 | 5120 MB |
  | balanced | 2048 MB / 4 | 3072 MB | 100_000 | 2 | 5632 MB |
  | performance | 3072 MB / 6 | 4096 MB | 250_000 | 3 | 7680 MB |

- Pressure thresholds (design §3):
  - **Elevated:** level ≥ 2 AND (swap Δ60s ≥ 256 MB OR compressed Δ60s ≥ 512 MB OR pageouts ≥ 500/s), for 3 samples.
  - **Critical:** level == 4 for 2 samples, OR swap Δ60s ≥ 1024 MB, OR pageouts ≥ 2000/s for 5 consecutive samples.
  - **Exit** from either state after 8 calm samples. Sample period is 2 s.
- Egress allowlist: `data.alpaca.markets`, `paper-api.alpaca.markets`, `api.alpaca.markets`, `data-api.binance.vision`, `api.binance.com`.
- Extended-hours windows are America/New_York: pre 04:00–09:30, post 16:00–20:00 (on early-close days, post runs from the close to 20:00).

## Review Focus
1. **Re-syncing after a network drop mid-page** must leave no duplicates and no holes. Test in Task 21: a sync interrupted after page 2 and then resumed equals an uninterrupted sync.
2. **CSV with a different timezone or column order** (for example European exports with `;` and local time) must be converted to UTC correctly, or rejected with a clear error. Test in Task 17: a semicolon-separated CSV in Europe/Berlin gives the expected UTC timestamps, and an unknown timestamp column gives `import.unmapped_column`.
3. **A DST transition day** must not produce false gaps or wrong session tags. Test in Task 13: on 2024-03-11 and 2024-11-04, 1m bars from 09:30 ET are tagged `regular` and no gap is flagged.
4. **Switching to offline while a sync is running** must cancel it promptly with a clear status, not leave it hanging. Test in Task 21: switching the mode mid-sync puts the task in `interrupted` within one page, with the note "Stopped: offline mode".
5. **A provider returning an empty page or an unchanged last bar forever** must not loop. Test in Task 19: a fixture where the provider repeats its final page ends the sync after one repeat.

---

## File structure
```
Makefile                              setup/test/lint/typegen/bench targets (PATH includes /opt/homebrew/opt/rustup/bin)
.gitignore
engine/pyproject.toml                 deps, ruff, mypy, pytest config, console script quantora-engine
engine/quantora_engine/
  __main__.py                         entry: read init line, bind socket, run uvicorn, print READY
  core/paths.py                       DataPaths
  core/errors.py                      EngineError + subclasses
  core/logging.py                     JSON file logging + RedactingFilter
  core/secrets.py                     SecretStore (in-memory)
  core/control.py                     stdin control channel (init, secret.update, shutdown)
  store/sqlite.py                     AppDB (migrations, backups)
  store/duckdb.py                     MarketDB (connection, cursors, writer lane, limits)
  store/migrations/app/001_init.sql
  store/migrations/market/001_init.sql
  hardware/detector.py                HardwareInfo, detect_hardware()
  hardware/footprint.py               phys_footprint(pid)
  hardware/probes.py                  read_pressure_level(), read_vm_stat(), read_swap(), read_gpu_util()
  hardware/monitor.py                 MetricsSample, SystemMonitor
  resources/profiles.py               Profile, PROFILES, suggest_profile()
  resources/pressure.py               PressureState, PressureMachine
  resources/manager.py                ResourceEstimate, Lease, ResourceManager
  tasks/model.py                      TaskState, TaskRecord, CancelToken, TaskContext
  tasks/queue.py                      TaskQueue
  net/gateway.py                      NetworkMode, EgressGateway
  net/ratelimit.py                    TokenBucket, WeightTracker
  data/instruments.py                 InstrumentRepo
  data/calendar.py                    SessionCalendar
  data/bars.py                        merge_bars(), read_bars()
  data/quality.py                     validate_bars() -> list[Issue]
  data/derive.py                      derive_rth(tf)
  data/coverage.py                    CoverageRepo
  data/symbols.py                     SymbolUniverse
  data/importer.py                    preview_import(), commit_import()
  data/exporter.py                    export_bars()
  data/providers/base.py              Provider protocol, Capabilities, BarPage
  data/providers/binance.py
  data/providers/alpaca.py
  data/sync.py                        run_sync()
  api/app.py                          create_app(ctx) -> FastAPI
  api/security.py                     token + Host middleware
  api/events.py                       EventBus, WS endpoint
  api/routes/{system,settings,instruments,bars,watchlists,jobs,tasks,audit}.py
  context.py                          EngineContext (wires everything; one instance per process)
engine/tests/...                      mirrors the package; fixtures/ holds recorded provider JSON
engine/bench/memory_sync.py
docs/ ARCHITECTURE.md adr/00{1..6}-*.md MODEL_LIFECYCLE.md DEPENDENCIES.md SECURITY.md DATA.md HARDWARE.md RESOURCE_MANAGEMENT.md KNOWN_LIMITATIONS.md PROGRESS.md
```

---

## M0: Scaffold

### Task 1: Repo skeleton, toolchain and docs

**Files:**
- Create: `Makefile`, `.gitignore`, `engine/pyproject.toml`, `engine/quantora_engine/__init__.py` (`__version__ = "0.1.0"`)
- Create: `engine/tests/test_smoke.py`
- Create the docs listed in the file structure. `MODEL_LIFECYCLE.md` holds design §8. Each ADR records context, decision, consequences and alternatives, for: 001 Tauri shell, 002 DuckDB + SQLite, 003 Alpaca + Binance, 004 Python 3.12 + model-worker isolation, 005 network modes and egress, 006 design system. `DEPENDENCIES.md` lists design §9 with the pinned versions. `PROGRESS.md` starts with an M0 entry.

**Interfaces:** Produces `make setup | test | lint | typegen | bench`.

- [ ] **Step 1:** Write `engine/tests/test_smoke.py`: `def test_version(): from quantora_engine import __version__; assert __version__ == "0.1.0"`.
- [ ] **Step 2:** `pyproject.toml`:
  - `requires-python = ">=3.12,<3.13"`.
  - Runtime deps: fastapi, uvicorn, pydantic, duckdb, pyarrow, httpx, psutil, exchange_calendars.
  - Dev group: pytest, pytest-asyncio (`asyncio_mode = "auto"`), respx, hypothesis, ruff, mypy.
  - Script: `quantora-engine = "quantora_engine.__main__:main"`.
  - Pytest marker `live` (deselected by default with `-m "not live"`).
  - mypy `strict = true`.
  - Before pinning, look up the current version of each package (Context7 or PyPI).
- [ ] **Step 3:** Run `cd engine && uv python pin 3.12 && uv lock && uv sync --frozen && uv run pytest -q`. Expected: `1 passed`.
- [ ] **Step 4:** Makefile:
  - `export PATH := /opt/homebrew/opt/rustup/bin:$(HOME)/.cargo/bin:$(PATH)`.
  - `setup` runs `uv sync --frozen` in engine (it gains `pnpm install` in Plan B).
  - `test` runs `uv run pytest -q -m "not live"`.
  - `lint` runs `uv run ruff check . && uv run ruff format --check . && uv run mypy quantora_engine`.
- [ ] **Step 5:** Run `make lint test`. Expected: both pass.
- [ ] **Step 6:** Commit: `chore: scaffold repo, engine package, docs and ADRs`.

---

## M1: Engine core

### Task 2: Paths, errors, JSON logging with redaction

**Files:** Create `core/paths.py`, `core/errors.py`, `core/logging.py`. Test: `tests/core/test_paths.py`, `tests/core/test_logging.py`.

**Interfaces (produces):**
- `DataPaths.from_env() -> DataPaths`. Fields: `root, market_db, app_db, tmp, logs, cache` (all `Path`). Calling `ensure()` creates the folders.
- `class EngineError(Exception)` with `code: str, message: str, hint: str | None, status: int = 400`. Subclasses:
  - `NotFound` (404)
  - `BlockedByNetworkMode` (code `network.blocked`, 409)
  - `OverBudget` (code `resources.over_budget`, 422)
  - `MigrationFailed` (code `store.migration_failed`, 500)
  - `ProviderError` (code `provider.*`, 502)
- `configure_logging(paths: DataPaths, level: str = "INFO") -> None`: rotating file, 10 × 10 MB, JSON lines.
- `RedactingFilter(secrets: Callable[[], Iterable[str]])`.

- [ ] **Step 1:** Tests:
  - `test_data_dir_env_override`: with `QUANTORA_DATA_DIR=tmp`, `from_env().market_db == tmp/"market.duckdb"`.
  - `test_redaction`: register the secret `"PKTEST123SECRET"`, log `f"key={s}"`, and assert the log file contains `"key=***"` but not the secret.
  - `test_no_stdout_logging`: with `capsys`, logging an info line leaves stdout empty.
- [ ] **Step 2:** Run `uv run pytest tests/core -q`. Expected: FAIL (ImportError).
- [ ] **Step 3:** Implement. The redaction filter replaces every current secret value of length ≥ 8 in `record.getMessage()` and in args.
- [ ] **Step 4:** Run `uv run pytest tests/core -q`. Expected: PASS.
- [ ] **Step 5:** Commit: `feat(engine): data paths, errors, redacting JSON logs`.

### Task 3: AppDB (SQLite) with migrations and backups

**Files:** Create `store/sqlite.py`, `store/migrations/app/001_init.sql`. Test: `tests/store/test_sqlite.py`.

`001_init.sql` creates:
- `schema_version(version INTEGER)`
- `settings(key TEXT PRIMARY KEY, value TEXT NOT NULL)` (values are JSON)
- `watchlists(id INTEGER PK, name TEXT UNIQUE NOT NULL, sort INTEGER NOT NULL)`
- `watchlist_items(watchlist_id, instrument_id INTEGER, sort INTEGER, PRIMARY KEY(watchlist_id, instrument_id))`
- `tasks(id TEXT PK, type TEXT, params TEXT, state TEXT, priority TEXT, progress REAL, notes TEXT, error TEXT, checkpoint TEXT, created_at, started_at, finished_at)`
- `audit_log(id INTEGER PK, ts TEXT, kind TEXT, action TEXT, target TEXT, detail TEXT)` with an index on `(kind, ts)`

**Interfaces (produces):**
- `AppDB.open(path: Path, migrations_dir: Path) -> AppDB`: WAL mode, applies pending migrations.
- `.conn` (sqlite3.Connection, `check_same_thread=False`, access guarded by an internal `threading.Lock`).
- `.execute(sql, params=()) -> list[sqlite3.Row]` and `.tx() -> ContextManager`.
- `.get_setting(key: str, default: T) -> T` and `.set_setting(key: str, value: object) -> None`.
- `.audit(kind: str, action: str, target: str = "", detail: dict | None = None) -> None`.
- `.prune_audit(days: int) -> int`.

- [ ] **Step 1:** Tests:
  - `test_migrates_fresh_db`: `schema_version == 1`.
  - `test_backup_before_migration`: create v1, add a fake `002_x.sql`, reopen, and assert `app.sqlite.pre-v2.bak` exists.
  - `test_failed_migration_leaves_db`: a `002` with invalid SQL raises `MigrationFailed`, the version stays 1, and the backup exists.
  - `test_settings_roundtrip`: a dict value round-trips unchanged.
  - `test_audit_prune`: rows older than 180 days are deleted and newer ones kept.
- [ ] **Step 2:** Run. Expected: FAIL.
- [ ] **Step 3:** Implement. Each migration runs in a transaction, and the backup is a file copy made after `PRAGMA wal_checkpoint(TRUNCATE)`.
- [ ] **Step 4:** Run. Expected: PASS.
- [ ] **Step 5:** Commit: `feat(engine): app sqlite store with migrations and backups`.

### Task 4: MarketDB (DuckDB) with schema, cursors, writer lane and limits

**Files:** Create `store/duckdb.py`, `store/migrations/market/001_init.sql`. Test: `tests/store/test_duckdb.py`.

`001_init.sql` holds the tables from design §5:
- `instruments` (id via sequence)
- `bars` (no PK; columns as in design §5 with `source` and `session`)
- `corporate_actions`
- `coverage` (unique on `(instrument_id, timeframe, source)`)
- `data_issues` (id via sequence)
- `symbol_universe`
- `schema_version`

**Interfaces (produces):**
- `MarketDB.open(path: Path, tmp_dir: Path, migrations_dir: Path) -> MarketDB`.
- `.cursor() -> duckdb.DuckDBPyConnection`: a new cursor per call, for use inside one thread.
- `.write(fn: Callable[[DuckDBPyConnection], T]) -> T`: runs `fn` inside a transaction under the single writer lock.
- `.apply_limits(memory_mb: int, threads: int) -> None`: `SET memory_limit`, `SET threads`, `SET temp_directory`. It waits until no query is in flight, tracked by an active-query counter that `cursor()` context managers increment.
- `.checkpoint() -> None` and `.close() -> None`.

- [ ] **Step 1:** Tests:
  - `test_schema_created`: all the tables exist.
  - `test_apply_limits`: `SELECT current_setting('memory_limit')` reports about 1.0 GiB after `apply_limits(1024, 2)`.
  - `test_writer_lane_serializes`: 4 threads each insert 1,000 rows through `.write`, and the count is 4,000 with no exception.
  - `test_limits_wait_for_running_query`: `apply_limits` called while a held cursor context is open doesn't return until it closes (use a `threading.Event`).
  - `test_backup_on_migration`: same as Task 3, for DuckDB.
- [ ] **Step 2–4:** Run (FAIL), implement, run (PASS).
- [ ] **Step 5:** Commit: `feat(engine): duckdb market store with writer lane and limits`.

### Task 5: Control channel, secrets, auth/Host middleware, `/health`, settings API, entry point

**Files:** Create `core/secrets.py`, `core/control.py`, `api/security.py`, `api/app.py`, `api/routes/system.py`, `api/routes/settings.py`, `context.py`, `__main__.py`. Test: `tests/api/test_security.py`, `tests/test_main.py`, `tests/api/test_settings.py`.

**Interfaces (produces):**
- `SecretStore`: `.set(name: str, value: str)`, `.get(name) -> str | None`, `.remove(name)`, `.values() -> list[str]`. Names: `alpaca.key_id`, `alpaca.secret_key`, `alpaca.key_type` (`paper|live`).
- Control messages are JSON lines:
  - `{"type":"init","token":str,"secrets":{name:value}}` (must be the first line)
  - `{"type":"secret.update","name":str,"value":str|null}`
  - `{"type":"shutdown"}`
  `ControlChannel(stream: TextIO, on_secret, on_shutdown)` with `.read_init() -> InitMessage` and `.run_forever()` (a thread; EOF calls `on_shutdown`).
- `EngineContext.create(paths, secrets) -> EngineContext` holds `paths, app_db, market_db, secrets, settings_cache`. Later tasks add `rm, monitor, queue, gateway, bus`.
- `create_app(ctx: EngineContext, token: str, port_getter: Callable[[], int]) -> FastAPI`. Every route except none (`/health` also needs the token) requires `Authorization: Bearer <token>`. The WS sub-protocol token is checked in Task 10. The middleware returns 403 unless `Host` equals `127.0.0.1:{port}`. CORS allows `tauri://localhost`, `http://tauri.localhost` and `http://localhost:1420`.
- Routes:
  - `GET /health` returns `{"status":"ok","version":...}`.
  - `GET /settings` returns `Settings`.
  - `PUT /settings` takes a partial `Settings`.
  - `Settings` (pydantic) fields and defaults: `theme="dark"`, `updown="green_red"`, `display_tz="exchange"`, `default_tf="1D"`, `sessions="regular"`, `profile_override=None`, `network_mode="offline"`, `audit_retention_days=180`, `refresh_on_launch=False`, `onboarded=False`.
- `__main__.main()` steps:
  1. Read the init line.
  2. Configure logging with redaction of `token` and the secrets.
  3. Bind `socket(AF_INET)` to `("127.0.0.1", 0)`.
  4. Create the context.
  5. Run `uvicorn.Server(Config(app, log_config=None, access_log=False)).serve(sockets=[sock])`, printing `READY port={port}` to stdout and flushing after startup.
  6. On shutdown: cancel tasks (once they exist), then `market_db.checkpoint()`, close everything, exit 0.

- [ ] **Step 1:** Tests:
  - `test_requires_token`: no header gives 401, a wrong token gives 401, the right one gives 200.
  - `test_rejects_foreign_host`: `Host: evil.com` gives 403.
  - `test_settings_defaults_and_put`: `network_mode=="offline"`; after a PUT of `{"theme":"daylight"}`, a GET returns it.
  - `test_main_handshake` (subprocess):
    1. Spawn `python -m quantora_engine` with stdin a pipe and a tmp `QUANTORA_DATA_DIR`.
    2. Write the init line, then read stdout with a 20 s timeout.
    3. Match `READY port=(\d+)`, and check `GET /health` with the token returns 200.
    4. Close stdin, and the process exits within 5 s with code 0.
- [ ] **Step 2–4:** Run (FAIL), implement, run (PASS).
- [ ] **Step 5:** Run `make lint test`. Expected: pass.
- [ ] **Step 6:** Commit: `feat(engine): control channel, auth, settings API, READY handshake`.

---

## M2: Resources and tasks

### Task 6: HardwareDetector and phys_footprint

**Files:** Create `hardware/detector.py`, `hardware/footprint.py`. Test: `tests/hardware/test_detector.py`.

**Interfaces (produces):**
- `HardwareInfo` (frozen dataclass) fields: `arm64: bool, chip: str, memsize_bytes: int, p_cores: int, e_cores: int, gpu_cores: int | None, macos: str, disk_free_bytes: int`.
- `detect_hardware(sysctl: Callable[[str], str] = _sysctl, profiler: Callable[[], dict] | None = _profiler) -> HardwareInfo`. The GPU lookup runs `system_profiler SPDisplaysDataType -json` with a 5 s timeout and returns None on failure.
- `class UnsupportedHardware(EngineError)` (code `hardware.unsupported`).
- `require_apple_silicon(info) -> None` raises when `not info.arm64`.
- `phys_footprint(pid: int) -> int | None`: via `ctypes` `proc_pid_rusage(pid, RUSAGE_INFO_V2)`, field `ri_phys_footprint`; None on error.

- [ ] **Step 1:** Tests:
  - `test_detect_with_fake_sysctl`: map `hw.optional.arm64→"1"`, `hw.memsize→"19327352832"`, `hw.perflevel0.physicalcpu→"6"`, `hw.perflevel1.physicalcpu→"6"`, `machdep.cpu.brand_string→"Apple M3 Pro"`; assert the fields.
  - `test_intel_refused`: `arm64="0"` makes `require_apple_silicon` raise with code `hardware.unsupported`.
  - `test_phys_footprint_self`: `0 < phys_footprint(os.getpid()) < 4 * 2**30`.
- [ ] **Step 2–4:** Run (FAIL), implement, run (PASS).
- [ ] **Step 5:** Commit: `feat(engine): hardware detection and phys_footprint`.

### Task 7: Probes and SystemMonitor

**Files:** Create `hardware/probes.py`, `hardware/monitor.py`. Test: `tests/hardware/test_probes.py`, `tests/hardware/test_monitor.py`. Fixture: `tests/fixtures/vm_stat.txt` (real output captured from this Mac).

**Interfaces (produces):**
- `parse_vm_stat(text: str) -> VmStat`. VmStat fields: `page_size, pages_compressed (compressor occupancy), pageouts, swapins, swapouts`.
- `read_pressure_level() -> int` (`sysctl -n kern.memorystatus_vm_pressure_level`).
- `parse_swapusage(text) -> int` (used bytes).
- `read_gpu_util() -> float | None`: parses `"Device Utilization %"=N` from `ioreg -r -d 1 -c IOAccelerator`.
- `MetricsSample` (dataclass): `t: float, level: int, swap_used: int, compressed_bytes: int, pageouts_total: int, cpu_pct: float, engine_footprint: int | None, app_footprint: int | None, top_processes: list[tuple[str, int]], gpu_pct: float | None, disk_free: int, data_dir_bytes: int | None`.
- `SystemMonitor(sample_fn: Callable[[], MetricsSample], period_s: float = 2.0)`:
  - `.start(loop)` and `.stop()`.
  - `.subscribe(cb: Callable[[MetricsSample], None])`.
  - `.latest`.
  - Disk and data-folder size are refreshed every 60 s inside `sample_fn`.
- `default_sample_fn(app_pid: int | None) -> Callable[[], MetricsSample]`.

- [ ] **Step 1:** Tests:
  - `test_parse_vm_stat` against the fixture: page_size 16384, and pageouts equal the fixture value.
  - `test_parse_swapusage("total = 2048.00M  used = 806.31M  free = 1241.69M  (encrypted)") == int(806.31*2**20)`.
  - `test_monitor_publishes`: a fake `sample_fn` with `period_s=0.01` makes a subscriber receive ≥ 3 samples within 0.2 s.
- [ ] **Step 2–4:** Run (FAIL), implement, run (PASS).
- [ ] **Step 5:** Commit: `feat(engine): system probes and monitor`.

### Task 8: Profiles and PressureMachine

**Files:** Create `resources/profiles.py`, `resources/pressure.py`. Test: `tests/resources/test_profiles.py`, `tests/resources/test_pressure.py`.

**Interfaces (produces):**
- `Profile` (frozen) fields: `name, duckdb_memory_mb, duckdb_threads, engine_budget_mb, batch_rows, bg_concurrency, headroom_mb`.
- `PROFILES: dict[str, Profile]` with exactly the Global Constraints values.
- `suggest_profile(memsize_bytes: int) -> str`: ≤ 16 GiB gives economy, < 24 GiB balanced, otherwise performance.
- `PressureState(Enum)`: `NORMAL, ELEVATED, CRITICAL`.
- `PressureMachine.update(s: MetricsSample) -> PressureState`. It keeps a 60 s window of samples to compute swap and compressed deltas, and the pageout rate between consecutive samples.

- [ ] **Step 1:** Tests:
  - `test_suggest`: 16 GiB gives economy, 18 GiB balanced, 24 GiB performance.
  - `test_level2_alone_stays_normal`: 50 samples at level 2 with flat swap stay NORMAL. (This is this Mac's everyday state.)
  - `test_elevated_after_3`: level 2 with swap growing 300 MB/60 s is ELEVATED only on the 3rd sample.
  - `test_critical_level4`: two level-4 samples give CRITICAL.
  - `test_hysteresis_exit`: from CRITICAL, 7 calm samples stay CRITICAL and the 8th gives NORMAL.
  - `test_pageout_burst_critical`: 5 samples at 2,500 pageouts/s give CRITICAL.
- [ ] **Step 2–4:** Run (FAIL), implement, run (PASS).
- [ ] **Step 5:** Commit: `feat(engine): profiles and pressure state machine`.

### Task 9: ResourceManager and leases

**Files:** Create `resources/manager.py`. Test: `tests/resources/test_manager.py`.

**Interfaces (produces):**
- `ResourceEstimate(memory_mb: int, kind: Literal["io","cpu","model"], priority: Literal["interactive","background","maintenance"])`.
- `Lease`:
  - Attributes: `id`, `estimate`, `batch_rows: int`.
  - Methods: `should_yield() -> bool` (true in CRITICAL for non-interactive leases), `async wait_resume()`.
  - `notes: list[str]` records "batches halved due to memory pressure" and "held for Ns due to memory pressure".
- `ResourceManager(profile: Profile, on_change: Callable[[], None] | None = None)`:
  - `.lease(est) -> AsyncContextManager[Lease]`.
  - `.set_profile(p)`.
  - `.on_pressure(state)`.
  - `.snapshot() -> dict` (used MB, active leases, state, profile).
- **Grant rules:**
  - `est.memory_mb > profile.engine_budget_mb` raises `OverBudget` with the message `"This job needs about {X:.1f} GB; {Profile} allows {Y:.1f} GB."` and the hint `"Choose a shorter date range or switch to a larger profile."`.
  - Otherwise the lease waits until `used + est ≤ budget` and the background-concurrency rule allows it: a cap of `profile.bg_concurrency` in NORMAL, 1 in ELEVATED, and 0 new non-interactive leases in CRITICAL.
  - Interactive leases ignore the concurrency caps but not the budget.
  - `batch_rows` is `profile.batch_rows`, halved in ELEVATED and CRITICAL.

- [ ] **Step 1:** Tests:
  - `test_over_budget_fails_fast`: economy with 3,000 MB raises `OverBudget`, and the message contains "2.5 GB".
  - `test_bg_concurrency`: economy, two background leases, the second waits until the first exits.
  - `test_elevated_halves_batches`: in ELEVATED, `batch_rows == 25_000` and `notes` contain "halved".
  - `test_critical_holds_new_bg`: in CRITICAL a new background lease isn't granted within 0.1 s, but is granted after `on_pressure(NORMAL)`.
  - `test_interactive_not_blocked_by_critical`.
  - `test_no_leak`: after every context exits, `snapshot()["used_mb"] == 0`. This check is also an autouse fixture in `tests/conftest.py` for every test that creates a manager.
- [ ] **Step 2–4:** Run (FAIL), implement with an `asyncio.Condition`, run (PASS).
- [ ] **Step 5:** Commit: `feat(engine): resource manager with pressure-aware leases`.

### Task 10: TaskQueue, EventBus, WS and the tasks API

**Files:** Create `tasks/model.py`, `tasks/queue.py`, `api/events.py`, `api/routes/tasks.py`; modify `context.py` and `api/app.py`. Test: `tests/tasks/test_queue.py`, `tests/api/test_events.py`.

**Interfaces (produces):**
- `TaskState` (str Enum): `queued, waiting_resources, running, paused, completed, failed, cancelled, interrupted`.
- `CancelToken`: `.cancel(reason: str)`, `.pause()`, `.cancelled: bool`, `.paused: bool`, `.reason: str | None`.
- `TaskContext`: `.lease: Lease`, `.token: CancelToken`, `async .checkpoint(state: dict) -> None` (persists the checkpoint; if paused, releases the lease and waits for resume, then re-leases; if cancelled, raises `TaskCancelled`), `.progress(frac: float, msg: str = "")` (throttled to 4/s), `.note(text)`.
- `TaskHandler = Callable[[TaskContext, dict], Awaitable[None]]`.
- `TaskQueue(app_db, rm, bus, handlers: dict[str, TaskHandler])` with:
  - `.submit(type: str, params: dict, priority: str, estimate: ResourceEstimate) -> str` (returns the id).
  - `.pause(id)`, `.resume(id)`, `.cancel(id)`, `.list() -> list[TaskRecord]`.
  - `.recover()`: on start, rows still `running` or `waiting_resources` become `interrupted`.
  - `.shutdown(timeout_s=5)`.
  - `resume` on an `interrupted` task re-submits it with the stored checkpoint, available as `params["_checkpoint"]`.
- `EventBus`: `.publish(type: str, payload: dict)` and `.subscribe() -> asyncio.Queue`. Events are coalesced per `(type, key)` within 250 ms for `task.progress` and `system.metrics`.
- WS `/events`: the client sends sub-protocol `quantora.v1, token.<token>`; the server accepts with `quantora.v1` and closes with 4401 if the token is wrong. Events go out as `{"type":..., "data":...}`.
- Tasks API: `GET /tasks` and `POST /tasks/{id}/pause|resume|cancel`.

- [ ] **Step 1:** Tests (with a dummy handler that loops 10 pages calling `checkpoint`):
  - `test_completes`: final state `completed`, progress 1.0.
  - `test_pause_releases_lease_then_resume_completes`: after pause, `rm.snapshot().used_mb == 0` and the state is `paused`; after resume it reaches `completed`, and every page ran exactly once (the handler counts pages).
  - `test_cancel`: state `cancelled` within one page.
  - `test_recover_marks_interrupted`: insert a `running` row and run `recover()`; the state becomes `interrupted`, and resuming continues from the stored checkpoint (page 6 → 10).
  - `test_failure_records_error`: a handler raising `ProviderError` gives state `failed`, with the error JSON holding its code.
  - `test_ws_requires_token`: the wrong sub-protocol closes with 4401, and the right one receives `task.state`.
- [ ] **Step 2–4:** Run (FAIL), implement, run (PASS).
- [ ] **Step 5:** Wire the monitor, pressure machine, RM and queue into `EngineContext` and the lifespan:
  - Monitor samples feed `PressureMachine`, which calls `rm.on_pressure`; every state change publishes `system.pressure`, and every sample publishes `system.metrics`.
  - The profile comes from `settings.profile_override` or `suggest_profile`, and changing it calls `rm.set_profile` and `market_db.apply_limits`.
  - Add `GET /system/hardware` and `GET /system/status`, which returns the latest sample, pressure, `rm.snapshot()` and the profile, plus `PUT /settings/profile`.
- [ ] **Step 6:** Run `make lint test`. Expected: pass.
- [ ] **Step 7:** Commit: `feat(engine): persistent task queue, event bus, websocket, system API`.

---

## M3: Data layer

### Task 11: InstrumentRepo, SymbolUniverse and instruments API

**Files:** Create `data/instruments.py`, `data/symbols.py`, `api/routes/instruments.py`. Test: `tests/data/test_instruments.py`.

**Interfaces (produces):**
- `Instrument` (pydantic) fields: `id, symbol, name, asset_class, exchange, provider, provider_symbol, currency, base_asset, quote_asset, tz, price_precision, status, added_at`.
- `InstrumentRepo(market_db)`: `.add(ref: SymbolRef) -> Instrument` (idempotent on `(provider, provider_symbol)`), `.get(id)`, `.list()`, `.delete(id)` (also deletes its bars, coverage and issues in one transaction; writes an audit entry).
- `SymbolRef` fields: `provider, provider_symbol, symbol, name, asset_class, exchange, currency, base_asset, quote_asset, tz, price_precision, status`.
- `SymbolUniverse(market_db)`: `.replace(provider: str, refs: Iterable[SymbolRef])` and `.search(q: str, limit=50) -> list[SymbolRef]`, which ranks an exact symbol match, then symbols starting with the query, then names containing it, case-insensitively.
- API: `GET /instruments`, `GET /instruments/search?q=`, `POST /instruments` (body `{provider, provider_symbol}`, must exist in the universe or gives 404 `instruments.unknown_symbol`), `DELETE /instruments/{id}`.

- [ ] **Step 1:** Tests:
  - `test_search_ranking`: given AAPL, AAPU and "Apple Hospitality", the query "aapl" returns AAPL first.
  - `test_add_idempotent`.
  - `test_delete_cascades`.
- [ ] **Step 2–4:** Run (FAIL), implement, run (PASS).
- [ ] **Step 5:** Commit: `feat(engine): instruments and offline symbol search`.

### Task 12: Bar merge and read (source-keyed, idempotent)

**Files:** Create `data/bars.py`, `data/coverage.py`. Test: `tests/data/test_bars.py`.

**Interfaces (produces):**
- `BAR_SCHEMA: pa.Schema` with `ts` timestamp(ms, UTC), open, high, low, close, volume (float64), turnover, vwap (float64, nullable), trade_count (int64, nullable) and session (string).
- `merge_bars(db: MarketDB, instrument_id: int, tf: str, source: str, page: pa.Table) -> MergeResult`. `MergeResult` fields: `inserted, updated, unchanged, revised_ts: list[int]`. Steps:
  1. Register the page as a view.
  2. Deduplicate within the batch on `ts`, keeping the last.
  3. `UPDATE` the rows whose OHLCV differ.
  4. Anti-join `INSERT` the new rows, ordered by `ts`.
  All of this happens inside `db.write`.
- `read_bars(db, instrument_id, tf, source, *, before: int | None = None, after: int | None = None, start: int | None = None, end: int | None = None, limit: int = 20000, sessions: Literal["regular","all"] = "all", adjust: Literal["raw","split"] = "raw") -> pa.Table`, ascending by ts. Exactly one of `before`, `after` or `(start, end)`, or none (meaning the latest); otherwise `ValueError`. `limit` is capped at 20,000.
- `CoverageRepo(db)`: `.upsert_from_bars(instrument_id, tf, source, *, volume_scope, turnover_kind, derived_from=None)` (recomputes start, end and count), `.get(instrument_id) -> list[Coverage]`, `.set_primary(instrument_id, tf, source)` (exactly one primary per `(instrument_id, tf)`; the first dataset becomes primary automatically), `.primary_source(instrument_id, tf) -> str | None`, `.mark_synced(..., error: str | None)`.

- [ ] **Step 1:** Tests:
  - `test_merge_idempotent` (hypothesis): for random pages P, `merge(P)` then `merge(P)` leaves the table equal to one merge, and the second call returns `inserted == 0, updated == 0`.
  - `test_in_batch_duplicate_keeps_last`.
  - `test_revision_detected`: re-merging a bar with a changed close reports `updated == 1` and puts its ts in `revised_ts`.
  - `test_sources_isolated`: merging `import:a.csv` over the same ts as `alpaca` leaves the alpaca rows byte-identical.
  - `test_read_windows`: with 100 bars, `before=ts[50], limit=10` returns `ts[40:50]`; `after=ts[50], limit=10` returns `ts[51:61]`; and passing both `before` and `after` raises.
  - `test_primary_unique`.
- [ ] **Step 2–4:** Run (FAIL), implement, run (PASS).
- [ ] **Step 5:** Commit: `feat(engine): source-keyed idempotent bar merge and windowed reads`.

### Task 13: SessionCalendar and session tagging

**Files:** Create `data/calendar.py`. Test: `tests/data/test_calendar.py`.

**Interfaces (produces):**
- `SessionCalendar.get() -> SessionCalendar`: built lazily on first use from XNYS with `start="2000-01-01"` and an end one year after today, then cached on the module. `warm_async()` builds it in a thread at engine start.
- `.session_of(ts_ms: int) -> Literal["regular","pre","post","closed"]`: regular comes from the XNYS open and close (including early closes), plus the fixed windows from Global Constraints.
- `.expected_bar_opens(tf: str, start_ms: int, end_ms: int, sessions: Literal["regular","all"]) -> np.ndarray` lists the expected bar open times for equity tf ∈ {1m,5m,15m,30m}, for gap detection.
- `.is_session_day(date) -> bool`.

- [ ] **Step 1:** Tests:
  - `test_regular_open`: 2024-07-01 13:30Z is `regular`.
  - `test_pre`: 2024-07-01 12:00Z is `pre`.
  - `test_early_close`: on 2024-07-03, 17:00Z (13:00 ET) is `post`.
  - `test_holiday_closed`: on 2024-07-04, 14:00Z is `closed`.
  - `test_dst_days`: on 2024-03-11 and 2024-11-04, 09:30 ET is `regular`, and `expected_bar_opens("30m", day)` gives 13 regular bars.
  - `test_pre_2000_import_not_crash`: `session_of` for 1999-12-31 returns `closed` and doesn't raise.
- [ ] **Step 2–4:** Run (FAIL), implement, run (PASS).
- [ ] **Step 5:** Commit: `feat(engine): XNYS session calendar with extended-hours windows`.

### Task 14: Quality validation

**Files:** Create `data/quality.py`. Test: `tests/data/test_quality.py`. Fixture: `tests/fixtures/quality_aapl_30m.csv`, covering 2024-07-01 to 07-05 and containing one missing 30m bar on 07-02, one zero-volume bar, one high<close bar, a 10× outlier, the holiday 07-04 and the early close 07-03.

**Interfaces (produces):**
- `Issue(kind, ts_start, ts_end, detail)` with kind as in design §5.
- `validate_bars(page: pa.Table, *, tf: str, asset_class: str, calendar: SessionCalendar | None, prev_tail: pa.Table | None) -> list[Issue]`.
- Rules:
  - `ohlc_invalid`.
  - `missing_volume` (null volume).
  - `zero_volume` (only for equities in a regular session, or crypto).
  - `duplicate_in_source`.
  - `gap`: equities ≤30m, regular session only, compared against `expected_bar_opens`; crypto, any missing step.
  - `outlier`: |r| > 10 × the median |r| over the trailing 100 bars, using `prev_tail` for context.
- `record_issues(db, instrument_id, tf, source, issues) -> int`, deduplicated on `(instrument_id, tf, source, kind, ts_start)`.

- [ ] **Step 1:** Test `test_fixture_flags`: the issue kinds are exactly {gap ×1 (07-02), zero_volume ×1, ohlc_invalid ×1, outlier ×1}, with no issue on 07-04 or after the early close on 07-03.
- [ ] **Step 2:** Test `test_crypto_gap`: a 1m series missing one minute gives one gap.
- [ ] **Step 3–5:** Run (FAIL), implement, run (PASS).
- [ ] **Step 6:** Commit: `feat(engine): data quality validation`.

### Task 15: Split adjustment and RTH derivation

**Files:** Create `data/derive.py`; modify `data/bars.py` (the `adjust="split"` path). Test: `tests/data/test_adjust.py`, `tests/data/test_derive.py`.

**Interfaces (produces):**
- Split adjustment: for each bar, factor = the product of the `ratio` of splits whose `ex_date` is after the bar's session date. `price / factor` and `volume * factor`.
- `derive_rth(db, instrument_id: int, tf: Literal["1h","4h"], *, since_ms: int | None) -> MergeResult`:
  - Reads the primary 30m dataset, keeps `session == "regular"`, buckets anchored at 09:30 ET (1h: every 60 minutes from 09:30; 4h: 09:30 and 13:30).
  - Aggregates O = first, H = max, L = min, C = last, V = sum, vwap = Σ(vwap·v)/Σv when present.
  - Merges into `source = f"derived:{primary_source}-30m"`, with coverage `derived_from = primary_source`.

- [ ] **Step 1:** Tests:
  - `test_aapl_split_2020`: a raw close of 400 on 2020-08-28 with a 4:1 split on 2020-08-31 gives an adjusted close of 100 and volume ×4; bars after the split are unchanged.
  - `test_derive_1h_volume_sum`: 13 regular 30m bars on 2024-07-01 give 7 1h bars, the last at 15:30 covering 30 minutes; Σ volume is equal; the first open equals the 09:30 open.
  - `test_derive_early_close`: 2024-07-03 gives 4 1h bars.
- [ ] **Step 2–4:** Run (FAIL), implement, run (PASS).
- [ ] **Step 5:** Commit: `feat(engine): split adjustment and RTH 1h/4h derivation`.

### Task 16: Bars and watchlists API (Arrow IPC)

**Files:** Create `api/routes/bars.py`, `api/routes/watchlists.py`. Test: `tests/api/test_bars_api.py`, `tests/api/test_watchlists.py`.

**Interfaces (produces):**
- `GET /bars?instrument_id&tf&source?&adjust=raw|split&sessions=regular|all&before|after|start&end&limit`:
  - Returns `application/vnd.apache.arrow.stream` with columns `ts` (int64 ms), open, high, low, close, volume, `flags` (uint8 bitmask: 1 = gap-before, 2 = missing_volume, 4 = zero_volume, 8 = ohlc_invalid, 16 = outlier, 32 = revised, joined from `data_issues`).
  - Response headers: `X-Source`, `X-Volume-Scope`, `X-Has-More-Before`, `X-Has-More-After`.
  - If `source` is omitted, the primary source is used.
  - Equities on 1h/4h with `sessions=all` give 422 `bars.rth_only`, hint "Extended hours are available on 30m and shorter timeframes."
- `GET /coverage/{instrument_id}` and `PUT /coverage/{instrument_id}/primary`.
- `GET /issues?instrument_id&tf&source&limit&offset`.
- Watchlists: `GET /watchlists` (with items and per-item `last_close`, `change_pct`, `last_bar_ts`, `last_synced_at`), `POST /watchlists`, `PATCH /watchlists/{id}` (name), `DELETE /watchlists/{id}`, `PUT /watchlists/{id}/items` (ordered list of instrument ids), `PUT /watchlists/order`.

- [ ] **Step 1:** Tests:
  - `test_bars_arrow_roundtrip`: insert 30 bars, GET with `limit=10`, and read with `pa.ipc.open_stream`: 10 rows, ascending, latest last, `X-Has-More-Before == "true"`.
  - `test_flags_join`: a gap issue at `ts[5]` sets bit 1 on row 5.
  - `test_rth_only_rule`.
  - `test_watchlist_crud_and_order`.
- [ ] **Step 2–4:** Run (FAIL), implement, run (PASS).
- [ ] **Step 5:** Commit: `feat(engine): bars (Arrow IPC), coverage, issues and watchlists API`.

### Task 17: Import (preview, validate, commit) and export

**Files:** Create `data/importer.py`, `data/exporter.py`, `api/routes/jobs.py` (import and export parts). Test: `tests/data/test_import_export.py`. Fixtures: `tests/fixtures/import_ok.csv`, `import_berlin_semicolon.csv`, `import_bad.csv`.

**Interfaces (produces):**
- `preview_import(db, path: Path) -> ImportPreview`:
  - Uses DuckDB `read_csv(auto_detect=true, sample_size=20000)` or `read_parquet`, limited to 200 rows.
  - `ImportPreview` fields: `columns: list[str], dtypes, rows: list[dict], size_bytes, suggested_mapping: dict[str, str]`. Mapping guesses come from these names: `time|timestamp|date|datetime|open_time`, `open|o`, `high|h`, `low|l`, `close|c`, `volume|vol|v`, `amount|turnover|quote_volume`.
- `ImportSpec` fields: `path, mapping: dict[str, str]` (the required targets are ts, open, high, low, close; volume and turnover are optional), `tz: str`, `ts_unit: Literal["iso","s","ms","us"]`, `instrument_id`, `tf`.
- `validate_import(db, spec) -> ImportReport` (an `import_file` task, phase 1):
  - Streams the file into a staging table `stg_<taskid>` with the mapping applied and timestamps converted to UTC.
  - Runs `validate_bars` page by page.
  - `ImportReport` fields: `rows, start_ts, end_ts, issues_by_kind, staging_table`.
- `commit_import(db, report, spec) -> MergeResult` (phase 2): merges the staging table page by page (`batch_rows` from the lease) into `source=f"import:{path.name}"`, then drops the staging table.
- `export_bars(db, instrument_id, tf, source, start, end, fmt: Literal["csv","parquet"], dest: Path) -> Path`: DuckDB `COPY`, plus `dest.with_suffix(dest.suffix + ".provenance.json")` holding instrument, source, coverage, issue counts, export time and engine version.
- API:
  - `POST /import/preview`.
  - `POST /import` (`ImportSpec`): submits the `import_file` task, which validates, publishes `task.state` with the report, and waits for `POST /tasks/{id}/commit` or cancel. The estimate is `memory_mb = min(1500, max(200, size_bytes / 2**20 * 0.5))`.
  - `POST /export`: submits an `export_bars` task.
  - Files over 2 GiB need `confirm_large: true`, otherwise 422 `import.too_large_unconfirmed`.

- [ ] **Step 1:** Tests:
  - `test_preview_mapping`: `import_ok.csv` with columns `Date,Open,High,Low,Close,Volume` maps `ts←Date`.
  - `test_berlin_tz`: a row `2024-03-01 15:30:00` in Europe/Berlin is stored as `2024-03-01T14:30:00Z`.
  - `test_unmapped_ts`: a missing ts mapping raises `EngineError` code `import.unmapped_column`.
  - `test_import_isolated_from_provider`: seed alpaca bars, import overlapping rows, and the alpaca rows are unchanged.
  - `test_export_roundtrip_parquet`: exported rows equal `read_bars`, and the provenance JSON has `source`.
  - `test_import_memory_economy` (marked `slow`, included in `make test`): a generated 1,000,000-row CSV imported under the economy profile keeps the peak `phys_footprint` of the test process growth under 2,560 MB (sampled every 50 ms in a thread).
- [ ] **Step 2–4:** Run (FAIL), implement, run (PASS).
- [ ] **Step 5:** Run `make lint test`. Expected: pass.
- [ ] **Step 6:** Commit: `feat(engine): streamed import with validation report, export with provenance`.

---

## M4: Network and providers

### Task 18: EgressGateway, network modes, rate limiting and retries

**Files:** Create `net/gateway.py`, `net/ratelimit.py`, `api/routes/audit.py`. Test: `tests/net/test_gateway.py`, `tests/test_no_raw_http.py`.

**Interfaces (produces):**
- `NetworkMode(str Enum)`: `offline, sync, hybrid`.
- `EgressGateway(app_db, mode_getter: Callable[[], NetworkMode], allowlist: frozenset[str])`:
  - `async request(method, url, *, provider: str, params=None, headers=None, timeout=30.0) -> httpx.Response`.
  - Raises `BlockedByNetworkMode` in offline mode, or when the host isn't on the allowlist (code `network.host_not_allowed`).
  - Audits every attempt as `kind="egress"`, with detail method, host, path, status, ms and provider. Query values and headers are never logged.
  - `.cancel_all()` aborts in-flight requests when the mode switches to offline.
- Retries: up to 5 attempts on connect errors, 5xx and 429, with `delay = min(30, 0.5·2^n) + jitter`, honouring `Retry-After`. **418 is not retried**: it raises `ProviderError("provider.banned")`.
- `TokenBucket(rate_per_min: int)` with `async acquire(n=1)`.
- `WeightTracker(limit_per_min: int, ceiling=0.8)`: `.observe(headers)` reads `X-MBX-USED-WEIGHT-1M`, and `async .acquire(weight)` sleeps until the next minute once usage passes the ceiling.
- `PUT /settings/network-mode` persists the mode, cancels in-flight requests when switching to offline, and publishes `engine.notice`.
- `GET /audit?kind=egress&limit&offset`.

- [ ] **Step 1:** Tests (respx):
  - `test_offline_blocks_and_audits_nothing_sent`: respx asserts zero calls, and the error code is `network.blocked`.
  - `test_host_not_allowed`: `https://example.com` raises `network.host_not_allowed`.
  - `test_retry_429_then_ok`: two 429 responses with `Retry-After: 0` and then a 200; exactly 3 calls are made, and audit has 3 rows.
  - `test_418_no_retry`.
  - `test_audit_has_no_query_values`: the URL `?apiKey=SECRET` leaves no `SECRET` in the audit table.
  - `test_switch_offline_cancels_inflight`: a slow mocked route raises `BlockedByNetworkMode` within 0.5 s of the switch.
- [ ] **Step 2:** `tests/test_no_raw_http.py`: walk `quantora_engine/**/*.py` except `net/`, parse each with `ast`, and assert none imports `httpx`, `requests`, `aiohttp` or `urllib.request`, and none calls `socket.create_connection`.
- [ ] **Step 3–5:** Run (FAIL), implement, run (PASS).
- [ ] **Step 6:** Commit: `feat(engine): egress gateway with modes, allowlist, audit, retries`.

### Task 19: Provider protocol and the Binance adapter

**Files:** Create `data/providers/base.py`, `data/providers/binance.py`. Test: `tests/providers/test_binance.py`. Fixtures: `tests/fixtures/binance/klines_*.json` and `exchangeInfo_small.json`. These are recorded once by `tests/fixtures/record_binance.py`, an opt-in script that is never run by tests.

**Interfaces (produces):**
- `Capabilities` fields: `timeframes: tuple[str, ...], asset_classes, earliest: date, volume_scope: Literal["consolidated","single_venue"], has_turnover: bool, delay_ms: int`.
- `BarPage` fields: `table: pa.Table` (BAR_SCHEMA), `next_start_ms: int | None`.
- `Provider` protocol:
  - `id: str`, `capabilities() -> Capabilities`.
  - `async list_symbols() -> list[SymbolRef]`.
  - `fetch_bars(ref, tf, start_ms, end_ms) -> AsyncIterator[BarPage]`.
  - `async fetch_corporate_actions(ref, start, end) -> list[CorporateAction]`.
- `PROVIDER_TF` maps quantora tf names to provider intervals.
- `final_cutoff(now_ms: int, tf_ms: int, delay_ms: int) -> int`: a bar is final when `open + tf_ms <= now_ms - delay_ms`.
- Binance details:
  - Host order: `data-api.binance.vision`, then `api.binance.com` (on connect error or 451/403).
  - `/api/v3/klines?symbol&interval&startTime&endTime&limit=1000`, weight 2.
  - Maps base volume to `volume` and quote volume to `turnover`; `session="na"`.
  - `exchangeInfo` gives `SymbolRef`s for `status=="TRADING"` and quote ∈ {USDT, USDC, BTC}, with `price_precision` taken from the PRICE_FILTER tickSize.
  - Uses `WeightTracker(6000)`.
  - The `capabilities` delay is 0, `single_venue`, `has_turnover=True`.
  - Stops when a page is empty, or when the page's last open time is ≤ the previous page's (repeat guard).

- [ ] **Step 1:** Tests:
  - `test_parse_klines`: fixture row 0 maps to the expected ts, OHLC, volume and turnover.
  - `test_drops_open_candle`: with `now` set inside the last kline, that kline is excluded.
  - `test_pagination_and_repeat_guard`: two pages and then a repeat of page 2 yield 2 pages and then stop.
  - `test_fallback_host`: a 451 from the first host retries on `api.binance.com`.
  - `test_list_symbols_precision`: BTCUSDT with tickSize `0.01000000` has `price_precision == 2`.
- [ ] **Step 2–4:** Run (FAIL), implement, run (PASS).
- [ ] **Step 5:** Commit: `feat(engine): provider protocol and Binance adapter`.

### Task 20: Alpaca adapter

**Files:** Create `data/providers/alpaca.py`. Test: `tests/providers/test_alpaca.py`. Fixtures: `tests/fixtures/alpaca/*.json`, recorded once by an opt-in script that needs the user's key.

**Interfaces (produces):**
- Auth headers `APCA-API-KEY-ID` and `APCA-API-SECRET-KEY`, read from the SecretStore on every request. Missing keys raise `ProviderError("provider.missing_credentials", hint="Add your Alpaca key in Data → Providers.")`.
- Bars: `https://data.alpaca.markets/v2/stocks/{sym}/bars` with `timeframe` ∈ {1Min, 5Min, 15Min, 30Min, 1Day, 1Week, 1Month}, `feed=sip`, `adjustment=raw`, `limit=10000`, `page_token`, `start`, `end` (RFC3339). Maps `t,o,h,l,c,v,n,vw`; `turnover=None`.
- Sessions: ≤30m bars get `SessionCalendar.session_of`. Daily and longer bars are keyed to session date 00:00 America/New_York, tagged `regular`.
- `delay_ms = 15*60*1000`. `TokenBucket(180)`.
- `list_symbols`: `https://{paper-api|api}.alpaca.markets/v2/assets?status=active&asset_class=us_equity` (host chosen by `alpaca.key_type`). `status` maps to active/delisted; exchange and name come through.
- `fetch_corporate_actions`: `https://data.alpaca.markets/v1/corporate-actions?symbols&types=forward_split,reverse_split&start&end`. Split ratio = `new_rate/old_rate`. The exact response shape is confirmed against the live recording in Task 22; if the endpoint is unavailable it returns `[]` and sets coverage note `splits_unavailable`.
- `capabilities`: `consolidated` (unverified until Task 22), `has_turnover=False`, earliest 2016-01-01.

- [ ] **Step 1:** Tests:
  - `test_bars_mapping_and_pagination`: two pages joined by `next_page_token` give the right row count, and ts is UTC ms.
  - `test_daily_keyed_session_date`: a daily bar `t=2024-07-01T04:00:00Z` maps to 2024-07-01 00:00 America/New_York.
  - `test_missing_credentials`.
  - `test_15min_delay`: bars newer than `now − 15 min` are excluded.
  - `test_assets_host_by_key_type`: paper uses `paper-api.alpaca.markets`.
  - `test_split_ratio`: a 4-for-1 gives ratio 4.0.
- [ ] **Step 2–4:** Run (FAIL), implement, run (PASS).
- [ ] **Step 5:** Commit: `feat(engine): Alpaca adapter (SIP bars, assets, splits)`.

### Task 21: Sync task, symbol refresh and the sync API

**Files:** Create `data/sync.py`; modify `api/routes/jobs.py`, `context.py`. Test: `tests/data/test_sync.py`.

**Interfaces (produces):**
- `OVERLAP = {"intraday_bars": 3, "daily_sessions": 5}`.
- `async run_sync(ctx: TaskContext, params: {instrument_id, tf, start_ms?, _checkpoint?})`, steps:
  1. Resolve the provider from the instrument.
  2. For equities on 1h/4h, sync 30m instead and then call `derive_rth`.
  3. Start at checkpoint `next_start_ms`, else `coverage.end_ts − overlap`, else `params.start_ms`, else the provider's earliest date.
  4. For each `BarPage`: validate it (with the previous tail), merge, record the issues and a `revised` issue for each `revised_ts`, call `coverage.upsert_from_bars`, call `ctx.checkpoint({"next_start_ms": page.next_start_ms})`, and report progress by time span.
  5. After the last page, call `mark_synced`, then publish `data.updated{instrument_id, tf, start, end}`.
  6. When the lease reports shrink, page sizes follow `lease.batch_rows`; the notes from the lease are copied into the task.
- `BlockedByNetworkMode` during a sync puts the task in `interrupted` with the note "Stopped: offline mode".
- `run_refresh_symbols(ctx, {provider})` calls `SymbolUniverse.replace`.
- Estimates: sync uses `ResourceEstimate(300, "io", "background")`; a refresh uses `(150, "io", "maintenance")`.
- API:
  - `POST /sync` with body `{instrument_ids: list[int], timeframes: list[str], start_ms?: int}` submits one task per pair and returns the task ids.
  - `POST /sync/watchlist/{id}` does the same for every item.
  - `POST /symbols/refresh/{provider}`.
- On startup, if `refresh_on_launch` is set and the mode isn't offline, a maintenance-priority sync is submitted for each watchlist item.

- [ ] **Step 1:** Tests (with a fake provider that serves N pages from a list):
  - `test_sync_full_then_incremental`: a second run fetches only the overlap window and inserts 0.
  - `test_interrupt_resume_equals_uninterrupted`: cancel the network after page 2, resume, and the final table equals a clean run's table (Review Focus 1).
  - `test_offline_switch_mid_sync` (Review Focus 4).
  - `test_equity_1h_derives`: requesting 1h runs a 30m sync and then derives, so both datasets exist.
  - `test_revision_logged`.
  - `test_publishes_data_updated`.
- [ ] **Step 2–4:** Run (FAIL), implement, run (PASS).
- [ ] **Step 5:** Run `make lint test`. Expected: pass.
- [ ] **Step 6:** Commit: `feat(engine): incremental resumable sync with derivation and events`.

### Task 22: Live provider checks and memory benchmark

**Files:** Create `engine/tests/live/test_live_providers.py` (marker `live`) and `engine/bench/memory_sync.py`; modify `docs/DATA.md`, `docs/HARDWARE.md`, `docs/PROGRESS.md`, `docs/KNOWN_LIMITATIONS.md`.

- [ ] **Step 1:** `test_binance_live_btcusdt_1d`: the last 10 daily bars sync, and none is unfinished.
- [ ] **Step 2:** `test_alpaca_live_sip_volume` (skipped without a key; ask the user for the key at that point, entered through the app or a local env file that is never committed):
  - Fetch AAPL 1Day for 2024-07-01 with `feed=sip`.
  - Assert the volume is within 1% of the published consolidated volume for that day, written into the test as a constant with its source URL.
  - Record the result in DATA.md. If it fails, set Alpaca `volume_scope` to `single_venue`, document it, and report to the user.
- [ ] **Step 3:** `test_alpaca_live_splits_shape`: AAPL 2020 returns a 4:1 split. Record the actual response shape.
- [ ] **Step 4:** `test_alpaca_live_daily_ext_hours`: compare 1Day volume with the sum of regular-session 1Min volume for one day, and record in DATA.md whether daily bars include extended hours.
- [ ] **Step 5:** `bench/memory_sync.py --profile economy --symbol BTCUSDT --tf 1m --years 5`:
  - Runs a real sync through the engine context in sync mode.
  - Samples `phys_footprint` every 250 ms.
  - Writes JSON (machine, macOS, profile, commit, rows, duration, peak footprint, DuckDB peak via `duckdb_memory()`) and a line in HARDWARE.md.
  - Expected: peak ≤ 2,560 MB.
- [ ] **Step 6:** Run `uv run pytest -m live -q` and the benchmark, and record the results.
- [ ] **Step 7:** Commit: `test(engine): live provider verification and memory benchmark`. Update PROGRESS.md: M1–M4 done.

---

## Self-review notes
- **Spec coverage:** design §2 (engine side) is Tasks 2, 3, 5 and 18; §3 is Tasks 6–9; §4 is Task 10; §5 is Tasks 11–17, 19–21; §6 is Tasks 5, 10, 11, 16–18 and 21; §8's seams are documented in Task 1 (MODEL_LIFECYCLE.md). Phase 3 code is out of scope. The §12 checks that touch the engine (4, 7, and offline mode) are Tasks 17, 21 and 22. The UI and shell items are in Plan B.
- **Type names used across tasks:** `MarketDB.write/cursor`, `merge_bars → MergeResult`, `CoverageRepo.primary_source`, `ResourceEstimate`, `Lease.batch_rows`, `TaskContext.checkpoint`, `BarPage.next_start_ms`, `SymbolRef`. These are consistent throughout the plan.
