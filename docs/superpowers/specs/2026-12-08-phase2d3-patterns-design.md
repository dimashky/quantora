# Phase 2D.3: triangles, wedges, flags, pennants and a stricter channel — design addendum

Status: implemented. Addendum to `2026-12-07-phase2d-structure-design.md` (section 3 and the non-goals of section 2). Everything not restated there and in the 2D.2 plan and rulings still holds: pivots from the `swing` indicator, ATR(14) read at the bar a pattern becomes known, no look-ahead, statuses `confirmed` / `unconfirmed` / `pending`, outcomes `followed` / `opposed` / `neither` / `pending`, measured history per kind, `definitions_version` now `"2d.3"`.

## 1. Intent
Add the shape patterns deferred from 2D.2 as plain geometric rules on swing pivots, and make the channel rule reject most random-walk noise. A detection says price had this shape. It is not a forecast, a target or a signal; the evidence block and the notes say so.

## 2. Fitted lines (triangles, wedges, flags, pennants)
At each pivot, once it is known (pivot bar + k), take the last three pivot highs and the last three pivot lows known so far. Fit a least-squares line through each triple (pivot prices against bars). Terms: `S` the first bar of the six pivots, `E` the last, span `E - S`, `w0` the gap between the lines at `S`, `w1` at `E`, `mu` and `ml` how far the upper and lower line move from `S` to `E`, each as a share of `w0` (scale-free, no price units). ATR is read at the confirmation bar of the last pivot.

A candidate needs all of:
- every pivot within 0.5 ATR of its fitted line;
- each triple of pivots covers at least 60% of the span;
- `w0` at least 2 ATR and `w1` above 10% of `w0` (the lines have not met);
- span 31 to 250 bars for triangles and wedges, 10 to 30 bars for flags and pennants (disjoint, so one shape is never a triangle and a flag).

**Triangles and wedges** also need the lines to converge (`w1` at most 60% of `w0`) and then, by slope (flat: moves at most 15% of `w0`):
- ascending triangle: upper flat, lower rising (`ml` above 0.15);
- descending triangle: lower flat, upper falling;
- symmetrical triangle: upper falling and lower rising, each by more than 15%;
- rising wedge: both rising by more than 15%;
- falling wedge: both falling by more than 15%.

**Flags and pennants** need a pole: the largest close-to-close move over 3 to 30 bars ending at `S`, at least 4 ATR, with `w0` at most half of it. A pennant then needs converging lines (`w1` at most 60% of `w0`). A flag needs near-parallel lines (`w1` within 25% of `w0`) whose mean move runs against the pole (at least 10% of `w0`).

## 3. Confirmation, direction, invalidation
Confirmation is the first close strictly through a fitted line (extended to that bar), looked for during the 60 bars after the pattern is known, as for a neckline. The side watched, recorded as `direction`: ascending triangle up (above the upper line), descending down, rising wedge down (below the lower line), falling wedge up, flag and pennant the pole's direction, symmetrical triangle `either` (the side taken is `detail.breakout`). `direction` is the side the rule watches, never a prediction.

New for these kinds: a close through the other line first, or reaching the bar where the two lines meet, ends the search; the detection stays `unconfirmed` (it never becomes `confirmed` later, as far as the search looks: the search starts at the bar after the last pivot is known, so a break between the last pivot and that bar is not seen). The history counts the detections whose other line broke first (`broke_other_way`). The 2D.2 kinds keep their old rule (no invalidation).

Points: `upper_start`, `upper_end`, `lower_start`, `lower_end` (so the app's existing edge drawing applies), plus `pole_start` and `pole_end` for flags and pennants. `detail`: `n`, `start_width_atr`, `end_width_atr`, `upper_move_atr`, `lower_move_atr`, and `pole_atr` for flags and pennants. A bar belongs to at most one detection of a kind (greedy, as before).

## 4. Channel rework
The least-squares line through the closes of the last N bars (N 30 to 200 step 10, the longest that passes) stays, with these tests, all scale-free:
- R-squared at least 0.85 (was 0.6);
- the closes cross the line at least once per 10 bars;
- each half of the run spans at least 60% of the full residual band;
- at least three swings of the closes (extremes over 2k + 1 bars) within 12% of the band width of the upper parallel, and three of the lower one.

## 5. Honesty
`rules` gives each kind's text; `NOTES` adds that these are shape matches on the last three pivots of each side and that `direction` is only the side the rule watches. No wording says what price will do. Status wording is that of 2D.2. History is measured on the same instrument and flagged small below 20 classified detections.

## 6. Evidence for the rules
A random-walk test (seeded 20,000-bar walks, k 5) bounds how often each rule fires; measured rates are in `docs/ANALYSIS.md` and the rulings. Request cost stays inside the 2D.2 budget (`engine/bench/structure_latency.py`).
