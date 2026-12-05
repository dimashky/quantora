# Plan C: Steady-family restyle and M7 verification

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task by task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Give Quantora Steady's look through its shared tokens, then run the Phase 1 verification (design §12) in full and tick every row of the §13 traceability table with evidence.

**Architecture:**
- All styling reads the `--q-*` custom properties in `app/src/design/theme.css`, which mirror `app/src/design/tokens.ts`. A test keeps the two in step, and `contrast.test.ts` pins WCAG AA.
- The restyle (Tasks 1 to 5) changes those values, adds Steady's shape and motion tokens, and moves the few raw values in screen CSS onto them. No screen layout or behaviour changes.
- M7 (Tasks 6 to 11) fixes the carried items, adds the one missing tool (a memory ballast), runs the §12 checks, and records the evidence in `docs/VERIFICATION.md`.

**Tech stack:**
- App: React 19, plain CSS custom properties (no Tailwind), Vitest, Playwright, and Tauri 2 (Rust) for the window background.
- Engine: Python 3.12 with uv, used for the ballast and the verification runs.

**Specs:**
- [Steady-family restyle](../specs/2026-12-05-steady-family-restyle-design.md): binding for colour, type, shape and motion.
- [Phase 1 design](../specs/2026-12-02-quantora-phase1-design.md): binding for everything else. §12 is the verification and §13 the traceability table.

**Branch:** `feat/phase1-m7`, from `main`.

## Global Constraints

**Colour** (dark / Daylight):

| Token | Dark | Daylight |
|---|---|---|
| night | `#101011` | `#f6f6f7` |
| deepSlate | `#151516` | `#ffffff` |
| raised | `#1d1d1f` | `#efeff1` |
| hairline | `#2a2a2d` | `#e3e3e6` |
| mist | `#a3a3a3` | `#5f5f66` |
| snow | `#fafafa` | `#111113` |
| rise | `#4ade80` | `#0b7a47` |
| fall | `#ff6b6b` | `#c0392b` |
| amber | `#ff9f0a` | `#96630a` |
| primary | `#0ddd8d` | `#0ddd8d` |
| onPrimary | `#06281b` | `#06281b` |
| accent | `#31d495` | `#0a7a50` |
| accentSoft | `#0f2a22` | `#e1f6ec` |

- `hover` is one step past `raised`: about `#242427` dark and `#e8e8eb` Daylight. The builder picks the exact value, kept AA.
- Mint is never "up". Rise and fall are used only for market direction; primary and accent only for controls. Amber means only evidence and attention.
- Focus is a 2 px `accent` ring, offset 2 px.
- **Glow:** `rgb(13 221 141 / 0.075)` dark, `rgb(13 221 141 / 0.09)` Daylight. It sits behind the header only, never behind the chart plot.
- The rail stays dark in both themes (`data-theme="dark"` on `.q-rail-body`), now graphite `#151516`.

**Font and type scale:**
- Font: Geist Variable (`@fontsource-variable/geist`, OFL), bundled. The Plex packages are removed. Monospace stays only for raw data. `tabular-nums` everywhere.
- Type scale: 12 / 14 / 16 / 20 / 28, mapped 13→14, 15→16, 18→20, 24→28. Tables and axes use 12 or 14.

**Shape and elevation:**
- Radii: control 10 px, card 12 px, sheet 20 px, pill 9999 px.
- Card highlight: `inset 0 1px 0 <highlight>`, where highlight is `rgb(255 255 255 / 0.06)` dark and `rgb(255 255 255 / 0.7)` Daylight.
- Pop: the card highlight plus `0 16px 40px -20px <shadow>`, where shadow is `rgb(0 0 0 / 0.8)` dark and `rgb(16 16 20 / 0.14)` Daylight.
- Scrim: `rgb(0 0 0 / 0.65)` dark, `rgb(16 16 20 / 0.45)` Daylight.
- Selected rows: a 3 px start-edge bar in `primary`.

**Motion** (curves copied exactly from Steady's `src/index.css`):
- Durations: fast 100, base 160, slow 320, sheet 520 ms. Panels use base; the Evidence drawer uses slow on the sheet curve.
- Curves:
  - settle `cubic-bezier(0.23, 1, 0.32, 1)`
  - sheet `cubic-bezier(0.32, 0.72, 0, 1)`
  - pop and spring: the `linear(...)` lists verbatim.
- Press: scale 0.97 on `:active`.
- Reduced motion: no animation and no press scale.

**Unchanged from the Phase 1 design:**
- Data: no remote fetch of any kind. The CSP is unchanged, and the bundle's remote-URL check must pass.
- Smoothness budgets:
  - 60 fps while panning and zooming 20k bars.
  - Under 100 ms from input to response.
  - No main-thread task over 50 ms.
  - Shell visible ≤ 1 s and first chart interactive ≤ 3 s after launch.
  - All measured on `pnpm tauri build --debug`.
- Memory budget on Economy: engine `phys_footprint` ≤ 2.5 GB, DuckDB ≤ 1 GB.

**Process:**
- Never run against `~/Library/Application Support/Quantora`. Use `.dev-data`, `.dev-data-tauri`, `.dev-data-onboarding` or a tmp folder.
- Never ask for, read or handle the owner's Alpaca key. Never approve a Keychain or permission prompt.
- `make lint test e2e` is clean, with no warnings, at the end of every task.

## Review Focus

1. **Colour-blind mode:** amber marks drawn next to the orange fall (`#ee6f2d`, `#c2410c`) must stay distinguishable. Test in Task 1.
2. **Daylight with the dark rail:** the new tokens (primary, accent, accentSoft, glow, highlight) must be declared under `[data-theme="dark"]` too, not only `:root`. Otherwise the rail shows Daylight's accent on graphite. Test in Task 1.
3. **Mint as text:** `accent` used as text or link colour on every Daylight text surface must meet 4.5:1. `primary` (`#0ddd8d`) never appears as text on Daylight. Test in Task 1.
4. **No flash at launch:** the native window background and `index.html`'s pre-paint background must match the new `night`/`deepSlate`, so no navy frame shows before React paints. Test in Task 1.
5. **Canvas fonts:** the chart and memory-chart canvases name Geist in their font string and repaint once it loads; otherwise the axes stay in a fallback font. Test in Task 2.

---

### Task 1: Colour tokens

**Files:**
- Modify:
  - `app/src/design/tokens.ts`
  - `app/src/design/theme.css`
  - `app/src/shared/chartColors.ts`
  - `app/index.html:12`
  - `app/src-tauri/src/window.rs:16-42`
- Test:
  - `app/src/design/contrast.test.ts`
  - `app/src/design/cssScope.test.ts`
  - the `window.rs` unit tests

**Interfaces:**
- Produces:
  - `ColorTokens` gains `primary`, `onPrimary`, `accent` and `accentSoft` (and `cssVarName` maps them to `--q-primary` and so on).
  - `theme.css` gains `--q-primary`, `--q-on-primary`, `--q-accent`, `--q-accent-soft`, `--q-glow`, `--q-highlight`, `--q-shadow`, `--q-scrim` and `--q-selection` in both theme blocks.

- [ ] **Step 1: Write the failing tests** in `contrast.test.ts`:
  - `"dark and daylight carry the Steady values"`: `expect(tokens.dark).toMatchObject({ night: "#101011", deepSlate: "#151516", rise: "#4ade80", fall: "#ff6b6b", amber: "#ff9f0a", primary: "#0ddd8d", accent: "#31d495" })`, and the Daylight row from Global Constraints.
  - `"accent is AA text on every text surface"`: for each theme and each `TEXT_SURFACES` entry, `contrast(accent, surface) >= 4.5`.
  - `"onPrimary is AA on primary"`: `contrast("#06281b", "#0ddd8d") >= 4.5`.
  - `"amber stays apart from the colour-blind fall"`: for each theme, the OKLCH hue difference between `amber` and `cbSafe[theme].fall` is ≥ 25°, or their contrast ratio is ≥ 1.5. Add `oklchHue(hex): number` to `contrast.ts`.
  - The existing rise/fall/amber text tests run unchanged against the new values. Move `riseText`, `fallText` and `amberText` only as far as they require.

- [ ] **Step 2: Write the failing tests** in `cssScope.test.ts`:
  - `"every colour token is declared for dark, daylight and the root"`: each `cssVarName(token)` of `ColorTokens`, plus `--q-glow`, `--q-highlight`, `--q-shadow`, `--q-scrim` and `--q-selection`, appears in the `:root, [data-theme="dark"]` block and in the `[data-theme="daylight"]` block, with the values from `tokens.ts`.
  - `"focus ring is accent"`: the `:focus-visible` rule's outline uses `var(--q-accent)`.

- [ ] **Step 3: Run the tests and confirm they fail**

  Run: `pnpm -C app exec vitest run src/design`

  Expected: FAIL on the new tokens.

- [ ] **Step 4: Implement the new token values**
  - Set the values in `tokens.ts` and `theme.css`.
  - Point the focus ring at `--q-accent`.
  - Add `primary` and `accent` to `chartColors.ts`'s `TOKENS`.
  - Set `index.html`'s pre-paint background to `#101011`.
  - In `window.rs`, rename `DEEP_SLATE` to `RAIL_GRAPHITE = #151516` and update its doc comment.
  - Add a Rust unit test, `rail_background_is_graphite`, that asserts the constant's RGBA is `(0x15, 0x15, 0x16, 0xff)`.
  - Replace every `var(--q-amber)` used for **focus or selection** in screen CSS with `--q-accent`. Leave evidence and data-quality marks on amber. A grep for `q-amber` afterwards must show only evidence, issue and provenance selectors.

- [ ] **Step 5: Run the tests and confirm they pass**

  Run: `make lint test`

  Expected: clean.

- [ ] **Step 6: Commit** with the message `feat(app): Steady colour tokens`.

### Task 2: Geist and the type scale

**Files:**
- Modify:
  - `app/package.json`, `app/pnpm-lock.yaml`
  - `app/src/design/fonts.css`
  - `app/src/design/theme.css` (font and text tokens)
  - `app/src/design/tokens.ts` (`TYPE_SCALE`)
  - every CSS file that uses `--q-text-13|15|18|24` or `--q-leading-*`
  - `app/src/screens/AssetWorkspace/Chart.tsx:72`
  - `app/src/screens/SystemMonitor/MemoryChart.tsx:53`
  - `docs/DEPENDENCIES.md`
- Test:
  - `app/src/design/cssScope.test.ts`
  - `app/src/screens/AssetWorkspace/Chart.test.tsx` (or wherever the chart options are tested)

**Interfaces:**
- Produces:
  - `--q-text-12|14|16|20|28` with `--q-leading-12|14|16|20|28` (16 / 20 / 24 / 28 / 34 px).
  - `TYPE_SCALE = [12, 14, 16, 20, 28]`.
  - `--q-font-ui` and `--q-font-data` are both `"Geist Variable", -apple-system, system-ui, sans-serif`.
  - `CANVAS_FONT` exported from `app/src/shared/chartColors.ts`, used by both charts.

- [ ] **Step 1: Write the failing tests:**
  - `"type scale is Steady's"`: `TYPE_SCALE` equals `[12,14,16,20,28]`, and `theme.css` declares exactly those `--q-text-*` names.
  - `"no old type tokens remain"`: no CSS file under `app/src` contains `--q-text-13`, `-15`, `-18` or `-24`.
  - `"canvas font is Geist"`: `CANVAS_FONT.startsWith('"Geist Variable"')`, and the chart's `layout.fontFamily` equals it.

- [ ] **Step 2: Run the tests and confirm they fail**

  Run: `pnpm -C app exec vitest run src/design src/screens/AssetWorkspace`

  Expected: FAIL.

- [ ] **Step 3: Implement the font and scale change**
  - Run `pnpm -C app add @fontsource-variable/geist@5.3.0` (the version Steady pins) and remove the two Plex packages.
  - `fonts.css` imports `@fontsource-variable/geist/wght.css`.
  - Rename the scale tokens following the mapping in Global Constraints and update every usage.
  - Chart axes and tables keep `--q-text-12`. The body default becomes `--q-text-14`.
  - Both canvases use `CANVAS_FONT` and keep their existing repaint-on-`document.fonts.ready`. Update the comment there, which says Plex.
  - In `docs/DEPENDENCIES.md`, replace the Plex rows with Geist (OFL-1.1).

- [ ] **Step 4: Run the checks**

  Run: `make lint test e2e`

  Expected: clean, and the e2e bundle check finds no remote URL.

- [ ] **Step 5: Commit** with the message `feat(app): Geist and Steady's type scale`.

### Task 3: Shape, elevation and glow

**Files:**
- Modify:
  - `app/src/design/theme.css`
  - `app/src/design/primitives/primitives.css`
  - `app/src/shell/shell.css`
  - screen CSS files with raw radii: `asset.css:142,164,415,536,556`, `primitives.css:105,329`, `shell.css:98`
- Test: `app/src/design/cssScope.test.ts`

**Interfaces:**
- Produces: `--q-radius-control` (10px), `--q-radius-card` (12px), `--q-radius-sheet` (20px) and `--q-radius-pill` (9999px), replacing `--q-radius-s|m|l`. Also `--q-elev-card` and `--q-elev-pop`.

- [ ] **Step 1: Write the failing tests:**
  - `"radii are tokens"`: no CSS file under `app/src` has `border-radius:` with a px value other than `0`, `1px`, `2px` or `3px` (hairline marks and indicator bars), `50%`, or a `var(--q-radius-*)`. The old `--q-radius-s|m|l` names are gone.
  - `"floating surfaces use the pop elevation"`: the rules for `.q-menu`, `.q-dialog`, the palette and toasts include `var(--q-elev-pop)`. Use the class names already in `primitives.css` and the palette CSS.

- [ ] **Step 2: Run the tests and confirm they fail.**

- [ ] **Step 3: Implement the shape tokens**
  - Map controls (buttons, inputs, toggles, rail items) to `--q-radius-control`, and panels, cards and the Evidence drawer to `--q-radius-card`.
  - Map dialogs and the palette to `--q-radius-sheet`, and badges and status pills to `--q-radius-pill`.
  - Panels get `--q-elev-card`; menus, dialogs, the palette and toasts get `--q-elev-pop`.
  - Selected rows (watchlist, task list, issues and the active rail item) get `box-shadow: inset 3px 0 0 var(--q-primary)`. This replaces their current selected marker.
  - Glow: the page header area (`.q-shell-main`'s top bar, not the chart region) gets `background: radial-gradient(60rem 26rem at 50% -10rem, var(--q-glow), transparent 70%) top / 100% 36rem no-repeat`. The chart pane keeps a solid `var(--q-night)`.

- [ ] **Step 4: Check by eye.** Run `make dev-web`, then open the Asset and Watchlists screens in the browser pane in both themes. Expected: the glow is visible only above the chart, and the selected row shows the mint bar.

- [ ] **Step 5: Run `make lint test e2e` and commit** with the message `feat(app): Steady shapes, elevation and glow`.

### Task 4: Motion

**Files:**
- Modify:
  - `app/src/design/theme.css`
  - `app/src/design/tokens.ts` (`MOTION`)
  - `app/src/design/primitives/{Button,Toggle,Menu,Dialog}.tsx` and `primitives.css`
  - `app/src/shell/Rail.tsx` and `shell.css`
  - row components in Watchlists, Data and System that are pressable
  - the toast host and the palette CSS
  - `app/src/screens/AssetWorkspace/asset.css` (drawer)
- Test:
  - `app/src/design/primitives.test.tsx`
  - `app/src/design/cssScope.test.ts`

**Interfaces:**
- Produces:
  - `MOTION = { fastMs: 100, baseMs: 160, slowMs: 320, sheetMs: 520 } as const`, replacing `panelMs` and `drawerMs`; update every reader.
  - CSS tokens `--q-dur-fast|base|slow|sheet` and `--q-ease-settle|sheet|pop|spring`, replacing `--q-ease-out`, `--q-duration-panel` and `--q-duration-drawer`.
  - The class `.q-press`.

- [ ] **Step 1: Write the failing tests:**
  - `"Button, Toggle and rail items are pressable"`: the rendered element has class `q-press`.
  - `"press dips to 0.97 and springs back"`: `.q-press:active` sets `scale: 0.97`, and `.q-press`'s `transition-timing-function` lists `var(--q-ease-spring)` first.
  - `"reduced motion removes the press"`: inside `@media (prefers-reduced-motion: reduce)`, `.q-press:active` sets `scale: none`.
  - `"old motion tokens are gone"`: no CSS under `app/src` references `--q-ease-out`, `--q-duration-panel` or `--q-duration-drawer`.
  - `"curves are Steady's"`: `theme.css`'s `--q-ease-spring` and `--q-ease-pop` `linear()` lists equal Steady's (copy the two strings into the test as constants).

- [ ] **Step 2: Run the tests and confirm they fail.**

- [ ] **Step 3: Implement the motion tokens**
  - Copy Steady's `press` utility into plain CSS as `.q-press`, with the same property, duration and timing lists.
  - Apply it to buttons, toggles, rail items and clickable rows. Never apply it to the chart or canvas elements.
  - Keyframes, each with its Steady timing:
    - `q-toast-in`: 8 px up and fade, at base on settle.
    - `q-dialog-in` and `q-dialog-out`: copied from Steady's `dialog-in` and `dialog-out`, used by the Dialog and the palette.
    - The Evidence drawer opens on the sheet curve at slow.
    - `q-shimmer`: 1.8 s, used by the existing loading skeletons.
  - Extend the reduced-motion block so it removes the press scale as well.

- [ ] **Step 4: Check by eye.** In `make dev-web`, press buttons, open ⌘K, open the Evidence drawer and trigger a toast. Then turn on reduced motion (macOS Accessibility → Display) and check that nothing moves.

- [ ] **Step 5: Run `make lint test e2e` and commit** with the message `feat(app): Steady motion`.

### Task 5: Screenshots, records and the look gate

**Files:**
- Modify:
  - `docs/design/*.png` (all 14)
  - `docs/superpowers/specs/2026-12-02-quantora-phase1-design.md` §7
  - `docs/adr/006-*.md`
  - `docs/PROGRESS.md`
- Create: `docs/superpowers/rulings/2026-12-05-phase1-restyle-and-verification-rulings.md`

- [ ] **Step 1: Retake the screenshots**

  ```bash
  QUANTORA_SCREENSHOTS=1 pnpm -C app exec playwright test screenshots
  ```

  Then run it again with `QUANTORA_HARNESS_DATA=onboarding`. Expected: 14 updated PNGs, including onboarding (this is the stale onboarding re-shoot carried from B2).
- [ ] **Step 2: Record the change**
  - Add one line at the top of design §7: "Colour, type, shape and motion are amended by `2026-12-05-steady-family-restyle-design.md`."
  - Add a "Superseded in part" note to ADR 006 with the same pointer.
  - Start the rulings file with the restyle's rulings.
- [ ] **Step 3: Build the debug app** with `make app-debug`, then launch the bundle on `.dev-data-tauri`.
- [ ] **Step 4: Owner look gate.** Stop and ask the owner to approve the look in the app and the screenshots. Fix requests go in before Task 6.
- [ ] **Step 5: Commit** with the message `docs: restyle screenshots and records`.

### Task 6: Carried fixes

**Files:**
- Modify:
  - `Makefile` (test target)
  - `app/src/screens/Data/when.ts`
  - `app/src/palette/*` (symbol list End key)
  - `app/src/screens/Watchlists/*` (focus after deleting a list that isn't selected)
- Test: the matching `*.test.ts(x)` files

- [ ] **Step 1: Write the failing tests:**
  - `"zonesFor passes the timeframe"`: `zonesFor(rows, "1D")` calls `zoneFor` with `"1D"`.
  - `"End reaches the last symbol"`: in the palette symbol list with 500 symbols, pressing End selects the 500th.
  - `"deleting an unselected list keeps one roving tab stop"`: after deleting list B while A is selected, exactly one list item has `tabIndex=0`, and it is A.
- [ ] **Step 2: Run the tests and confirm they fail, then implement the fixes.**
- [ ] **Step 3: Separate the cargo test build.** In the Makefile, `cargo test` runs with `CARGO_TARGET_DIR=app/src-tauri/target/test`, so `make test` never rewrites `target/debug/quantora`. Verify: after `make test`, `target/debug/bundle/macos/Quantora.app` still opens to the embedded UI. Then remove the "launch the bundle's binary" caveat from PROGRESS and the B2 rulings, and add `target/test` to `.gitignore` if it isn't already ignored.
- [ ] **Step 4: Run `make lint test e2e` and commit** with the message `fix(app): M7 carried items`.

### Task 7: Memory ballast

**Files:**
- Create:
  - `engine/bench/ballast.py`
  - `engine/tests/bench/test_ballast.py`

**Interfaces:**
- Produces: `python bench/ballast.py --gb 2 [--seconds N]`. It holds N GB of `os.urandom` bytes and writes one byte per 16 KB page every second, so macOS can't compress or quietly swap it. It prints `HOLDING <gb> GB` once, then exits cleanly on SIGINT or SIGTERM.

- [ ] **Step 1: Write the failing test** `test_ballast_holds_and_retouches`. Running `ballast.run(gb=0.01, seconds=2.5)` touches every page at least twice: the test hooks `on_touch` and counts the passes.
- [ ] **Step 2: Run the test and confirm it fails, then implement and pass.** Run `cd engine && uv run pytest tests/bench -q`.
- [ ] **Step 3: Run `make lint test` and commit** with the message `feat(engine): memory ballast for pressure checks`.

### Task 8: Automated verification (checks 1, 7, 8, 10)

**Files:**
- Create: `docs/VERIFICATION.md`, one section per §12 check, each with the command, the date, the commit and the result.

- [ ] **Step 1: Check 1.** Run `make lint test e2e` and record the pass counts.
- [ ] **Step 2: Check 7, data integrity.** Point to the tests that pin each item:
  - the quality fixture;
  - unfinished bars;
  - revisions;
  - no duplicates on re-sync;
  - an import leaves the provider dataset alone;
  - derived volume;
  - split adjustment.

  Use `grep -n "def test_"` to name each test, and record file and test name.
- [ ] **Step 3: Check 8, persistence and recovery.** Run each on the debug app with a tmp data folder:
  1. **Relaunch:** quit and relaunch. Data, watchlists, settings and pane layout are still there.
  2. **Engine kill:** `kill -9` the engine during a BTCUSDT 1m sync in Sync mode (Binance needs no key). The task shows `interrupted`; the restart banner shows and recovers; resuming completes it; and `GET /coverage` shows no gap.
  3. **Migration failure:** in a scratch copy of the data folder, place a failing `.sql` file in the app migrations dir of a throwaway build, then remove it. The database is untouched, `*.pre-vN.bak` exists, and the migration-failure screen shows.

  Record what was seen at each step.
- [ ] **Step 4: Check 10, security.** On the debug app after a session that used a test key typed by the owner:
  1. Search the data folder and logs for anything shaped like an Alpaca credential, without using the key itself:

     ```bash
     grep -rEn '\b(PK|AK)[A-Z0-9]{16,}\b|\b[A-Za-z0-9/+]{40}\b' <data>
     ```

     Expected: no matches. The owner may also run their own exact search in their terminal; the agent never sees or handles the key.
  2. `ps -Eww` on the engine shows no secret in argv or env.
  3. `curl` without a token returns 401, and with a wrong Host returns 400 or 421.
  4. A `fetch("https://example.com")` from the Web Inspector console is blocked by the CSP.

  Record the results.
- [ ] **Step 5: Commit** with the message `docs: M7 automated checks`.

### Task 9: Pressure and memory (checks 4, 5, 6)

**Files:**
- Modify:
  - `docs/HARDWARE.md`
  - `engine/quantora_engine/resources/pressure.py` (only if calibration changes a threshold)
  - `docs/superpowers/rulings/...` (calibration ruling)

- [ ] **Step 1: Check 5.** Run the debug app on Economy with a background BTCUSDT 1m sync, plus `uv run python bench/ballast.py --gb 8` in steps until the state goes elevated, then critical; also try `memory_pressure -l warn` and `-l critical`. Expected:
  - Background work slows, then holds.
  - The pressure banner shows.
  - The task notes disclose the hold.
  - Once the ballast stops, work resumes and the state returns to Normal.

  Record the swap, compressed-memory and pageout deltas at each transition. A threshold changes only if it never fired or never cleared, and the change goes in the rulings.
- [ ] **Step 2: Checks 4 and 6.** With `ballast.py --gb 2` held, run `cd engine && uv run python bench/memory_sync.py --profile economy --symbol BTCUSDT --tf 1m --years 5 --data-dir <tmp>`. It takes about 11 minutes and makes real network calls, so run it in the background. Expected: engine peak ≤ 2,560 MB and DuckDB ≤ 1,024 MB. Record the result in `HARDWARE.md`, labelled "approximated 16 GB", next to the earlier unballasted run.
- [ ] **Step 3: Commit** with the message `docs: M7 pressure and memory measurements`.

### Task 10: Owner-run checks (2, 3, 9, VoiceOver)

The agent prepares each check and records the results. The owner does every step that needs their key, their eyes or Safari's Web Inspector.

- [ ] **Step 1: Check 2, end to end.**
  1. Delete `.dev-data-onboarding`, then launch the debug app on it.
  2. The owner completes onboarding in Sync mode and adds their Alpaca key through the app's form.
  3. The owner adds AAPL and SPY (Alpaca) and BTCUSDT (Binance), and syncs 1D, 1h and 1m.

  Expected:
  - The charts render.
  - Scrolling back loads older bars.
  - The Evidence drawer shows source, volume scope and issues.
- [ ] **Step 2: Check 3, offline.** Switch to Offline and relaunch. Charts, watchlists, search, import and export all work. The System monitor's egress log shows 0 requests since the switch, and a sync is refused with a hint. The agent runs `nettop -P -L 1` and `lsof -i -P -n` on the app, engine and WebKit processes and records loopback only.
- [ ] **Step 3: Check 9, smoothness.**
  1. Seed 20k BTCUSDT 1m bars in a tmp data folder by syncing about 14 days.
  2. The owner opens Safari → Develop → Quantora → Timelines and records while panning and zooming, switching timeframe 1m↔1h, and switching symbol.

  Expected: about 60 fps, and no task over 50 ms. Measure the first chart interactive using the launch timing marks (`chart-ready`) on 3 launches, expecting ≤ 3 s. Retake the timings on the restyled build. If the fps budget is missed, follow design §14: lower the window cap from 20k to 10k bars and record a ruling.
- [ ] **Step 4: VoiceOver.** The owner checks Asset, Watchlists and the import wizard with VoiceOver (⌘F5). Every control has a name, the chart region announces its symbol and timeframe, and the wizard steps announce their position. Fixes go in as `fix(app): …` with tests where they can be tested.
- [ ] **Step 5: Record** the results in `docs/VERIFICATION.md` and `docs/HARDWARE.md`, then commit with the message `docs: M7 owner-run checks`.

### Task 11: Traceability and close

**Files:**
- Modify:
  - `docs/VERIFICATION.md`
  - `docs/PROGRESS.md`
  - `docs/KNOWN_LIMITATIONS.md`
  - `CLAUDE.md` (status)

- [ ] **Step 1: Copy the §13 table** into `docs/VERIFICATION.md` with an "Evidence" column. Each row links to a check section, a test file or a measurement. There are no empty rows.
- [ ] **Step 2: Update the limitations.**
  - Label the 16 GB and 24 GB physical tests "pending (approximated)".
  - Note that Geist has no condensed width, so tables are slightly wider.
  - Add anything Tasks 8 to 10 found and did not fix.
- [ ] **Step 3: Update PROGRESS and the CLAUDE.md status.** PROGRESS records M7 as done with the dates, and the CLAUDE.md status records Plan C as done.
- [ ] **Step 4: Final whole-branch review.** Run it on the most capable model, then one fix wave.
- [ ] **Step 5: Commit, then finish the branch.** Commit with the message `docs: Phase 1 verification complete`, then follow superpowers:finishing-a-development-branch.
