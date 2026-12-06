# Phase 2D.2 rulings

Decisions made while building the patterns endpoint and the chart (plan `docs/superpowers/plans/2026-12-07-phase2d2-patterns.md`, tasks P1 and P2). Machine for the benchmarks: Apple M3 Pro, 18 GB RAM, macOS 27.2.1, Python 3.12. Offline, tmp data folder. Chart-side rulings are appended by the chart task.

## Rulings made while writing the plan

- **(a)** A detection never uses bars after its `confirmed_ts` (or `end_ts` when unconfirmed) when it is classified; its history counts only detections whose outcome window lies fully inside the data.
- **(b)** Pivots for patterns use k (default 5) from the request; head and shoulders spanning more than 2,000 bars are not searched.
- **(c)** A bar is in at most one detection of the same kind (greedy, non-overlapping on pivot bars).
- **(d)** Range and channel are reported for the most recent N bars of the window (one each); their history slides the same rule over the window in non-overlapping blocks.
- **(e)** `followed`, `opposed` and `neither` by the first 1 ATR move within the horizon after confirmation, ATR at the confirming bar.

## Rulings made in P1

- **Kinds default.** The brief says "all four kinds" and lists six ids; the default is all six.
- **Pairing.** A double top pairs consecutive pivot highs only (no other pivot high between them); the intervening pivot is the lowest pivot low between the two, and its price is the neckline.
- **Head and shoulders sequence.** Five consecutive pivots in bar order that strictly alternate (high, low, high, low, high). Same-side neighbours are not collapsed, so a later pivot can never rewrite an earlier detection.
- **When a pattern is known.** At the confirmation bar (pivot bar + k) of its last pivot; ATR for its tolerances is read there. Confirmation is searched from the next bar for 60 bars.
- **Status words.** `confirmed`; `unconfirmed` when the 60 bars lie inside the data without a confirmation; `pending` when they run past the data (also for a range or channel at the last bar). Outcome is null unless confirmed; a confirmed detection whose horizon runs past the data is `pending` with null excursions, even if a 1 ATR move already happened.
- **Close through the neckline** is strict: a wick, or a close exactly on the level, is no break.
- **Outcome baseline.** The close of the confirming bar; `favourable_atr` and `adverse_atr` are the largest close excursions over the whole horizon, never below 0, in ATR at that bar (the ATR at the pattern's known bar if that is undefined).
- **Range and channel confirmation** is a breakout: the first close at least 1 ATR (at that bar) beyond either edge within 60 bars after the last bar of the span, and their outcome is whether the close then moved 1 ATR further in the breakout direction (`followed`) or 1 ATR back (`opposed`). `direction` is `either`; the side is in `detail.breakout` (1 up, -1 down, null).
- **Range window.** N from 20 to 200 (the plan gives no maximum); every bar of the run needs a defined ATR; pivots count only if confirmed at the last bar and inside the run; the edge band is 0.5 times the mean ATR of the run.
- **Channel.** Residuals are of the closes; the parallel lines go through the highest and lowest residual; `slope_atr_per_bar` uses the ATR at the last bar. A constant-price window has no defined R-squared and is skipped.
- **History scan for range and channel.** End bars lie on an absolute grid (every 5 bars for ranges, every 10 for channels) so appended bars never move earlier spans; the longest passing run at a grid bar opens a span, which is extended on the grid while the same rule keeps holding (at most 200 bars); the next span must start after it. A span that reaches the current detection's start is the current detection and is left out of the history rows' past part; the current one counts once.
- **Empty results.** A window under 2k + 1 bars, empty, or without a positive ATR returns empty `detections` and empty `history`. A window with a positive ATR and no matches returns no detections and one all-zero history row per requested kind.
- **`detail`** is an object of numbers per detection (`dict[str, float | int | None]`): neckline price and height in ATR for double patterns, height in ATR for head and shoulders, `n`, `height_atr`, `mean_atr` for a range, `n`, `r2`, `slope_atr_per_bar` for a channel, plus `breakout` for those two.
- **Request limits.** `k` 2 to 50, `horizon` 1 to 100, `kinds` repeats are ignored.
- **Latency.** 0.18 to 0.23 s median on 20,000 bars (see HARDWARE.md); no limitation recorded for the time.

## Rulings made in P2 (chart and Structure tab)

- **Toggle.** Structure is a toggle button, not a menu, so Patterns is a sibling toggle button (one on/off for all six kinds, "per kind group" not built); its dataset keys are saved in the layout as `patterns`, off by default, independent of `structure`. Recorded in KNOWN_LIMITATIONS.
- **Request.** Patterns has its own request (`usePatterns`, same key rules and stale guard as `useLevels`, `horizon` 20, `k` = the swing instance's k or 5); it does not share the levels fetch.
- **Lines.** Each detection is a set of line series on the price pane: the outline in the engine's point order sorted by time, and the neckline as a second line; a range or channel is not one polyline, so points with roles `upper_`, `lower_` and `middle_` (`_start`, `_end`) become one line per edge. Outline width 2, other lines width 1. Dash for `unconfirmed` and `pending`, solid for `confirmed`.
- **Colour.** `down` is the fall token, `up` the rise token, `either` the quiet text token (the neutral token).
- **Labels.** A series marker on the last point of the outline (the upper edge for range and channel), not a price-line title, because a price line crosses the whole chart. The text is the kind in words, plus ", unconfirmed" or ", pending" when not confirmed. It sits above the line unless the direction is `up`.
- **Times.** A point is drawn on the bar whose open time equals its `ts`, at that bar's display time; a point that is not a bar of the window is dropped, a line left with under two points is not drawn, and times are kept strictly ascending (the library requires it).
- **Autoscale.** Pattern lines take part in the price scale like indicator overlays; not excluded.
- **Section.** With Patterns on, the Structure tab shows a Patterns section (and the Levels section only when Structure is on); with both off it says Structure is off and names both toggles. The history table is shown only when some kind has been seen; an all-zero history reads as the empty sentence alone.
- **History wording.** One note above the history table carries "followed / opposed / neither within 20 bars on this instrument (measured history, not a forecast)"; the rows give counts and "Small sample: n classified, fewer than 20" from the engine's `small_sample` flag (final review fix: based on `classified`, not `count`). The note reads "Patterns of each kind in this range" and names the breakout side for ranges and channels; the channel row adds that the rule fits most of a random walk (a base rate, not an edge). The per-detection direction column is headed "Direction named by the rule". A `pending` outcome reads "Pending (the bars after confirmation are not all in yet)".
- **Detail.** `detail` keys (`n`, `r2`, `slope_atr_per_bar`, `height_atr`, `breakout`) are all treated as optional; absent or null ones are left out and an empty result reads `n/a`; the neckline price comes from `neckline`, not `detail`.

## Rulings made in the final-review fix wave

- **C1.** The double bottom rally rule and `height_atr` used `m * min(m * a, m * b)` and so never applied for bottoms (the sum of two prices); both now use `min(m * a, m * b) - m * t`. Mirrored near-miss tests (1.4 ATR rally not found, 1.6 found) and `height_atr` assertions for tops and bottoms were added. The bench double bottom count at k=5 went from 122 to 120 on the seeded walk.
- **I1.** The channel constant-window guard is relative to the window's price scale (`1e-12 * max(syy, n * mean|close|^2)`), tested at price scales 1, 1e-5, 1e-7 and 1e-9.
- **I2.** R-squared stays at 0.6. The random-walk base rate (about 87 % of bars, followed / opposed near even) is documented in KNOWN_LIMITATIONS and ANALYSIS and shown on the channel row of the history table. A specificity criterion is proposed for 2D.3.
- **I3.** `small_sample` is true when fewer than 20 detections are `classified`.
- **M2, M3, M4.** History note reworded; the absence of an invalidation rule and of a note for a break before the pattern is known are documented; the rule texts (`rules`) state the 60-bar confirmation window and which neckline pivot counts.
- **I4 (flag for the owner).** The single Patterns toggle (default off, all six kinds) stays; per-kind toggles are not built. This departs from binding design section 6 ("toggle per kind in the Structure menu"). The cost: with the loose channel rule, turning Patterns on draws channel lines on most charts and the user cannot hide just them, so the owner should sign off the deviation or ask for per-kind toggles (the engine already accepts `kinds`) together with the 2D.3 channel rework.

