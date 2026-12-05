# Quantora Phase 1: App Shell and Design Gate Implementation Plan (Plan B1: engine prep, M0 app part, M5, M5b)

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Ship the Tauri 2 desktop shell that supervises the engine and holds the Alpaca key in the Keychain, the UI foundation, and clickable mockups of the Asset workspace and System monitor on real bars. The mockups are the design gate.

**Architecture:**
- The Rust shell spawns `engine/.venv/bin/python -m quantora_engine`, does the stdin `init` / `READY` handshake, and supervises shutdown and restarts.
- It hands `{port, token}` to a React 19 UI. The UI talks to the engine over HTTP (JSON + Arrow IPC) and the `/events` WebSocket, using generated OpenAPI types.
- A dev-only web harness serves the same UI against a real engine on `localhost:1420`, so the user can review the design in the browser pane.

**Tech Stack:**
- **Shell:** Tauri 2, Rust; plugins single-instance and dialog; `keyring` with the `apple-native` feature.
- **UI:** pnpm, Vite, React 19, TypeScript strict, TanStack Query + Virtual, Zustand, Radix UI, `apache-arrow`, `lightweight-charts` v5, IBM Plex fonts (bundled).
- **Tooling:** vitest, Playwright, eslint, prettier, openapi-typescript.

**Spec:** `docs/superpowers/specs/2026-12-02-quantora-phase1-design.md`. It binds §2 (process, secrets, CSP, shutdown), §6 (API), §7 (UI, budgets, screens) and §11 (milestones M5, M5b). The engine contract is the code in `engine/quantora_engine/` (see `CLAUDE.md`).

## Global Constraints

**Toolchain**
- Node 22 and pnpm 10. `pnpm install --frozen-lockfile` is the only JS install path.
- Rust via rustup at `/opt/homebrew/opt/rustup/bin`; the Makefile puts it on PATH. `Cargo.lock` is committed.
- Python engine as before: `uv sync --frozen`.

**Security (design §2)**
- CSP is exactly `default-src 'self'; connect-src 'self' ipc: http://ipc.localhost http://127.0.0.1:* ws://127.0.0.1:*; style-src 'self' 'unsafe-inline'; img-src 'self' data:; font-src 'self'`.
- No remote origins: no CDN, no remote fonts, no analytics, no update checks.
- Secrets live only in the Keychain (`keyring`, `apple-native` feature, service `com.quantora.app`). The shell sends them to the engine only in `init` and `secret.update` over stdin.
- Secrets never reach the UI, disk, env, argv or logs. Shell commands report key presence only.
- The engine token is 256-bit random, generated per engine start, and kept only in shell memory and UI memory. HTTP sends it as `Authorization: Bearer`. The WebSocket sends it as `Sec-WebSocket-Protocol: quantora.v1, token.<t>`. It never goes in a URL.

**Engine process (design §2)**
- Spawn `<repo>/engine/.venv/bin/python -m quantora_engine` directly, in a new process group. Never invoke uv at runtime. The repo path is resolved at build time from `CARGO_MANIFEST_DIR`.
- The first stdin line is `{"type":"init","token":…,"secrets":{…}}`. Wait ≤ 20 s for the stdout line `READY port=N`.
- On startup failure the engine exits 1 and writes one JSON `{code,message,hint}` line to stderr. Show the last such line.
- **Shutdown:** send `{"type":"shutdown"}`, then SIGTERM the process group after 5 s, then SIGKILL 2 s later. stdin EOF also stops the engine.
- **Crash restart:** backoff 1, 2, 4, 8 s, at most 5 tries. Then show "Restart engine" and an "Open logs" action.

**UI (design §7)**
- Colour tokens:

  | Token | Value |
  |---|---|
  | Night | `#101826` |
  | Deep slate | `#172133` |
  | Hairline | `#243049` |
  | Mist | `#C9D2E0` |
  | Snow | `#EEF2F7` |
  | Rise | `#2BB3A3` |
  | Fall | `#E8586B` |
  | Signal amber | `#F2B84B` |

  - Signal amber is used only for evidence and attention.
  - A light "Daylight" theme comes from the same token names.
  - A colour-blind-safe blue/orange swap replaces Rise/Fall.
  - Every text/background pair meets WCAG AA (4.5:1 normal text, 3:1 large text and UI marks).
- Type:
  - IBM Plex Sans for UI text, IBM Plex Sans Condensed for tables and axes. Both are bundled under OFL-1.1.
  - Scale 12/13/15/18/24, `tabular-nums` everywhere, sentence-case labels.
- Motion:
  - 140 ms ease-out when panels open; a spring for the drawer.
  - Motion only in response to the user; `prefers-reduced-motion` respected.
  - Visible focus ring on every control.
- Budgets, measured on `pnpm tauri build --debug`:
  - 60 fps panning and zooming 20k bars.
  - Input-to-response < 100 ms.
  - No main-thread task > 50 ms.
  - Shell visible ≤ 1 s.
  - First chart interactive ≤ 3 s.
- Arrow IPC is decoded in a Web Worker, never on the main thread. WS events are batched once per animation frame.
- Lightweight Charts requires `attributionLogo` (Apache-2.0 attribution).
- Copy:
  - Errors use the engine's `message` and `hint` verbatim.
  - Empty states name the next action.
  - No exclamation marks, no apologies.

**Engine side (unchanged rules)**
- Epoch-ms timestamps.
- Error shape `{code, message, hint}`.
- Only `net/` reaches the network.
- `make lint test` must stay clean, and the existing 541 engine tests must keep passing.

**Commits:** conventional messages (`feat(app): …`, `feat(shell): …`, `feat(engine): …`), each ending with `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`.

## Review Focus

1. **Engine dies at an awkward moment.** If the engine dies mid-request or mid-WebSocket, the UI shows the restart banner. It recovers by itself and refetches its state; it never shows stale data as live. Covered by Task 7 and Task 10.
2. **Quitting the app.** Quitting during a long engine operation leaves no `quantora_engine` process after 7 s, and a second launch never meets `store.locked`. Covered by Task 6.
3. **Key handling.** Saving, replacing or removing the Alpaca key never puts the value in the UI state, a log line, an error message or a Tauri event payload. Covered by Task 8.
4. **WebSocket closes.**
   - 4401 or 4403 is treated as a fatal auth or config error: no reconnect loop.
   - 1013 is treated as "reconnect and refetch every query".
   - Covered by Task 10.
5. **Empty or partial data.**
   - An instrument with zero bars shows the empty state, not a blank chart.
   - A 422 `bars.rth_only` disables the extended-hours toggle with the engine's hint.
   - Covered by Task 14.

---

## File structure

```
app/
  package.json  pnpm-lock.yaml  vite.config.ts  tsconfig.json  eslint.config.js  index.html
  playwright.config.ts  scripts/dev-web.mjs  scripts/seed-dev-data.mjs
  src/
    main.tsx  App.tsx
    design/       tokens.ts  theme.css  fonts.css  contrast.ts  primitives/ (Button, Toggle, Drawer, Tabs, Menu …)
    engine/       schema.d.ts (generated)  connection.ts  client.ts  errors.ts  events.ts  bars.worker.ts  bars.ts  queries.ts
    state/        engineStatus.ts  ui.ts
    shell/        Layout.tsx  Rail.tsx  StatusBar.tsx  EngineGate.tsx
    screens/      AssetWorkspace/ (Chart.tsx, gapPrimitive.ts, EvidenceDrawer.tsx, Toolbar.tsx)  SystemMonitor/
  src-tauri/
    Cargo.toml  tauri.conf.json  capabilities/default.json  build.rs
    src/ main.rs  engine.rs  secrets.rs  window.rs
    tests/ fake_engine.py  engine_supervisor.rs
engine/quantora_engine/  api/routes/providers.py (new), openapi.py (new); edits in tasks/queue.py, api/routes/{tasks,bars,instruments,watchlists}.py
```

---

## E: Engine prep

### Task 1: Task paging, task detail, pruning finished tasks

**Files:**
- Modify: `tasks/queue.py`, `api/routes/tasks.py`, `context.py`.
- Test: `tests/tasks/test_queue.py`, `tests/api/test_tasks_api.py`.

**Interfaces (produces):**
- `GET /tasks?state=&type=&limit=100&offset=0` returns `TaskPage{items: list[TaskRecord], total}`.
  - Ordered by `created_at` DESC.
  - `limit` 1–500.
  - `state` may repeat.
  - This replaces the bare list. Update the existing callers and tests.
- `GET /tasks/{id}` returns `TaskRecord`, or 404 `not_found`.
- `TaskQueue.prune_finished(older_than_days: int) -> int` deletes finished tasks (completed, failed, cancelled) older than the cutoff.
  - `ctx.start` runs it in a thread with 30 days.
  - Settings is not touched: the cutoff is the constant `TASK_RETENTION_DAYS = 30` in `tasks/queue.py`.

- [ ] **Step 1: Tests**
  - `test_tasks_paged_newest_first`: 7 tasks, `limit=3`, `offset=3` gives the 4th–6th newest, `total=7`.
  - `test_tasks_filter_by_state_and_type`.
  - `test_task_detail_and_404`.
  - `test_prune_keeps_active_and_recent`: an interrupted task and a 1-day-old completed task survive; a 31-day-old completed task is deleted.
- [ ] **Step 2:** Run: `cd engine && uv run pytest tests/tasks tests/api/test_tasks_api.py -q`. Expected: FAIL.
- [ ] **Step 3:** Implement. Bind `LIMIT ? OFFSET ?`; never format them into the SQL.
- [ ] **Step 4:** `make lint test`. Expected: pass.
- [ ] **Step 5:** Commit `feat(engine): paged tasks list, task detail, prune finished tasks`.

### Task 2: Read endpoints the screens need, bounded watchlist fallback

**Files:**
- Modify: `api/routes/watchlists.py`, `api/routes/bars.py`, `api/routes/instruments.py`.
- Test: `tests/api/test_watchlists_api.py`, `tests/api/test_bars_api.py`, `tests/api/test_instruments_api.py`.

**Interfaces (produces):**
- **Watchlist stats fallback.** Replace the unbounded re-query (`lo = -1e13`) with one bounded query per call: `LEFT JOIN LATERAL (… WHERE ts < boundary [AND session filter] ORDER BY ts DESC LIMIT 1)`.
  - In day mode the boundary is the start of the latest NY date (equity) or UTC date (crypto).
  - In bar mode the boundary is the latest ts.
  - Query count per `GET /watchlists` stays ≤ 3.
- `GET /instruments/{id}` returns `Instrument`, or 404.
- `GET /coverage?limit=500&offset=0` returns `CoveragePage{items: list[CoverageRow], total}`.
  - `CoverageRow` = Coverage fields plus `symbol` and `asset_class`.
  - Covers every instrument.
- `GET /issues` makes `instrument_id` optional. The response items gain `instrument_id`.
- `GET /instruments/{id}/corporate-actions` returns `list[{ex_date (YYYY-MM-DD), kind, ratio, cash, source}]`, ordered by `ex_date`.

- [ ] **Step 1: Tests**
  - `test_stats_fallback_is_bounded`: 30 days of 1m bars with a 20-day gap before the last bar. `change_pct` equals the hand-computed value. Check with DuckDB `EXPLAIN` or a query counter that no full-dataset sort occurs, or assert the existing query-count helper stays ≤ 3.
  - `test_instrument_detail_404`.
  - `test_coverage_all_instruments_paged`.
  - `test_issues_across_instruments`.
  - `test_corporate_actions_listed`.
- [ ] **Steps 2–4:** RED, implement, then `make lint test` GREEN.
- [ ] **Step 5:** Commit `feat(engine): coverage and issues across instruments, instrument detail, splits list, bounded watchlist fallback`.

### Task 3: Provider status and connection test

**Files:**
- Create: `api/routes/providers.py`.
- Modify: `api/app.py` (include the router), `data/providers/binance.py` and `alpaca.py` (expose rate-limit state).
- Test: `tests/api/test_providers_api.py`.

**Interfaces (produces):**
- `GET /providers` returns `list[ProviderStatus]`:
  - `id` (`"alpaca"` or `"binance"`).
  - `needs_key: bool`.
  - `key_present: bool`: names only; `SecretStore.get(...) is not None`.
  - `key_type: "paper" | "live" | None`.
  - `capabilities`: timeframes, asset_classes, earliest (YYYY-MM-DD), volume_scope, has_turnover, delay_ms.
  - `symbols: {count, fetched_at_ms | None}`, from `symbol_universe`.
  - `last_error: {code, message, at_ms} | None`: the most recent `coverage.last_error` for that provider's sources.
  - `rate: {kind: "token_bucket" | "weight", used, limit}`.
- `POST /providers/{id}/test` returns `{ok: true, latency_ms}`, or an EngineError.
  - Binance: `GET /api/v3/ping` (weight 1).
  - Alpaca: `GET /v2/clock` on the trading host for the key type. Missing key → `provider.missing_credentials`.
  - Offline → 409 `network.blocked` with the gateway's hint.
  - Every attempt goes through `ctx.gateway` (audited).

- [ ] **Step 1: Tests (respx, no network)**
  - `test_status_never_contains_secret_values`: set a key, dump the JSON, assert neither value appears.
  - `test_binance_status_needs_no_key`.
  - `test_test_endpoint_ok_and_offline_refused`.
  - `test_alpaca_test_missing_key`.
  - `test_unknown_provider_404`.
- [ ] **Steps 2–4:** RED, implement, `make lint test`.
- [ ] **Step 5:** Commit `feat(engine): provider status and connection test`.

---

## M0 (app part) and typegen

### Task 4: App scaffold with Tauri 2, CSP, bundled fonts, Makefile

**Files:** Create `app/` per the file structure (package.json, vite, tsconfig strict, eslint flat config, prettier, vitest, `src-tauri/` with `tauri.conf.json`, `capabilities/default.json`, `main.rs`). Modify `Makefile`, `.gitignore`, `docs/DEPENDENCIES.md`.

**Decisions:**
- Pin current versions after checking them with Context7 (Tauri 2, `@tauri-apps/cli`, React 19, Vite, lightweight-charts v5, apache-arrow). Record them in DEPENDENCIES.md.
- Fonts come from `@fontsource/ibm-plex-sans` and `@fontsource/ibm-plex-sans-condensed`, imported locally; there is no CDN. Weights 400/500/600 only.
- `tauri.conf.json`:
  - identifier `com.quantora.app`.
  - `app.security.csp` exactly the Global Constraints CSP.
  - Window 1440×900, minimum 1024×680, `titleBarStyle: "Overlay"`, `hiddenTitle: true`.
- Vite dev server `localhost:1420`, `strictPort`.
- Makefile:
  - `setup` adds `cd app && pnpm install --frozen-lockfile`.
  - `lint` adds `pnpm -C app lint` (tsc --noEmit, eslint, prettier --check) and `cargo clippy --manifest-path app/src-tauri/Cargo.toml -- -D warnings`.
  - `test` adds `pnpm -C app test` (vitest run) and `cargo test --manifest-path app/src-tauri/Cargo.toml`.
  - New targets: `dev` (`pnpm -C app tauri dev`), `dev-web` (Task 13), `e2e` (Task 13).

- [ ] **Step 1:** Write `src/smoke.test.ts` asserting that `index.html` contains no `http`/`https` URL and that `tauri.conf.json`'s CSP equals the constant string. Also write a Rust unit test that the conf's identifier is `com.quantora.app`.
- [ ] **Step 2:** Run `make setup lint test`. Expected: all green.
- [ ] **Step 3:** Run `make dev` and confirm a window titled Quantora opens with the Night background. Record in the report. This is the M0 blank-window exit check.
- [ ] **Step 4:** Commit `feat(app): Tauri 2 + React 19 scaffold with CSP and bundled Plex`.

### Task 5: OpenAPI schema → TypeScript types, staleness check

**Files:**
- Create: `engine/quantora_engine/openapi.py`.
- Modify: `Makefile` (`typegen`, and `lint` gains `typegen-check`).
- Generated: `app/src/engine/schema.d.ts`.
- Test: `engine/tests/test_openapi.py`.

**Interfaces (produces):**
- `python -m quantora_engine.openapi > file` prints the JSON schema from `create_app(ctx, "x"*64, lambda: 0).openapi()`.
  - `ctx` is a temporary context with `QUANTORA_DATA_DIR` set to a temp dir that is deleted afterwards.
  - No server, no network.
- `make typegen`: `uv run python -m quantora_engine.openapi > app/src/engine/openapi.json && pnpm -C app exec openapi-typescript src/engine/openapi.json -o src/engine/schema.d.ts`.
- `make typegen-check` regenerates into a temp file and runs `diff`; it fails if stale.

- [ ] **Step 1:** Write `test_openapi_schema_builds_offline`: run the module in a subprocess; the schema contains `/bars`, `/providers` and `/tasks/{task_id}`; the temp dir is removed.
- [ ] **Steps 2–4:** RED, implement, run `make typegen lint test`.
- [ ] **Step 5:** Commit `feat: generated engine API types with staleness check`.

---

## M5: Shell

### Task 6: Engine supervisor (spawn, handshake, shutdown escalation)

**Files:**
- Create: `app/src-tauri/src/engine.rs`, `app/src-tauri/tests/fake_engine.py`, `app/src-tauri/tests/engine_supervisor.rs`.

**Interfaces (produces):**
- `EngineConfig { python: PathBuf, args: Vec<String>, data_dir: Option<PathBuf>, ready_timeout: Duration (20 s), term_after: Duration (5 s), kill_after: Duration (2 s) }`.
- `EngineConfig::for_repo()` resolves `CARGO_MANIFEST_DIR/../../engine/.venv/bin/python` with `-m quantora_engine`.
- `Engine::start(cfg, secrets: SecretMap) -> Result<Engine, StartError>`:
  - Spawns in a new process group (`process_group(0)`) with stdout and stderr piped.
  - Writes the `init` line.
  - Reads stdout until `READY port=N` or the timeout.
  - Captures stderr lines into a bounded ring buffer (last 200 lines).
  - `StartError` has variants `Timeout`, `Exited { code, error: Option<EngineErrorLine> }` and `Spawn(io)`. `EngineErrorLine` is parsed from the last stderr line that is valid JSON with a `code` field.
- Methods:
  - `.port()` and `.token()`.
  - `.send_secret(name, Option<String>)` writes a `secret.update` line.
  - `.shutdown()` sends `shutdown`, waits `term_after`, sends SIGTERM to the group (`killpg`), waits `kill_after`, then sends SIGKILL to the group. Returns the exit status.
  - `.wait_exit()` is async and is used by Task 7.
- The token comes from 32 bytes of OS randomness, hex-encoded.
- Secrets are never in `Debug` output: `SecretMap` implements `Debug` as `{names…}`.
- The `fake_engine.py` test double takes its mode from argv: `ready`, `never_ready`, `fail` (stderr JSON + exit 1), `ignore_term` (traps SIGTERM), `spawn_child` (a grandchild process that must also die).

- [ ] **Step 1: Tests (`cargo test`)**
  - `handshake_reports_port`.
  - `ready_timeout` (use a short timeout).
  - `startup_failure_surfaces_engine_error`: code equals `store.locked`.
  - `shutdown_escalates_to_kill_and_reaps_group`: in `ignore_term` and `spawn_child` modes, no process from the group is alive after `shutdown()` (check with `kill(pid, 0)`).
  - `secrets_absent_from_debug`.
  - `real_engine_handshake`, marked `#[ignore]` and run in Step 4: the real venv engine with a temp `QUANTORA_DATA_DIR` reaches READY, then shuts down in under 5 s.
- [ ] **Step 2:** Run `cargo test --manifest-path app/src-tauri/Cargo.toml`. Expected: FAIL.
- [ ] **Step 3:** Implement with `std::process::Command` + `CommandExt::process_group` and `nix`/`libc` `killpg`, on Tokio.
- [ ] **Step 4:** Run `cargo test … -- --include-ignored` after `make setup`. Expected: all pass.
- [ ] **Step 5:** Commit `feat(shell): engine supervisor with handshake and shutdown escalation`.

### Task 7: Lifecycle, restart backoff, single instance, window, UI commands

**Files:**
- Create: `app/src-tauri/src/window.rs`.
- Modify: `main.rs`, `engine.rs`, `capabilities/default.json`.
- Test: `engine_supervisor.rs` (backoff), plus a manual check.

**Interfaces (produces):**
- `Supervisor` owns `Option<Engine>` and the state `EngineState = Starting | Ready{port} | Restarting{attempt, in_ms} | Failed{error: Option<EngineErrorLine>} | Stopped`.
  - On an unexpected exit it restarts after 1, 2, 4 and 8 s (`backoff(attempt)`), at most 5 tries.
  - It emits the Tauri event `engine://state` with the state on every change. **No token in the event.**
- Tauri commands:
  - `engine_connection() -> Option<{port, token}>`.
  - `engine_restart()` resets the attempt counter and starts again.
  - `open_logs()` reveals `<data>/logs` in Finder.
- App exit (`RunEvent::ExitRequested`): `Supervisor::shutdown()` runs before the process exits.
- `tauri-plugin-single-instance`: a second launch focuses the main window and spawns no second engine.
- Window:
  - Overlay title bar with the traffic lights inset to (16, 18).
  - Sidebar vibrancy via `window-vibrancy` (`NSVisualEffectMaterial::Sidebar`) on the rail region, falling back to solid Deep slate.
- `tauri-plugin-dialog` is registered for Tasks 14–15 and Plan B2.

- [ ] **Step 1: Tests**
  - `backoff_schedule`: 1, 2, 4, 8 s, then gives up.
  - `restart_after_crash`: `fake_engine` in `crash_after:1s` mode is restarted and reaches `Ready` again.
  - `no_token_in_state_event`: serialize every `EngineState` variant and check none contains the token.
- [ ] **Steps 2–3:** RED, implement.
- [ ] **Step 4: Manual check with `make dev`, recorded in the report**
  - The window opens.
  - `kill -9` the engine PID: restart within about 1 s.
  - Quit with ⌘Q: `pgrep -f quantora_engine` is empty within 7 s.
  - Launch a second time: the existing window is focused.
- [ ] **Step 5:** Commit `feat(shell): supervised engine lifecycle, single instance, native window`.

### Task 8: Keychain-backed Alpaca key

**Files:**
- Create: `app/src-tauri/src/secrets.rs`.
- Modify: `main.rs`, `engine.rs` (the init secrets come from the Keychain).
- Test: unit tests in `secrets.rs`.

**Interfaces (produces):**
- `trait KeyStore { get(name) -> Result<Option<String>>; set(name, value); delete(name) }`, with `KeychainStore` (`keyring` v3 `apple-native`, service `com.quantora.app`) and `MemoryStore` for tests.
- The names are exactly `alpaca.key_id`, `alpaca.secret_key` and `alpaca.key_type`.
- Tauri commands:
  - `set_alpaca_key(key_id, secret, key_type: "paper" | "live") -> KeyStatus`. It validates that values are non-empty and that the type is allowed, writes all three names, then sends a `secret.update` for each.
  - `remove_alpaca_key() -> KeyStatus` deletes the three names and sends `secret.update` with `value: null` for each.
  - `alpaca_key_status() -> KeyStatus{present: bool, key_type: Option<String>}`.
- Command errors are plain strings with no values in them.
- Startup reads the three names, if present, into `init.secrets`.

- [ ] **Step 1: Tests**
  - `set_then_status_reports_presence_only`.
  - `remove_clears_all_three`.
  - `invalid_key_type_rejected_without_echoing_value`.
  - `secret_update_lines_written`: with a capture writer, the lines contain the names. The test asserts on the exact JSON structure, which proves the value goes only into that stdin line, and checks that no log or event output contains it.
- [ ] **Steps 2–3:** RED, implement.
- [ ] **Step 4: Manual check with `make dev`**
  - Call `set_alpaca_key` from the devtools console with a dummy value `TESTKEY123`.
  - `grep -r TESTKEY123 ~/Library/Application\ Support/Quantora/logs` finds nothing.
  - Remove the key afterwards.
- [ ] **Step 5:** Commit `feat(shell): Alpaca key in the macOS Keychain`.

---

## UI foundation

### Task 9: Design tokens, themes, contrast test, primitives

**Files:**
- Create: `app/src/design/{tokens.ts, theme.css, fonts.css, contrast.ts}`, `app/src/design/primitives/*`.
- Test: `app/src/design/contrast.test.ts`, `primitives.test.tsx`.

**Interfaces (produces):**
- `tokens = { night, deepSlate, hairline, mist, snow, rise, fall, amber }` per theme `dark | daylight`, plus the `cbSafe` override for rise and fall.
- CSS custom properties are `--q-<token>` on `[data-theme]` and `[data-updown="cb"]`.
- Type scale variables `--q-text-12 … --q-text-24`; Plex families; `font-variant-numeric: tabular-nums` on `:root`.
- `contrastRatio(hexA, hexB) -> number`, per WCAG 2.x.
- Primitives built on Radix (Dialog, Tabs, DropdownMenu, Toggle, Tooltip, ScrollArea) and styled with the tokens:
  - Visible 2 px focus ring in amber.
  - Motion 140 ms ease-out, disabled under `prefers-reduced-motion`.
- Daylight values and the cb-safe pair are the builder's call. They must pass the contrast test, and they are approved at the design gate.

- [ ] **Step 1: Tests**
  - `every text pair meets AA in both themes`: Snow on Night/Deep slate, Mist on Night/Deep slate, and the Daylight equivalents ≥ 4.5.
  - `rise, fall and amber marks ≥ 3:1 against the chart background in both themes and cb mode`.
  - `focus ring visible on every primitive` (testing-library: focus, then the computed outline is not `none`).
- [ ] **Steps 2–4:** RED, implement, `make lint test`.
- [ ] **Step 5:** Commit `feat(app): design tokens, themes and accessible primitives`.

### Task 10: Engine client, errors, events

**Files:**
- Create: `app/src/engine/{connection.ts, client.ts, errors.ts, events.ts, queries.ts}`, `app/src/state/engineStatus.ts`.
- Test: `*.test.ts` alongside each file.

**Interfaces (produces):**
- `getConnection(): Promise<{baseUrl, wsUrl, token}>`.
  - In Tauri: `invoke("engine_connection")`, then build `http://127.0.0.1:<port>`.
  - Under the dev-web harness: read `import.meta.env.VITE_QUANTORA_DEV_CONNECTION` (Task 13).
  - Re-resolved on every `engine://state` Ready, since the port and token change after a restart.
- `api<Path, Method>(...)` is a thin typed wrapper over `fetch` using `schema.d.ts` paths.
  - Adds `Authorization`.
  - A non-2xx response with an error body throws `EngineApiError{status, code, message, hint}`.
  - A network failure throws `EngineUnavailable`.
- `queries.ts`: a TanStack `QueryClient` with `retry` off for 4xx, and query-key helpers per resource.
- `EventStream`:
  - Connects with protocols `["quantora.v1", "token." + token]`.
  - Parses `{type, data}` and batches into `requestAnimationFrame`.
  - Close handling:
    - **4401 / 4403:** stop, and set `engineStatus.fatal` with a plain message.
    - **1013 or an unexpected close:** reconnect with jitter (250 ms → 5 s), then `queryClient.invalidateQueries()`.
  - Handlers:
    - `task.state` updates the task caches.
    - `data.updated` invalidates only the bar queries for that `(instrument_id, tf, source)`.
    - `system.metrics` and `system.pressure` go to a Zustand store.
- `engineStatus` store: `starting | ready | restarting{attempt} | failed{error} | fatal{message}`, fed from `engine://state` and the WS.

- [ ] **Step 1: Tests (vitest, fake fetch and mock WebSocket)**
  - `error body maps to EngineApiError with hint`.
  - `no token in thrown errors or console`.
  - `events batched per frame`.
  - `4401 does not reconnect`.
  - `1013 reconnects and invalidates all queries`.
  - `data.updated invalidates only matching bar queries`.
- [ ] **Steps 2–4:** RED, implement, `make lint test`.
- [ ] **Step 5:** Commit `feat(app): typed engine client and event stream`.

### Task 11: Arrow bars worker

**Files:**
- Create: `app/src/engine/{bars.worker.ts, bars.ts}`.
- Test: `bars.test.ts`, with an Arrow fixture produced by the engine's `/bars` in a test (`engine/tests/fixtures` is not shared; generate the fixture in the test with `apache-arrow`'s `tableToIPC`).

**Interfaces (produces):**
- `fetchBars({instrumentId, tf, source?, adjust, sessions, before? | after? | start+end, limit}) -> Promise<BarsPage>`.
  - The fetch runs on the main thread (it needs the token). The `ArrayBuffer` is transferred to the worker, and typed arrays are transferred back.
  - `BarsPage = { ts: Float64Array (ms), open/high/low/close/volume: Float64Array, flags: Uint8Array, session: Uint8Array (0 regular, 1 pre, 2 post, 3 na), meta: {source, volumeScope, evidenceKind, adjust, hasMoreBefore, hasMoreAfter} }`. `meta` comes from the `X-*` headers.
- Flag bits match the engine: gap 1, missing_volume 2, zero_volume 4, ohlc_invalid 8, outlier 16, revised 32.

- [ ] **Step 1: Tests**
  - `decodes columns and headers`.
  - `transfers buffers (no copy)`: the source ArrayBuffer is detached after transfer.
  - `empty stream gives zero-length arrays`.
  - `decode of 20k bars stays under 50 ms in the worker` (measured in the test and logged; the assertion is lenient at 200 ms in CI).
- [ ] **Steps 2–4:** RED, implement, GREEN.
- [ ] **Step 5:** Commit `feat(app): off-main-thread Arrow bar decoding`.

### Task 12: Shell layout and engine states

**Files:**
- Create: `app/src/shell/{Layout.tsx, Rail.tsx, StatusBar.tsx, EngineGate.tsx}`, `app/src/state/ui.ts`.
- Test: `shell.test.tsx`.

**Interfaces (produces):**
- `EngineGate` renders children only when the engine is `ready`. Otherwise:
  - **starting:** "Starting engine…", rendered on the first frame (≤ 1 s budget).
  - **restarting:** a banner "Engine stopped — restarting (attempt n of 5)" over the last content.
  - **failed:** the engine's `message` and `hint`, plus "Restart engine" and "Open logs" buttons calling the Task 7 commands. `store.migration_failed` additionally shows the backup path from the hint.
- `Rail`: icon buttons for Dashboard, Asset, Watchlists, Data, System, Settings.
  - Arrow keys move between them; each has a tooltip and an aria-label.
  - Screens not yet built show a "Coming in the next step" placeholder that names the screen.
- `StatusBar`: network mode (a dot plus label), active profile, pressure state (amber when elevated, Fall when critical), and the running-tasks count. Fed by the queries and the metrics store.

- [ ] **Step 1: Tests**
  - `each engine state renders its copy and actions`.
  - `rail fully keyboard navigable`.
  - `status bar reflects pressure from metrics store`.
- [ ] **Steps 2–4:** RED, implement, GREEN.
- [ ] **Step 5:** Commit `feat(app): shell layout, status bar and engine states`.

---

## M5b: Design gate

### Task 13: Dev web harness, seed data, Playwright smoke

**Files:**
- Create: `app/scripts/dev-web.mjs`, `app/scripts/seed-dev-data.mjs`, `app/playwright.config.ts`, `app/e2e/smoke.spec.ts`.
- Modify: `Makefile`, `.gitignore` (`.dev-data/`).

**Interfaces (produces):**
- `make dev-web`:
  1. Starts the real engine with `QUANTORA_DATA_DIR=<repo>/.dev-data`, a random token and **no secrets**. Never the user's real data folder.
  2. Reads READY.
  3. Starts Vite on `localhost:1420` with `VITE_QUANTORA_DEV_CONNECTION={baseUrl, wsUrl, token}`.
  4. Stops the engine (shutdown line) on Ctrl-C.
- This code path exists only in `scripts/` and is never imported by the Tauri build. Add a test asserting `src/` never references `scripts/`.
- `make seed-dev` runs against the harness engine:
  - Sets the network mode to `sync`.
  - Adds Binance BTCUSDT and ETHUSDT.
  - Syncs 1h for 1 year and 1D for 5 years.
  - Imports `engine/tests/fixtures/import_ok.csv` as an equity dataset, to show provenance and an import source.
  - Sets the network mode back to `offline`.
  - These are public endpoints; no key is involved.
- `make e2e` runs Playwright (Chromium) against the harness:
  - The shell renders.
  - The status bar shows "Offline".
  - Navigating the rail by keyboard works.
  - The Asset workspace chart canvas appears for BTCUSDT (once Task 14 exists).

- [ ] **Step 1:** Write `smoke.spec.ts` and the `src`-never-imports-`scripts` test.
- [ ] **Steps 2–3:** Implement, then run `make dev-web` with `make seed-dev` and `make e2e`. Expected: green, with the seed counts in the report.
- [ ] **Step 4:** Commit `feat(app): dev web harness with seeded data and Playwright smoke`.

### Task 14: Asset workspace mockup (chart, provenance marks, Evidence drawer)

**Files:**
- Create: `app/src/screens/AssetWorkspace/{index.tsx, Chart.tsx, gapPrimitive.ts, EvidenceDrawer.tsx, Toolbar.tsx}`.
- Test: `gapPrimitive.test.ts`, `AssetWorkspace.test.tsx`.

**Interfaces (produces):**
- Chart:
  - Lightweight Charts v5 with a candlestick series and a volume histogram in its own pane (about 22% height).
  - Colours from the tokens; `attributionLogo: true`.
- `gapPrimitive`:
  - A series primitive that shades bars with the gap or missing_volume flag as amber bands at 18% alpha.
  - Outlier, ohlc_invalid and revised flags get small amber markers.
  - Pure range computation: `flaggedRanges(ts, flags) -> {fromIdx, toIdx, kind}[]` is unit-tested.
- Toolbar:
  - Instrument name.
  - Timeframe menu, limited to the dataset's timeframes from `/instruments/{id}/coverage`.
  - Regular/extended toggle: on 422 `bars.rth_only` it is disabled, with the engine's hint as a tooltip.
  - ⌘K hint placeholder.
- `EvidenceDrawer` (spring motion):
  - Source, with a selector listing all sources for the timeframe; `PUT …/coverage/primary` is **not** called in the mockup.
  - Evidence kind, volume scope, coverage range and bar count.
  - Corporate actions from Task 2.
  - The first 50 issues from `/issues`, virtualised.
- Data loads the latest 5,000 bars. Lazy scroll-back loading is Plan B2; the mockup may show "Older bars load in the full build".
- Empty state for zero bars: "No bars yet — Sync 1h for BTCUSDT or Import a file", with inert buttons in the mockup.

- [ ] **Step 1: Tests**
  - `flaggedRanges merges consecutive flagged bars`.
  - `empty state copy when no bars`.
  - `rth_only disables toggle with hint`.
  - `drawer lists sources and issues` (mocked client).
- [ ] **Steps 2–3:** RED, implement.
- [ ] **Step 4:** Run `make e2e` (extend the smoke to the chart). Take screenshots in both themes into `docs/design/` (`asset-dark.png`, `asset-daylight.png`).
- [ ] **Step 5:** Commit `feat(app): asset workspace mockup with provenance marks and evidence drawer`.

### Task 15: System monitor mockup

**Files:**
- Create: `app/src/screens/SystemMonitor/{index.tsx, MemoryChart.tsx, Processes.tsx, Tasks.tsx}`.
- Test: `SystemMonitor.test.tsx`.

**Interfaces (produces):**
- Sections:
  - **Hardware**, from `/system/hardware`.
  - **Profile**, with the override menu wired to `PUT /settings/profile`.
  - **Pressure state**, with the signal deltas.
  - **Memory chart:** swap, compressed memory and engine footprint over the last 10 minutes. Lightweight Charts line series fed from `system.metrics`, updated at most once per second.
  - **Per-process footprint:** engine and app, plus the top 5 processes.
  - **CPU, GPU and disk.**
  - **Tasks:** paged, with pause, resume and cancel wired to the engine.
  - **Network mode and the latest 20 egress audit rows.**
  - **Placeholders:** "Loaded models — available in Phase 3" and "OpenAI budget — available in Phase 4".
- n/a values render as "n/a" with a tooltip explaining why (for example, the WebKit process footprint).

- [ ] **Step 1: Tests**
  - `renders n/a for missing metrics`.
  - `profile override calls engine and updates status`.
  - `task actions call the right endpoints`.
  - `metrics chart throttled to 1 Hz`.
- [ ] **Steps 2–3:** RED, implement.
- [ ] **Step 4:** Run `make e2e`, and take screenshots in both themes (`docs/design/system-*.png`).
- [ ] **Step 5:** Commit `feat(app): system monitor mockup`.

### Task 16: Gate hand-off

- [ ] **Step 1:** Run `make lint test e2e`, then `pnpm -C app tauri build --debug`. Launch the debug build once:
  - The shell is visible in ≤ 1 s and the first chart is interactive in ≤ 3 s, measured with performance marks and logged.
  - `lsof -i -P -p <app,engine pids>` shows only 127.0.0.1 while offline.
  - Record all of this in `docs/HARDWARE.md` and `docs/PROGRESS.md` (M5 done; M5b awaiting approval).
- [ ] **Step 2:** Commit `docs: M5 shell done, design gate ready`.
- [ ] **Step 3: STOP.** The controller opens the harness in the browser pane for the user (both mockups, both themes, cb-safe toggle) and asks for approval or changes. Plan B2 is written only after approval.

---

## Self-review notes

- **Design coverage:**
  - §2 shell side → Tasks 6–8, with CSP in Task 4.
  - §6 gaps → Tasks 1–3, types in Task 5.
  - §7 foundation → Tasks 9–12.
  - M5b → Tasks 13–16.
  - M6 screens → Plan B2.
  - §12 checks 9–10 are partly here (Task 16); in full they belong to Plan C.
- **Names used across tasks:** `EngineState`, `engine://state`, `engine_connection`, `engine_restart`, `open_logs`, `set_alpaca_key`, `remove_alpaca_key`, `alpaca_key_status`, `EngineApiError`, `EventStream`, `fetchBars`, `BarsPage`, `flaggedRanges`, `TaskPage`, `CoveragePage`, `ProviderStatus`.
