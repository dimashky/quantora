# Phase 2A.2 chart rulings

## R1. Sub-panes take equal shares
Each sub-pane takes 18% of the chart height; the price pane takes the rest, never below 30%, and the lower panes shrink together when the floor binds. No per-pane resizing: simpler, predictable, and testable. Consequence: the splitter is pinned with 4 or more sub-panes.

## R2. Resolved parameters
Adding an indicator sends its registry defaults as resolved values, so the saved selection and the request key always carry explicit params (duplicate id and params is a 422 in the engine, so the client rejects it first).

## R3. Edit dialog instead of in-menu fields
A Radix menu blocks Tab, so inputs inside it are not keyboard reachable. Parameters are edited in a dialog opened from the menu.

## R4. Palette widened to the 25 degree rule
The series colours were widened so neighbouring series differ by at least 25 degrees of hue, in both themes and the colour-blind set.

## R5. Command palette commands deferred
Indicator commands in the command palette are out of scope for 2A.2 and listed in KNOWN_LIMITATIONS.md.

## R6. T1 engine fixes
`post_series` returns the active task's id (202) before any inline work when the plan is over the ceiling; rolling-key refinement runs before the budget break in `execute`. RESOURCE_MANAGEMENT.md was corrected.
