# Phase 1 app screens (Plan B2): rulings made during execution

This document lists every decision made on the owner's behalf while executing [the B2 plan](../plans/2026-12-04-phase1-app-screens.md), in the order the decisions were made.
- The decisions are copied from the execution ledger. The ledger is deleted after the final review.
- Each ruling states what it costs if it turns out to be wrong.
- Rework any ruling you disagree with.

## Pre-flight and Tasks 1–12

- **R1.** Task 11 owns `useSwitchNetworkMode()` (`app/src/shared/networkMode.ts`). When tasks are running, going offline asks first ("Stop network tasks and go offline"). The ⌘K palette and OfflineBlocked reuse it. *Cost if wrong:* a small refactor.
- **R2.** The dev seed sets `onboarded: true` in `.dev-data`. The onboarding e2e runs against a fresh data folder, `.dev-data-onboarding` (gitignored). *Cost if wrong:* a harness flag.
- **R3.** If an import-primary 30m dataset doesn't produce derived 1h bars, the seed imports DEMO 1h directly, so the `bars.rth_only` path can still be reached. In the event, derivation worked. *Cost if wrong:* e2e covers a slightly different path.
- **R4.** The engine's `updown` setting becomes `standard | colorblind`. Spec §7 calls for a colour-blind-safe blue/orange swap. The old values are mapped when settings load. *Cost if wrong:* one engine change and a mapping.
- **R5.** WCAG AA wins over pinning colour pairs that fall below it. Text-safe tokens `--q-rise-text` and `--q-fall-text` (plus their colour-blind variants) are used for small text. Candles and marks keep the binding hues. *Cost if wrong:* a slightly different text tint.
- **R6.** Accepted the Daylight hover colour #ECF0F5, and the accurate Sonnet trailer on 9a9c5e0 (no history rewrite).
- **R7, R9.** Minor findings in code that B2 builds on, or won't revisit, were fixed straight away. *Cost if wrong:* one small commit each.
- **R8.** tauri-runtime-wry lets a navigation URL it cannot parse skip `on_navigation`. WebKit cannot load such URLs either. Recorded in KNOWN_LIMITATIONS. *Cost if wrong:* an unparsable URL could navigate; no known exploit.
- **R10b** (supersedes R10). The display shift is `shifted[i] = max(ts[i] + offset[i], shifted[i-1] + 1000)`. Inside a repeated hour (DST fall-back), bars show compressed times 1 s apart. The legend shows real UTC. *Cost if wrong:* axis labels inside the repeated hour read compressed.
- **R11.** "Exchange time" is the instrument's `tz` when it is a valid IANA zone, and otherwise the asset-class mapping. *Cost if wrong:* trivial.
- **R12.** `tsDisplay` across merges: `mergeNewer` seeds from the previous shifted value, while `mergeOlder` and `replaceRange` re-shift the whole window (at most 20k bars, under 50 ms). *Cost if wrong:* one extra O(n) pass per older page.
- **R13.** On the very first load the chart shows a minimal skeleton. It doesn't shimmer under reduced motion. *Cost if wrong:* one component.
- **R14.** The refresh of an empty dataset on `data.updated` was folded into Task 5. *Cost if wrong:* one refetch call.
- **R15.** Daylight amber used as text measured 4.21:1. The new token `--q-amber-text` (Daylight #8F6300) is used for amber text; `--q-amber` stays for marks and focus. *Cost if wrong:* one token and nine CSS lines.
- **R16.** In the dev-web harness, the import and export steps show a plain path field in place of the native dialog. The Tauri build always uses the native dialog. *Cost if wrong:* one conditional input.
- **R17.** Data → Sync jobs lists every task kind (sync, import, export, symbol refresh) with a kind label, so an interrupted import can be found. *Cost if wrong:* a filter.
- **R18.** Native dialogs go through `invoke("plugin:dialog|open"/"save", {options})` without the JS package. This is the same IPC the official package sends. *Cost if wrong:* swap to `@tauri-apps/plugin-dialog`.
- **R19.** The "Last known" marker on metric readouts while `/events` is down was folded into Task 10. *Cost if wrong:* one small component.

## Speed mode (owner asked for quicker implementation, 2026-12-05)

- **R20.** For Tasks 13–15:
  - implementers ran on Sonnet;
  - each task ran only its own e2e, with the full `make e2e` at Task 15 and at the final review;
  - each task got one combined review;
  - fixes under about 20 lines were verified in the next review;
  - Tasks 13 and 14 ran in parallel worktrees.

  *Cost if wrong:* a merge conflict (one happened, in Layout.tsx) and a fix found a task later.
- **R21.** Extracting a shared SymbolPicker was deferred to the final fix wave, where it was done. *Cost if wrong:* two copies of the combobox until then.
- **R22.** Task 15's review was folded into the final whole-branch review. *Cost if wrong:* Task 15 issues land in the single fix wave.

## Final review and owner checks

- **Import wizard.** A finished import's id is cleared when the import wizard mounts, not in `useDataTab.open`, because the store cannot see task state. *Cost if wrong:* a stale import id shows once.
- **⌘K symbol list.** The palette's symbol list is virtualised inside cmdk rather than reusing SymbolPicker. End lands on the last rendered row; the arrow keys reach every row. *Carried to M7.*
- **Palette and focus edge cases.** Before onboarding finishes, ⌘K shows only Mode and Appearance; this also applies while settings are loading or have failed. After deleting a watchlist that wasn't selected, focus can land on a list that isn't the roving tab stop. *Carried to M7.*
- **Display zones.** `Data/when.ts` `zonesFor` still calls `zoneFor` without a timeframe. That is harmless today, because daily bars format through `formatDayMs`. *Carried to M7.*
- **Screenshots.** The onboarding screenshots in `docs/design/` may be slightly stale after the SymbolPicker change. *Re-shoot in M7.*
- **Offline sockets.** The owner `lsof` check found an idle provider keep-alive socket that survived the switch to offline. Fixed in d1aa345: going offline now drops the connection pool.
- **Launching the debug app.** After `make test`, launch the `.app` bundle's binary. `cargo test` rewrites `target/debug/quantora` as a dev binary that loads `localhost:1420`, and shows a blank window without a dev server. *M7: give cargo test its own target dir.*
- **Open owner checks.** The VoiceOver pass and the first-chart timing were deferred by the owner. M6 stays "owner checks pending" until they're done.
