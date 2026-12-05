# Quantora restyle: one product family with Steady

**Status:** proposed, 2026-12-05. When approved, this amends the Phase 1 design §7 (colour, type and motion) and is binding over it where they differ. The rest of §7 stands: the layout, the ⌘K palette, the chart as the hero, and the Evidence drawer with its provenance marks as the memorable element.

## Why

The owner wants Quantora and Steady (`~/Work/my-space/steady-ai/ui`) to read as **one product family**, with Steady's look copied closely: its colours, font, motion and feel. The source of truth is Steady's `src/index.css` as of today.

## Goals

- Quantora uses Steady's palette, font, corner shapes, elevation and motion. Someone who uses both apps sees one family.
- Every screen changes through the shared tokens (`app/src/design/tokens.ts` and `theme.css`, `--q-*`), not screen by screen.
- Every text and colour pairing still meets WCAG AA, pinned by the existing contrast tests.

## Non-goals

- No shared design package between the two repos. A later step could extract one.
- No move to Tailwind, and no rewrite of screen styles beyond replacing hard-coded values that bypass the tokens.
- No layout, behaviour or copy changes.
- Steady is not changed.

## Anti-goals

- Mint must never mean "up". Up and down moves use only Steady's buy and sell colours, and controls use only mint.
- Motion must never slow a chart or a busy table. The press and spring effects apply only to controls and rows, never to chart redraws. With reduced motion, everything is instant.

## Approaches

| Approach | Trade-off | |
|---|---|---|
| **A. Swap the token values in place** | Cheapest; every screen changes at once; the contrast tests carry over. The two apps can drift later. | **Chosen** |
| B. Rebuild Quantora on Steady's Tailwind system | Same result for several times the work and risk (about 4,400 lines of CSS). | Dropped |
| C. Share a design package between the repos | Best for staying in sync, but it changes Steady and adds cross-repo upkeep. | Later, if wanted |

## The design

### Colour

The token names keep their roles; the values come from Steady (dark / Daylight).

| Quantora token | Role | Dark | Daylight |
|---|---|---|---|
| night | app and chart background | `#101011` | `#f6f6f7` |
| deepSlate | panels | `#151516` | `#ffffff` |
| raised | menus, popovers, pressed toggles | `#1d1d1f` | `#efeff1` |
| hover | hover fill (builder's call: one step past raised) | ≈`#242427` | ≈`#e8e8eb` |
| hairline | dividers | `#2a2a2d` | `#e3e3e6` |
| mist | secondary text | `#a3a3a3` | `#5f5f66` |
| snow | primary text | `#fafafa` | `#111113` |
| rise | up candles and bars (Steady's buy) | `#4ade80` | `#0b7a47` |
| fall | down candles and bars (Steady's sell) | `#ff6b6b` | `#c0392b` |
| amber | evidence and data-quality marks only (Steady's hold) | `#ff9f0a` | `#96630a` |
| **primary** (new) | main button fill, active rail item | `#0ddd8d` | `#0ddd8d` |
| **onPrimary** (new) | text on primary | `#06281b` | `#06281b` |
| **accent** (new) | focus ring, links, selected text | `#31d495` | `#0a7a50` |
| **accentSoft** (new) | selected-row and active-pill fill | `#0f2a22` | `#e1f6ec` |

- The `*Text` variants (riseText, fallText, amberText) are kept. They move only as far as 4.5:1 on every text surface requires, as today.
- **Focus** moves from amber to accent, as in Steady. Amber now means only evidence and attention.
- **Glow:** a faint mint radial glow at the top of the window, as on Steady's page (`rgb(13 221 141 / 0.075)` dark, `/0.09` Daylight). It sits behind the header only and never behind the chart plot.
- **Sidebar rail:** stays dark in both themes, as the owner chose earlier. It becomes Steady graphite (`#151516`), and the active item shows mint.
- **Colour-blind pair:** the Okabe-Ito blue and orange pair stays. The builder checks that amber marks stay distinct from the orange fall, and if not, shifts amber within the contrast limits.
- **Selection, scrim and shadow:** the scrim and shadow come from Steady's `--c-scrim` and `--c-shadow`. The selection colour is the builder's call, kept AA.

### Type

- **Font:** Geist Variable (`@fontsource-variable/geist`, OFL) replaces IBM Plex Sans and IBM Plex Sans Condensed. It is bundled, never fetched. Monospace stays for raw-data views. `tabular-nums` stays everywhere.
- **Scale:** Steady's 12 / 14 / 16 / 20 / 28 replaces 12 / 13 / 15 / 18 / 24. Each step maps to the next (13→14, 15→16, 18→20, 24→28). Tables and chart axes, which used Plex Condensed, use 12 or 14 so they keep their density.
- Sentence-case labels, as today.

### Shape and elevation

- **Radii:** controls 10 px, cards and panels 12 px, sheets and dialogs 20 px, pills fully round.
- **Cards and panels:** a faint top highlight (`inset 0 1px 0` with `rgb(255 255 255 / 0.06)` dark, `/0.7` Daylight).
- **Floating things** (menus, the palette, dialogs, toasts): the same highlight plus Steady's deep soft drop shadow (`0 16px 40px -20px`).
- **Selected rows:** a 3 px mint bar on the start edge, as in Steady.

### Motion

- **Durations:** 100 / 160 / 320 / 520 ms (fast, base, slow, sheet). They replace `MOTION.panelMs` (140) and `drawerMs` (320): panels use 160, the Evidence drawer 320.
- **Curves:** Steady's `settle`, `sheet`, `pop` and `spring`, copied exactly.
- **Press:** buttons, toggles, rows and rail items dip to 0.97 on press and spring back (Steady's `press`). Colours ease without overshoot.
- **Arrivals:**
  - Toasts glide up 8 px.
  - Dialogs and the ⌘K palette use Steady's dialog-in and dialog-out.
  - The Evidence drawer uses the sheet curve.
  - Loading placeholders use Steady's shimmer.
- **Reduced motion:** every animation and transition is removed.

## Constraints

- **CSP and fonts:** the CSP is unchanged and nothing is fetched remotely. Geist is bundled like Plex was, and the bundle's remote-URL check must still pass.
- **Tokens:**
  - `tokens.ts` and `theme.css` stay in step through the existing test.
  - `contrast.test.ts` covers the new tokens: accent on every surface, onPrimary on primary, and rise, fall and amber as text.
  - Mint `#0ddd8d` is a fill, never small text on light surfaces.
- **Chart:** the chart reads the new values for background, grid, candles, volume and the amber marks.
- **Smoothness:** the smoothness budgets in §7 and the M7 checks still apply.
- **Checks:** `make lint test e2e` is clean. The `docs/design/` screenshots are retaken in both themes.

## Left to the builder

- Exact hover and selection values.
- Any colour-blind amber tweak.
- Which existing hard-coded values in screen CSS move onto tokens.
- How the press utility is expressed in plain CSS, since Quantora has no Tailwind.
