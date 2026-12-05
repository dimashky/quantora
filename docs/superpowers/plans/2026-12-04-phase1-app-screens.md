# Phase 1 App Screens (M6) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Build every Phase 1 screen (onboarding, the full Asset workspace, watchlists, data, the finished System monitor, settings, dashboard, ⌘K and all empty/error states) to the look approved at the M5b design gate.

**Architecture:**
- The work builds on Plan B1:
  - the Rust shell, with supervisor, Keychain and capability-gated commands;
  - the typed engine client, TanStack Query and the rAF-batched `/events` stream;
  - the Arrow worker, zustand stores and design tokens/primitives;
  - two mockup screens: `AssetWorkspace` and `SystemMonitor`.
- Each screen lives in `app/src/screens/<Screen>/`. Anything two screens use moves to `app/src/shared/`.
- Engine changes are small and listed per task. The engine already serves almost every route in design §6.

**Tech Stack:** Tauri 2, React 19, TypeScript strict, TanStack Query and TanStack Virtual, zustand, Radix, Lightweight Charts 5.3.0, cmdk (new), vitest, Playwright. Python engine (FastAPI) for the two small engine changes.

**Spec:** `docs/superpowers/specs/2026-12-02-quantora-phase1-design.md`. The parts this plan builds are:
- §7 Screens and Smoothness engineering;
- §2 Network modes;
- §6 API;
- §11 M6.

**Prior plan and rulings:**
- `docs/superpowers/plans/2026-12-03-phase1-app-shell.md` (B1). Its Global Constraints stay binding and are repeated below.
- `docs/superpowers/rulings/2026-12-03-phase1-app-shell-rulings.md`. Its "Carried to Plan B2" list is covered by the tasks marked ⟵B1.
- **Approved look:** `docs/design/asset-*.png` and `docs/design/system-*.png`, approved on 2026-12-04. Every new screen uses the same vocabulary:
  - quiet Night/Deep slate surfaces, hairline dividers, left-aligned on the 8 px grid;
  - Plex Condensed for tables, tabular figures and sentence case;
  - amber only for evidence and attention;
  - no grids of identical cards.

## Global Constraints

**Security (design §2)**
- The CSP is exactly `default-src 'self'; connect-src 'self' ipc: http://ipc.localhost http://127.0.0.1:* ws://127.0.0.1:*; style-src 'self' 'unsafe-inline'; img-src 'self' data:; font-src 'self'`.
- No remote origins: no CDN, no remote fonts, no analytics, no update checks.
- Secrets:
  - Secrets live only in the Keychain. The UI hands a key to the shell's `set_alpaca_key` command and then clears the input's state.
  - Key values never enter zustand, the query cache, logs, events or error text.
  - The shell's key commands report presence only.
- The engine token never goes in a URL or a log, and is never written to disk. Playwright traces stay off.
- UI calls to Tauri pass strings and numbers only.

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
  - Daylight comes from the same token names.
  - The colour-blind blue/orange swap replaces Rise/Fall.
  - WCAG AA everywhere: 4.5:1 for normal text, 3:1 for large text and UI marks.
- Type:
  - IBM Plex Sans for the UI and IBM Plex Sans Condensed for tables and axes.
  - Scale 12/13/15/18/24.
  - `tabular-nums` everywhere.
  - Sentence-case labels.
  - Monospace only in raw-data views.
- Motion:
  - 140 ms ease-out when panels open, and a spring for the drawer.
  - Motion only in response to the user.
  - `prefers-reduced-motion` is respected.
  - A visible focus ring on every control.
- Budgets, measured on `pnpm tauri build --debug`:
  - 60 fps panning and zooming 20k bars.
  - Input-to-response < 100 ms.
  - No main-thread task > 50 ms.
  - Shell visible ≤ 1 s.
  - First chart interactive ≤ 3 s.
- Data handling:
  - Arrow IPC is decoded only in the worker.
  - WS events are batched per animation frame.
  - Long lists (issues, tasks, egress log, coverage, symbol search) use TanStack Virtual.
- Copy:
  - Errors show the engine's `message` and `hint` verbatim.
  - Every empty state names the next action.
  - An action blocked by offline mode says what blocked it and offers to switch mode.
  - No exclamation marks, no apologies.
- Lightweight Charts keeps `attributionLogo: true`.

**Engine contract reminders (from the B1 final review)**
- `GET /tasks` returns `TaskPage{items,total}`, paged with `limit`/`offset`/`state`.
- `GET /issues` takes an optional `instrument_id`.
- Tauri command arguments are camelCased on the JS side (`keyId`, `secret`, `keyType`) and must be strings.

**Engine (unchanged rules)**
- Timestamps are epoch ms at every boundary, and `ts` is the bar's open time.
- The error shape is `{code, message, hint}`.
- Only `net/` reaches the network.
- After any engine change, run `make typegen`. `make typegen-check` must pass.

**Tooling**
- New dependencies are pinned exactly and recorded with their licence in `docs/DEPENDENCIES.md`. The only planned new one is `cmdk` (MIT).
- `make lint test e2e` must be pristine, with no warnings.
- Dev checks use `<repo>/.dev-data` (harness) or `<repo>/.dev-data-tauri` (debug build), never the real data folder.
- Commits use conventional messages (`feat(app): …`, `feat(engine): …`, `feat(shell): …`). Each ends with `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`.

## Review Focus

1. **A blocked action in offline mode.** Sync, a provider test, symbol refresh and watchlist sync must not fail silently.
   - The UI shows the engine's `network.blocked` message and hint.
   - It offers "Switch to Sync mode", which calls `PUT /settings/network-mode`.
   - Owned by Task 2 (`OfflineBlocked`), and tested in Task 7.
2. **Out-of-order responses while switching fast.** When the symbol or timeframe changes, or the user scrolls back quickly, a late response for the previous dataset must never render.
   - The previous chart stays visible until the new one arrives, with no blank flash.
   - Tested in Task 4.
3. **An engine restart in the middle of a flow.** If the engine restarts during an import that is awaiting confirmation, or while a key is being saved:
   - the flow shows that it was interrupted, never a stale success;
   - the task can be found again under Data → Sync jobs.
   - Tested in Task 8.
4. **Awkward import files.** Bad rows, a non-UTC timezone, and files over the confirm threshold.
   - The preview shows the column mapping and problems.
   - A large file needs the explicit confirm step (`awaiting_confirmation` → `POST /tasks/{id}/commit`).
   - Nothing commits without the user's say-so.
   - Tested in Task 8.
5. **Keyboard-only use.** Every screen, dialog and wizard step is reachable and operable by keyboard.
   - Dialogs trap focus and restore it on close.
   - Watchlist reordering has a keyboard path (Alt+↑/↓).
   - Tested in Task 6 (reorder) and Task 15 (the full sweep).

---

## File structure

```
app/src/
  shared/            instruments.ts settings.ts appearance.ts chartColors.ts RadioMenu.tsx icons.tsx
                     states.tsx (EmptyState, ErrorState, OfflineBlocked) ConfirmDialog.tsx time.ts
  screens/
    AssetWorkspace/  (existing) + window.ts (bar window merge/trim) layout.ts (per-asset layout store)
    Watchlists/      index.tsx WatchlistTable.tsx data.ts
    Data/            index.tsx Providers.tsx SyncJobs.tsx ImportWizard.tsx Export.tsx Coverage.tsx Issues.tsx
    SystemMonitor/   (existing)
    Settings/        index.tsx
    Onboarding/      index.tsx steps.tsx
    Dashboard/       index.tsx
  palette/           CommandPalette.tsx commands.ts
  engine/bars.decode.ts  (+ timezone shift)
app/src-tauri/src/   navigation.rs
engine/quantora_engine/api/routes/system.py  (+ pressure thresholds)
```

---

### Task 1: Shared module and live appearance ⟵B1

**Files:**
- Create: `app/src/shared/{instruments.ts, settings.ts, appearance.ts, chartColors.ts, RadioMenu.tsx, icons.tsx}` and `app/src/state/dataTab.ts`.
- Modify:
  - Move these out of `AssetWorkspace/` and `SystemMonitor/`: `useInstruments`, `useSettings`, `RadioMenu`, `Chevron`, `useChartColors`, `withAlpha`.
  - `app/src/main.tsx`.
- Test: `app/src/shared/appearance.test.ts`.

**Interfaces (produces):**
- `useSettings(): UseQueryResult<Settings>`.
- `useUpdateSettings(): UseMutationResult<Settings, EngineApiError, SettingsPatch>`. It invalidates `["settings"]` and `["systemStatus"]` on success. ⟵B1
- `useDataTab`, a zustand store in `app/src/state/dataTab.ts`: `{ tab: "providers"|"sync"|"import"|"export"|"coverage"|"issues", preset?: {instrumentId?: number}, importTaskId?: string, open(tab, preset?), setImportTask(id?) }`. Task 7 renders it, and Tasks 5, 9 and 12 call `open`.
- `useAppearance()`, mounted once in `main.tsx`. It applies `settings.theme` (`dark | daylight`) and `settings.updown` (`default | cb`) through the existing `applyAppearance`. Until settings load, it falls back to `prefers-color-scheme`.

- No Daylight flash at launch: `index.html` currently hard-codes the dark background. Mirror the last applied theme to `localStorage["quantora.theme"]` and apply it from a tiny inline-free module loaded first in `main.tsx` (CSP forbids inline scripts), before React renders.
- Extend the contrast test to cover the evidence marks and Rise/Fall text on raised and hover surfaces, and `--q-selection`, in both themes and both up/down modes.
- Avoid the double fetch on start (final review M7): on the first socket open after Ready, invalidate only queries whose `dataUpdatedAt` is older than the Ready moment.

- [ ] **Step 1: Tests.**
  - `stored daylight theme applies before first render`.
  - `marks and rise/fall meet AA on raised and hover surfaces`.
  - `first socket open after Ready does not refetch fresh queries`.
  - `appearance follows settings.theme and updown without reload`.
  - `appearance falls back to prefers-color-scheme before settings load`.
  - `settings mutation invalidates settings and systemStatus`.
  - Existing AssetWorkspace and SystemMonitor tests pass unchanged after the move.
- [ ] **Step 2:** RED → move and implement → GREEN (`pnpm -C app test`).
- [ ] **Step 3:** Commit `refactor(app): shared module and settings-driven appearance`.

### Task 2: Empty, error and offline-blocked states; confirm dialog; navigation policy ⟵B1

**Files:**
- Create:
  - `app/src/shared/states.tsx`
  - `app/src/shared/ConfirmDialog.tsx`
  - `app/src-tauri/src/navigation.rs`
- Modify: `app/src-tauri/src/lib.rs`.
- Test:
  - `app/src/shared/states.test.tsx`
  - the `navigation.rs` unit tests

**Interfaces (produces):**
- `<EmptyState title action? secondary? />`.
- `<ErrorState error={EngineApiError} retry? />`. It shows `message` and `hint` verbatim.
- `<OfflineBlocked error onSwitched? />`. It renders when `error.code === "network.blocked"`.
  - It shows the engine's message and hint.
  - Its button is labelled "Switch to Sync mode" and calls `PUT /settings/network-mode {mode:"sync"}`. On success it calls `onSwitched`.
- `isOfflineBlocked(e: unknown): boolean`.
- `<ConfirmDialog title body confirmLabel destructive? onConfirm />`, built on Radix Dialog.
  - It traps focus and restores focus on close.
  - The confirm button names the action (for example "Delete AAPL and its bars"), never "OK".
- Navigation policy, in `navigation.rs`: `fn allow_navigation(url: &Url) -> bool`.
  - It allows only the app's own origin: `tauri://localhost`, `http://tauri.localhost`, and the dev `http://localhost:1420`.
  - Every other navigation and every new-window request is refused and logged by host only.
  - It is wired with `on_navigation` and `on_new_window` (or the Tauri 2.13 equivalent; check with Context7).
  - Ruling: refuse, don't open externally. Phase 1 is local-only; the attribution logo stays visible but inert. Cost if wrong: add `tauri-plugin-opener` plus a confirm later.

- [ ] **Step 1: Tests.**
  - `ErrorState shows engine message and hint verbatim`.
  - `OfflineBlocked switches mode and calls onSwitched`.
  - `ConfirmDialog traps and restores focus`.
  - Rust tests:
    - `allow_navigation accepts app origins`;
    - `allow_navigation refuses https://www.tradingview.com/`;
    - `allow_navigation refuses file:// and data:`.
- [ ] **Step 2:** RED → implement → GREEN (`make test`).
- [ ] **Step 3:** Commit `feat(app): shared states, confirm dialog; feat(shell): refuse remote navigation`.

### Task 2a: Shell and engine hardening carried from B1 ⟵B1

**Files:**
- Modify: `app/src-tauri/src/{supervisor.rs, secrets.rs, lib.rs}`, `engine/quantora_engine/context.py`.
- Test: `app/src-tauri/tests/engine_supervisor.rs`, `app/src-tauri/src/secrets.rs` unit tests, `engine/tests/test_main_events.py`, `engine/tests/test_context.py`.

**Changes** (each from the B1 final review, `final-review.md` in the B1 ledger, copied into the rulings doc):
- **Restart from Ready (M3):** `restart()` emits `Starting` under the state lock and clears the shared connection *before* `stop_current()`, so screens go inert at once and `engine_connection` stops handing out the old port and token.
- **Quit during a restart (M8):** `shutdown()` sets `closed` and aborts the restart task before taking the `ops` lock, so quitting stays within 7 s.
- **Keychain reads (M4):** keep a key-change generation counter bumped by `set_alpaca_key` and `remove_alpaca_key`; the Ready path calls `sync_secrets` only if it moved during the start. One Keychain read per start.
- **Key write order (T8):** `set_alpaca_key` writes `key_type` last; `remove_alpaca_key` deletes it first; a failed replace must leave the previous key intact (write new values to temporaries or validate before deleting).
- **Engine start (T1):** wrap `prune_finished` in `ctx.start` in try/log, so an unexpected SQLite error cannot become a crash loop.
- **4403 on a real server (M9):** extend `test_main_events.py` with a foreign `Origin` on a spawned engine, asserting close 4403.

- [ ] **Step 1: Tests.**
  - Rust `restart from Ready emits Starting before stopping and clears the connection`.
  - Rust `shutdown during restart finishes within 7 s and leaves no engine`.
  - Rust `keychain read once per start when keys unchanged` (counting `MemoryStore`).
  - Rust `failed key replace keeps the old key`.
  - pytest `prune failure at start is logged, engine still starts`.
  - pytest `foreign Origin on real server closes 4403`.
- [ ] **Step 2:** RED → implement → GREEN (`make test`).
- [ ] **Step 3:** Commit `fix(shell): restart and quit ordering, one keychain read per start, safe key replace; fix(engine): guarded prune`.

### Task 3: Display timezone in the bars worker

**Files:**
- Modify: `app/src/engine/bars.decode.ts`, `bars.worker.ts`, `bars.ts`.
- Create: `app/src/shared/time.ts`.
- Test: `app/src/engine/bars.tz.test.ts`.

**Interfaces (produces):**
- `fetchBars(params, { tz: DisplayTz })` returns `BarsPage` with `tsDisplay: Float64Array` alongside the existing UTC `ts`.
  - `DisplayTz` is `"exchange" | "local" | "utc"`, from `settings.display_tz`.
  - The time zone `"exchange"` resolves to is `America/New_York` for equities and `UTC` for crypto. Use the instrument's `asset_class`.
- `zoneFor(tz: DisplayTz, assetClass: string): string`, in `time.ts`.
- `formatUtc(ms: number): string`, in `time.ts`.
- `formatInZone(ms: number, zone: string): string`, in `time.ts`.

**Algorithm (shift each bar by its own offset):**
- Compute `offsetMs(ts, zone)` per bar with `Intl.DateTimeFormat(…, {timeZone})` parts.
- Cache the offset per hour bucket, so 20k bars cost at most about 20k/24 `Intl` calls for 1h data and fewer for 1D.
- `tsDisplay = ts + offsetMs`.

- [ ] **Step 1: Tests.**
  - `exchange zone for equity is America/New_York and shifts by -5h in January, -4h in July`.
  - `DST transition day 2026-03-08 shifts bars before 07:00 UTC by -5h and after by -4h`.
  - `utc leaves ts unchanged`.
  - `20k 1h bars shift in < 50 ms inside the worker` (timed in the worker test harness).
- [ ] **Step 2:** RED → implement → GREEN.
- [ ] **Step 3:** Commit `feat(app): per-bar display timezone shift in the bars worker`.

### Task 4: Asset workspace — lazy loading, window, transitions, live updates

**Files:**
- Create: `app/src/screens/AssetWorkspace/window.ts`.
- Modify: `Chart.tsx`, `data.ts`, `index.tsx`.
- Test:
  - `window.test.ts`
  - extend `AssetWorkspace.test.tsx`

**Interfaces (produces):**
- `type BarWindow = { ts, tsDisplay, o, h, l, c, v, flags, source, tf, instrumentId }`. Everything is typed arrays.
- `mergeOlder(win, page, cap = 20_000): { win, prepended: number }`. It trims from the newest end when over the cap.
- `mergeNewer(win, page, cap = 20_000): { win, appended: number }`. It trims from the oldest end.
- `replaceRange(win, page): BarWindow`. Used for `data.updated` refreshes.

**Behaviour:**
- On `subscribeVisibleLogicalRangeChange`:
  - When the left edge is within 200 bars of the window start, fetch `before=<first ts>&limit=5000`.
  - When the right edge is within 200 bars of the window end and the window was trimmed, fetch `after=<last ts>&limit=5000`.
  - Only one fetch per direction is in flight at a time.
- After a prepend, shift the visible logical range by `prepended`, so the view does not move.
- On a `data.updated {instrument_id, tf, source, start_ts, end_ts}` event that overlaps the window, refetch `from/to` for that range only and apply `replaceRange`.
- Switching symbol or timeframe goes through `useTransition`:
  - the old chart stays visible until the new first page decodes;
  - a skeleton shows only on the very first load.
- Every response is tagged with a request key (`instrumentId|tf|source|sessions|tz`). A response whose key is not current is dropped. ← Review Focus 2.
- Remove the "Older bars load in the full build" note.
- `data.updated` also invalidates that dataset's coverage and issues queries, so the Evidence drawer and Data lists stay current (final review M1).
- Worker robustness, now that paging multiplies decodes (B1 T11): a pending entry is removed if `postMessage` throws; `onmessageerror` rejects the pending request; an aborted request is checked before decoding.

- [ ] **Step 1: Tests.**
  - `mergeOlder prepends and reports count`.
  - `mergeOlder trims newest beyond 20k`.
  - `mergeNewer trims oldest beyond 20k`.
  - `replaceRange swaps only overlapping bars`.
  - `stale response for previous symbol is dropped` (resolve the BTC request after switching to ETH; the chart holds ETH data).
  - `no blank frame between timeframes` (the old data stays rendered while the new request is pending).
  - `data.updated outside window does not refetch`.
  - `data.updated invalidates coverage and issues for that dataset`.
  - `postMessage failure rejects and leaves no pending entry`.
  - `aborted request is not decoded`.
- [ ] **Step 2:** RED → implement → GREEN.
- [ ] **Step 3:** Extend e2e: drag the chart left until an older page loads, and check that the first visible bar's ts moves back with no main-thread task > 50 ms.
- [ ] **Step 4:** Commit `feat(app): lazy scroll-back, 20k window and live range refresh`.

### Task 5: Asset workspace — source choice, layout per asset, empty-state actions

**Files:**
- Create: `app/src/screens/AssetWorkspace/layout.ts`.
- Modify: `EvidenceDrawer.tsx`, `Chart.tsx`, `index.tsx`, `Toolbar.tsx`.
- Test: `layout.test.ts`, plus extend `AssetWorkspace.test.tsx`.

**Interfaces (produces):**
- `useAssetLayout(instrumentId)` returns `{ drawerOpen, drawerWidth, volumeRatio, set }`.
  - Persisted with zustand `persist` to `localStorage` under `quantora.layout.v1`, keyed by instrument id.
  - Defaults: drawer open, 360 px, volume 0.22.
  - Clamps: drawer 280–520 px, volume 0.12–0.4.
- Splitters for the drawer and the volume pane are keyboard-operable (←/→ and ↑/↓ in 16 px or 0.02 steps).
- The source selector in the drawer calls `PUT /instruments/{id}/coverage/primary`, then invalidates coverage and bars.
- The empty state's actions become real:
  - "Sync {tf} for {symbol}" uses the timeframe on screen (the dataset's, else the toolbar's), not the settings default (B1 T14). It calls `POST /sync {instrument_ids:[id], timeframes:[tf]}`. In offline mode it renders `OfflineBlocked`.
  - "Import a file" opens Data → Import with the instrument preselected, via `useUi.setScreen("data")` plus `useDataTab.open("import", {instrumentId})` (Task 1).
- `useUi` gains `assetInstrumentId` and `assetTf`, so the selection survives leaving the screen.

- [ ] **Step 1: Tests.**
  - `layout persists per instrument and clamps`.
  - `splitter moves by keyboard`.
  - `choosing a source calls PUT coverage/primary and refetches`.
  - `empty-state sync posts /sync; offline shows OfflineBlocked`.
  - `selection survives leaving and returning to Asset`.
- [ ] **Step 2:** RED → implement → GREEN.
- [ ] **Step 3:** Commit `feat(app): primary source choice, per-asset layout, live empty-state actions`.

### Task 6: Watchlists screen

**Files:**
- Create: `app/src/screens/Watchlists/{index.tsx, WatchlistTable.tsx, data.ts}`.
- Modify: `app/src/shell/Layout.tsx` (mount).
- Test: `Watchlists.test.tsx`.

**Interfaces:**
- Consumes these routes:
  - `GET/POST /watchlists`;
  - `PATCH/DELETE /watchlists/{id}`;
  - `PUT /watchlists/order`;
  - `PUT /watchlists/{id}/items`;
  - `GET /instruments/search?q=`;
  - `POST /instruments`;
  - `POST /sync/watchlist/{id}`.
- Produces: `prefetchBars(instrumentId, tf)`, which Dashboard reuses. It warms the TanStack cache with the latest 5,000 bars on row hover or focus (after 150 ms).

**Behaviour:**
- **Lists:**
  - Shown down the left side, with create, rename (inline) and delete (`ConfirmDialog`).
  - Reorder by drag or by Alt+↑/↓ on a focused list. ← Review Focus 5
- **Table rows** (Plex Condensed, tabular): symbol, name, last close, % change in Rise/Fall, and freshness.
  - Freshness is "Updated 3 h ago" from `last_synced_at`.
  - Freshness is amber when older than 2× the timeframe or never synced.
- **Row actions:**
  - Enter opens the Asset screen on that instrument.
  - Delete removes it from the list.
- **Adding a symbol:** search the local symbol universe; picking an unknown symbol calls `POST /instruments` first.
- **"Sync list"** calls `POST /sync/watchlist/{id}`. In offline mode it renders `OfflineBlocked`.
- **Empty states:**
  - No lists: "No watchlists yet — Create a list".
  - Empty list: "This list is empty — Add a symbol".

- [ ] **Step 1: Tests.**
  - `create, rename, delete list`.
  - `Alt+ArrowUp reorders and PUTs order`.
  - `row shows change in rise/fall and stale freshness in amber`.
  - `hover prefetches bars once`.
  - `adding unknown symbol POSTs instrument then items`.
  - `sync list offline shows OfflineBlocked`.
  - pytest `watchlist stats fall back to the latest bar for crypto and bar-mode instruments` (B1 T2 test debt).
- [ ] **Step 2:** RED → implement → GREEN.
- [ ] **Step 3:** Commit `feat(app): watchlists screen`.

### Task 7: Data — Providers and Sync jobs tabs

**Files:**
- Create: `app/src/screens/Data/{index.tsx, Providers.tsx, SyncJobs.tsx}`.
- Create: `app/src/shared/AlpacaKeyForm.tsx` (Settings and Onboarding reuse it).
- Test: `Data.providers.test.tsx`, `Data.sync.test.tsx`.

**Interfaces:**
- Consumes `useDataTab` (Task 1); Data/index.tsx renders its tabs with Radix Tabs.
- Produces `<AlpacaKeyForm onSaved />`.
  - Fields: key ID, secret (password input) and key type (paper/live).
  - It calls the shell's `set_alpaca_key` with string arguments `{keyId, secret, keyType}`, clears both inputs immediately, then re-queries `alpaca_key_status` and `GET /providers`. ⟵B1
  - It re-queries key status after a failed save too. ⟵B1
  - "Remove key" calls `remove_alpaca_key` after a `ConfirmDialog`.
  - In the browser harness (where `isTauri()` is false) the form is disabled with the reason "Keys are saved by the desktop app".

**Behaviour:**
- **Providers tab**, per provider:
  - key present (never the value) and key type;
  - capabilities;
  - last error (code, time);
  - rate-limit state.
  - "Test connection" calls `POST /providers/{id}/test`. Offline gives `OfflineBlocked`; a missing key (409) shows the hint with a jump to the key form.
- **Sync jobs tab:**
  - A form: instruments (multi-select from instruments), timeframes (from the provider's capabilities) and an optional start date. Submit calls `POST /sync`.
  - Below it, a virtualised task list (`GET /tasks`, paged 100), live via `task.state` and `task.progress`, with pause, resume and cancel (Cancel goes through `ConfirmDialog`). ⟵B1
  - Task notes such as "Held: memory pressure" are shown under the row.

- [ ] **Step 1: Tests.**
  - `key form never stores the secret in state after save` (assert the store snapshot and the query cache contain no secret).
  - `failed save re-queries key status`.
  - `test connection offline shows OfflineBlocked; 409 shows hint`.
  - `sync form posts selected ids and timeframes`.
  - `cancel asks for confirmation`.
  - `task progress updates from events`.
- [ ] **Step 2:** RED → implement → GREEN.
- [ ] **Step 3:** Commit `feat(app): data providers and sync jobs`.

### Task 8: Data — Import wizard and Export

**Files:**
- Create: `app/src/screens/Data/{ImportWizard.tsx, Export.tsx}`.
- Test: `Data.import.test.tsx`, `Data.export.test.tsx`.

**Interfaces:**
- Consumes:
  - `POST /import/preview` → `ImportPreview{columns, dtypes, rows, size_bytes, suggested_mapping}`;
  - `POST /import` with `ImportSpec{path, instrument_id, tf, mapping, tz, ts_unit, confirm_large}`;
  - the task states `awaiting_confirmation` and `POST /tasks/{id}/commit`;
  - `POST /export` with `ExportSpec{instrument_id, tf, source, start, end, fmt, dest}`;
  - the dialog plugin's `open` and `save` (paths are strings).

**Behaviour:**
- The import wizard has four steps:
  1. **File:** native open dialog, CSV or Parquet.
  2. **Preview:** the first rows, the column mapping (editable and prefilled from `suggested_mapping`), timezone (default UTC), timestamp unit, instrument and timeframe.
  3. **Validate:**
     - Submit `POST /import`.
     - If the task enters `awaiting_confirmation`, show the engine's note (rows, size, issues found) and "Import N rows".
     - The commit only runs on that click. ← Review Focus 4
  4. **Result:** rows written, issues flagged (link to Issues filtered to this import's source), and the new `import:<file>` dataset.
- The wizard keeps `taskId` in `useDataTab`.
  - If the engine restarts, the step shows "The engine restarted during this import" with "Open sync jobs". ← Review Focus 3
  - It never shows a stale success.
- **Export:** instrument, timeframe, source, range, format (CSV/Parquet), then a native save dialog, `POST /export` and progress. When done, show the path.

- [ ] **Step 1: Tests.**
  - `mapping prefilled from suggested_mapping and editable`.
  - `large file waits for explicit Import N rows before commit`.
  - `engine restart mid-wizard shows interrupted state, not success`.
  - `export posts the chosen spec and shows the written path`.
- [ ] **Step 2:** RED → implement → GREEN.
- [ ] **Step 3:** Commit `feat(app): import wizard with confirm step, and export`.

### Task 9: Data — Coverage table and Issues browser

**Files:**
- Create: `app/src/screens/Data/{Coverage.tsx, Issues.tsx}`.
- Test: `Data.coverage.test.tsx`, `Data.issues.test.tsx`.

**Behaviour:**
- **Coverage** (`GET /coverage`, paged, virtualised):
  - Columns: instrument, timeframe, source (Primary badge), evidence kind, range, bar count, last synced, and last error.
  - Clicking a row opens Asset on that dataset.
- **Issues** (`GET /issues`, paged, virtualised):
  - Filters: instrument, timeframe, source and kind.
  - Kind is marked with the same amber glyphs the chart uses.
  - Clicking a row opens Asset scrolled to that `ts`, using `from/to` around it.

- [ ] **Step 1: Tests.**
  - `coverage renders 5k rows virtualised (DOM rows < 60)`.
  - `issues filter by kind queries engine`.
  - `issue row opens asset at ts`.
- [ ] **Step 2:** RED → implement → GREEN.
- [ ] **Step 3:** Commit `feat(app): coverage table and issues browser`.

### Task 10: System monitor — engine thresholds and live egress ⟵B1

**Files:**
- Modify:
  - `engine/quantora_engine/api/routes/system.py`, plus its response model.
  - `app/src/screens/SystemMonitor/{Pressure.tsx, Egress.tsx}`.
- Test:
  - `engine/tests/api/test_system.py`;
  - `SystemMonitor.test.tsx`.

**Interfaces:**
- `/system/status.pressure` gains `thresholds: {swap_elevated, swap_critical, compressed_elevated, pageout_elevated, pageout_critical}`, taken from `resources/pressure.py` (bytes and pages/s).
- The UI drops its copied constants.
- The egress log refetches `GET /audit?kind=egress&limit=20` every 5 s while the Network section is on screen (IntersectionObserver), and on `engine.notice`.

- [ ] **Step 1: Tests.**
  - pytest `status exposes pressure thresholds equal to pressure.py constants`.
  - vitest `gauges use engine thresholds`.
  - vitest `egress refetches only while visible`.
- [ ] **Step 2:** RED → implement → `make typegen` → GREEN.
- [ ] **Step 3:** Commit `feat(engine): expose pressure thresholds; feat(app): live egress log`.

### Task 11: Settings screen

**Files:**
- Create: `app/src/screens/Settings/index.tsx`.
- Test: `Settings.test.tsx`.

**Behaviour.** Sections in one column, each saving through `useUpdateSettings`:
- **Appearance:** theme (Dark/Daylight) and up/down colours (Standard / Colour-blind safe), with a live preview chip.
- **Chart:** display timezone (Exchange time / Local / UTC), default timeframe and sessions (Regular / Extended).
- **Resources:** profile override (Automatic / Economy / Balanced / Performance), the same control as System.
- **Network:**
  - The mode (Offline / Sync / Hybrid) with one-line explanations.
  - Switching to Offline while tasks run asks first: "Stop network tasks and go offline". They become interrupted.
- **Provider keys:** `AlpacaKeyForm`.
- **Privacy:** audit retention in days (7–365).

Each save shows the engine error inline on failure.

- [ ] **Step 1: Tests.**
  - `theme change applies immediately and persists`.
  - `going offline with running tasks asks first`.
  - `retention outside 7–365 is refused before sending`.
  - `profile override calls PUT /settings/profile`.
- [ ] **Step 2:** RED → implement → GREEN.
- [ ] **Step 3:** Commit `feat(app): settings screen`.

### Task 12: Onboarding

**Files:**
- Create: `app/src/screens/Onboarding/{index.tsx, steps.tsx}`.
- Modify: `app/src/shell/Layout.tsx`. Show onboarding instead of the rail screens while `settings.onboarded === false`.
- Test: `Onboarding.test.tsx`.

**Steps** (design §7 order; Back and Next; Esc does nothing):
1. **Welcome:** explains the three network modes in plain words.
2. **Mode:** default Offline.
3. **Alpaca key:** optional; uses `AlpacaKeyForm`; "Skip for now".
4. **Profile:** suggested profile with the hardware it is based on (`/system/hardware`), with an override.
5. **First symbol:**
   - In Sync mode: search, add, and optionally "Sync 1D now".
   - In Offline mode: "Import a file" opens the import wizard after onboarding ends.

"Finish" calls `PUT /settings {onboarded:true}` and opens the Asset screen on the chosen symbol, or the Dashboard if none was chosen.

- [ ] **Step 1: Tests.**
  - `fresh settings show onboarding`.
  - `defaults to Offline`.
  - `skip key and finish sets onboarded`.
  - `offline path offers import`.
  - `every step operable by keyboard`.
- [ ] **Step 2:** RED → implement → GREEN.
- [ ] **Step 3:** Commit `feat(app): first-run onboarding`.

### Task 13: Dashboard

**Files:**
- Create: `app/src/screens/Dashboard/index.tsx`.
- Test: `Dashboard.test.tsx`.

**Behaviour** (no grid of identical cards; one reading column plus a narrow side column):
- **Watchlist summary:** the first list's rows, compact, with hover prefetch (`prefetchBars`).
- **Data freshness:**
  - Datasets older than 2× their timeframe, in amber, with "Sync now".
  - Offline gives `OfflineBlocked`.
- **Recent tasks:** the last 5.
- **Pressure state:** one line.
- **"Markets you follow":** ETFs from the user's instruments whose symbol is in SPY, QQQ, XLK, XLF, XLE, XLV, XLY, XLP, XLI, XLU, XLB, XLRE, XLC.
  - Each shows the last close and % change, labelled "ETFs you follow (SPY, QQQ, sector SPDRs)".
  - The empty state is "Add SPY or a sector ETF to see markets here".
- **First-launch empty state:** "No watchlists yet — Add a symbol".

- [ ] **Step 1: Tests.**
  - `stale datasets listed in amber with Sync now`.
  - `markets section shows only followed ETFs`.
  - `empty dashboard names next action`.
- [ ] **Step 2:** RED → implement → GREEN.
- [ ] **Step 3:** Commit `feat(app): dashboard`.

### Task 14: ⌘K command palette

**Files:**
- Create: `app/src/palette/{CommandPalette.tsx, commands.ts}`.
- Modify: `main.tsx` (global shortcut), `Toolbar.tsx` (replace the placeholder).
- Add dependency: `cmdk`, latest 1.x, exact pin, MIT. Record it in DEPENDENCIES.md.
- Test: `palette.test.tsx`.

**Interfaces:**
- `commands(ctx): Command[]`, where `Command = { id, label, group, keywords?, run(): void | Promise<void> }`. Groups are:
  - **Go to:** every screen.
  - **Symbols:** instrument search via `/instruments/search`, debounced 120 ms; picking one opens Asset.
  - **Timeframe:** on Asset only.
  - **Actions:** "Sync {symbol} {tf}", "Import a file", "Export…".
  - **Mode:** switch network mode, with the same offline confirm as Settings.
  - **Appearance:** toggle theme and colour-blind colours.
- ⌘K opens the palette and Esc closes it. Focus returns to where it was.

- [ ] **Step 1: Tests.**
  - `cmd+k opens and esc restores focus`.
  - `typing a symbol searches engine and opens asset`.
  - `timeframe group only on asset`.
  - `switch to offline from palette asks when tasks run`.
- [ ] **Step 2:** RED → implement → GREEN.
- [ ] **Step 3:** Commit `feat(app): command palette`.

### Task 15: Keyboard sweep, dev data for edge states, M6 exit

**Files:**
- Modify:
  - `app/scripts/seed-dev-data.mjs` and `app/scripts/seed_equity_instrument.py`:
    - add a `demo:DEMO` 30m dataset of 3 regular sessions, so derived 1h exists and `bars.rth_only` is reachable;
    - add one gap and one zero-volume bar in an import fixture.
  - `app/e2e/*.spec.ts`.
  - `docs/PROGRESS.md`, `docs/KNOWN_LIMITATIONS.md`.
- Test: `app/e2e/keyboard.spec.ts`, `app/e2e/screens.spec.ts`.

- [ ] **Step 1: Tests.**
  - e2e `every screen reachable by keyboard only`. Starting from the rail, Tab and arrow keys reach every rail item, and each screen's primary control is focusable and has a visible focus ring (computed outline width > 0).
  - e2e `rth_only disables extended toggle with engine hint` on DEMO 1h.
  - e2e `gap band and missing-volume band render on DEMO`.
  - e2e smoke for each new screen, with no console errors.
  - vitest `smoke: dist/assets has no remote URL outside the allowlist` (extend the B1 `index.html` scan to `dist/assets/*.js`; allowlist `https://www.tradingview.com` for the attribution and `https://react.dev/errors`).
  - vitest `locked extended toggle keeps aria-describedby on the hint while its tooltip is open`.
- [ ] **Step 2:** `make lint test e2e` is pristine. Re-shoot screenshots for both themes into `docs/design/` (asset, system, watchlists, data, settings, dashboard, onboarding) and compare them against the approved asset and system look.
- [ ] **Step 3:** Run `pnpm -C app tauri build --debug` against `.dev-data-tauri`:
  - launch timings within budget, using the B1 launch marks;
  - `lsof` shows loopback only while offline;
  - attribution logo click is refused (log line, no navigation).
- [ ] **Step 4:** Ask the owner for a short VoiceOver pass over Asset, Watchlists and the import wizard (it can't be automated here); record the result.
- [ ] **Step 5:** Update PROGRESS.md: M6 done, with the exit checks. Commit `docs: M6 screens done`.

---

## Self-review notes

- **Spec coverage, §7 Screens:**

  | Spec item | Task |
  |---|---|
  | Onboarding | 12 |
  | Asset (worker, lazy loading, primitives, Evidence) | 3, 4, 5 |
  | Watchlists | 6 |
  | Data (providers, sync, wizard, export, coverage, issues) | 7, 8, 9 |
  | System monitor | 10 |
  | Settings | 11 |
  | Dashboard | 13 |
  | ⌘K | 14 |
  | Empty and error states | 2, plus every screen |
  | Offline offer-to-switch | 2, 7 |

- **Spec coverage, smoothness:**

  | Spec item | Task |
  |---|---|
  | Lazy loading and range shift | 4 |
  | 20k cap | 4 |
  | `data.updated` range refresh | 4 |
  | Display timezone | 3 |
  | `useTransition` | 4 |
  | Hover prefetch | 6 |
  | Virtualised lists | 7, 9 |
  | Resizable panes saved per asset | 5 |

- **Carried from B1 (incl. the final review's list):** shell and engine hardening (2a); double fetch, Daylight flash, surface contrast (1); `data.updated` → coverage/issues and worker robustness (4); remote-URL scan and tooltip a11y (15); shared helpers (1); settings invalidation (1); key re-query after failure (7); navigation policy (2); Cancel confirm (7); thresholds from engine (10); live egress (10); theme switch (1, 11); seeded rth_only and gap (15).
- **Exit check (M6):** vitest for transforms and stores (Tasks 3, 4, 5); keyboard-only reachability (Task 15).
- **Out of scope (Plan C / M7):** the full §12 run, pressure calibration and 20k-bar fps traces.
- **Names used across tasks:** `useSettings`, `useUpdateSettings`, `useAppearance`, `EmptyState`, `ErrorState`, `OfflineBlocked`, `isOfflineBlocked`, `ConfirmDialog`, `allow_navigation`, `DisplayTz`, `zoneFor`, `BarWindow`, `mergeOlder`, `mergeNewer`, `replaceRange`, `useAssetLayout`, `prefetchBars`, `useDataTab`, `AlpacaKeyForm`, `commands`.
