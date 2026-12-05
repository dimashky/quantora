# Plan C (Steady-family restyle and M7): rulings made during execution

This document lists every decision made on the owner's behalf while executing [Plan C](../plans/2026-12-05-phase1-restyle-and-verification.md), in the order the decisions were made.
- The decisions are copied from the execution ledger, which is deleted after the final review.
- Each ruling states what it costs if it turns out to be wrong.
- Rework any ruling you disagree with.

## Restyle (Tasks 1–4)

### Colours
- **R1.** The Daylight hover colour is `#ebebed`; the plan suggested about `#e8e8eb`. The mint accent and the up colour need 4.5:1 contrast on hover, and `#e8e8eb` gave only 4.39. *Cost if wrong:* the hover state is a shade lighter.
- **R2.** Three text colours moved only as far as AA contrast on the new hover required:
  - Daylight amber text: `#906008`.
  - Colour-blind Daylight up text: `#006aa7`.
  - Colour-blind Daylight down text: `#b73d0b`.

  *Cost if wrong:* none visible.
- **R3.** The colour-blind dark down colour is now `#f06a32`, and its text colour `#f07840`; it was `#ee6f2d`. The alternative was to move Steady's amber.
  - Amber stays exactly Steady's.
  - The hue gap between amber marks and the orange candles is now 26°, up from 22.6°.

  *Cost if wrong:* the colour-blind orange is a touch redder.
- **R4.** The text-selection colour is mint-tinted: `#14352a` dark, `#c8eedc` Daylight. This was left to the builder. *Cost if wrong:* none.

### Fonts
- **R5.** The chart font (`CANVAS_FONT`) is a design token in `design/tokens.ts`. *Cost if wrong:* none.
- **R6.** The e2e check for the gap and missing-volume bands now waits for the two bands to appear. Under a full test run it had read the canvas before the chart repainted with the loaded font. *Cost if wrong:* none.

### Shapes and elevation
- **R7.** Old corner sizes map to the new ones as follows:

  | Old | New | Applies to |
  |---|---|---|
  | small | control (10 px) | controls |
  | medium | control (10 px) | rail items, tooltips, the full-width 36 px button |
  | medium | card (12 px) | menus, the engine banner, the profile box |
  | large | sheet (20 px) | dialogs |
  | 9 px pills | pill (fully round) | badges and counts |

  The watchlist list column and the key form are cards. Hairline marks of 1–3 px and round dots keep their own radii. *Cost if wrong:* a few corners rounder than before.
- **R8.** The soft shadow on floating surfaces is renamed to the pop elevation. Quantora has no cards, so the card highlight goes on the three side panes and the Evidence drawer. *Cost if wrong:* none.
- **R9.** The mint glow sits on the screen area's background. The chart paints its own opaque background, so the glow never shows behind the plot. *Cost if wrong:* none.
- **R10.** The rule marking the current rail item is mint. *Cost if wrong:* none.

### Motion
- **R11.** No toast animation was added, because Quantora has no toasts. *Cost if wrong:* none until toasts exist.
- **R12.** The press dip applies to buttons, toggles, icon buttons, rail items, dashboard rows and watchlist picks. Table rows and the chart are excluded. *Cost if wrong:* none.
- **R13.** Dialogs (and the ⌘K palette) arrive with Steady's motion: slow on the spring curve when opening, fast when closing. The animation composes with each dialog's own placement. *Cost if wrong:* none.
- **R14.** The loading shimmer sweeps across the chart's first-load skeleton. *Cost if wrong:* none.

### Owner look feedback (first pass)
- **R15.** Menus, tooltips and dialogs get one layer token, `--q-layer-float: 100`, above every in-page z-index (the chart legend 3, the drawer 4, the splitters 5). Radix copies the content's z-index onto its portal wrapper; at `auto` the chart legend painted over the timeframe menu, so the menu looked cropped. A test keeps every in-page z-index below the token. *Cost if wrong:* none.
- **R16.** The dashboard's sections become Steady cards (deep slate, card radius, hairline border, card elevation) in two columns with gaps. This revises R8's "no cards" for this screen only, because the owner asked for a fuller dashboard. Rows are 44 px tall with centred text; the symbol column is as wide as the list's longest symbol. The status column moves under the reading column below 900 px. *Cost if wrong:* the dashboard reads differently from Watchlists, which keeps its hairline table.
- **R17.** The timeframe menu lists all nine timeframes (1m to 1M). Those without a dataset for the symbol say "Not synced". Picking one shows the existing "No bars yet — Sync … or Import a file" panel for it, so syncing, Offline mode and errors behave as they already did for a symbol with no data. An unsynced pick stays with its symbol: switching symbols falls back to the usual default. The ⌘K palette still offers only synced timeframes. *Cost if wrong:* a first sync of 1m bars over the full history is long; the task queue and resource leases already bound it.
- **R18.** Syncs fill newest first (design: `docs/superpowers/specs/2026-12-05-newest-first-sync-design.md`). Datasets synced oldest first before this change keep doing so: they have no history floor, so nothing is walked back. A resumed first sync goes on walking back and does not catch up the bars that closed while it was stopped; the next sync, or the open chart's follow sync, does. *Cost if wrong:* until then, the newest bars of a resumed first sync stop where it was interrupted.
- **R19.** The window-edge check validates the first 128 bars above each window with the window's tail. Issues found there are added; ones already stored are skipped. *Cost if wrong:* an outlier run that straddles bar 128 above an edge could be judged on part of the run.
- **R20.** Jump to now appears whenever the latest bar is out of view, or the window does not reach it. It keeps the zoom, and when the window stops short of the end it reloads the latest page first. *Cost if wrong:* none.
- **R21.** The pressure banner (design §3: "banner in the UI" at critical) was missing; check 5 found it. It shows at the top of the screen while the shown pressure is critical and live, with the copy "Memory is tight. Background work is on hold until it eases." Elevated shows no banner, only the amber status bar item, because work still runs. *Cost if wrong:* one more banner state.
- **R22.** Check 5 used the ballast, not `memory_pressure -l critical`, which pressures every app on the owner's machine. Both elevated and critical fired and cleared; no threshold changed. *Cost if wrong:* the pageout trigger is covered by tests only.
- **R23 (final review, replaces R3's criterion).** Amber evidence marks and the colour-blind fall are now kept apart by lightness alone (contrast ≥ 1.5 in both themes); a hue gap no longer counts, since colour-blind users lose hue in that range. The cb fall is `#ec642c` on dark (1.59 against amber) and `#8f300b` on Daylight (1.57; it was `#c2410c` at 1.01). *Cost if wrong:* Daylight falling candles in cb mode are darker than before.
- **R24 (final review).** The history floor is written in the same transaction as the coverage row, and until a bar is found each empty window of the walk back doubles the next, so a delisted symbol costs a few requests instead of one per window. *Cost if wrong:* the first window that finds bars may be wide, and is fetched forward like a pre-newest-first sync.
