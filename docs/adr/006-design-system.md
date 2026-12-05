# ADR 006: Design system, "Instrument panel at night"

Status: accepted; superseded in part on 2026-12-05

> **Superseded in part.** Quantora now uses Steady's palette, Geist, Steady's radii, elevation and motion, so that the two apps read as one product family. See [the restyle design](../superpowers/specs/2026-12-05-steady-family-restyle-design.md). The decisions below that still stand: amber means only evidence and attention (no longer focus), the colour-blind-safe pair, WCAG AA enforced by the token test, bundled fonts, and the Evidence drawer as the memorable element.

## Context
The spec requires a smooth, beautiful, state-of-the-art UI. The chart is the hero and the surrounding chrome should stay quiet.

## Decision
- Dark by default, with a light "Daylight" theme generated from the same tokens. Palette: Night `#101826`, Deep slate `#172133`, Hairline `#243049`, Mist `#C9D2E0`, Snow `#EEF2F7`, Rise `#2BB3A3`, Fall `#E8586B`, Signal amber `#F2B84B`.
- Signal amber is used only for evidence and attention (data-quality marks, focus, provenance). Rise/Fall can switch to a colour-blind-safe pair.
- Bundled IBM Plex Sans and Plex Sans Condensed (OFL), `tabular-nums`, scale 12/13/15/18/24, on an 8 px grid.
- The memorable element is the Evidence drawer and the amber provenance marks on the chart.
- A mockup is approved (M5b) before the screens are built.

## Consequences
- Every colour pairing must meet WCAG AA, enforced by a token test.
- Fonts are bundled, so no CDN is needed, which is compatible with the CSP and offline mode.

## Alternatives
- **A stock component-library look:** reads as a SaaS dashboard rather than an instrument.
- **A CDN for fonts:** conflicts with offline mode and the CSP.
