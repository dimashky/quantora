# Phase 2D: market structure (pivots, levels, multi-timeframe, patterns) — design

Status: draft for approval. Builds on 2A/2B/2C (binding for everything not restated: chunk cache, evidence, flagging, resource policy, local-only, one row per bar). Spec: `PRODUCT_SPEC.md` §7.6 (patterns), §7.7 (multi-timeframe), §6.2 (support and resistance).

## 1. Intent
Give the researcher transparent, measurable market structure: where price turned (swing pivots), which price levels it kept reacting to, what the trend looks like on each timeframe, and which classic patterns have formed, each with a written definition and its **measured history** on the same instrument. Everything is evidence with limits: no "this pattern will play out", no single universal direction (§7.7).

## 2. Scope and split
Two plans, one design.
- **2D.1:** swing pivots (indicator), support/resistance levels, multi-timeframe summary, chart overlays and drawer tabs.
- **2D.2:** pattern detection with historical performance (needs the pivots from 2D.1).

Non-goals: triangles, flags and wedges (they need fitted trendlines on pivots; a later 2D.3), anything LLM- or screenshot-based, forecasts, cross-instrument work (2E), any new data source.

## 3. Definitions (float64, deterministic, no look-ahead in stored data)

**Swing pivots** `swing` [k=5] (indicator, 2..50): a bar is a **pivot high** when its high is strictly greater than the highs of the k bars before and the k bars after (ties: strictly greater on the left, greater-or-equal on the right, so equal highs give one pivot, the first); pivot low symmetrically. A pivot is only known k bars later, so the series emits it **at the confirmation bar** (pivot bar + k): outputs `high` and `low` (the pivot price, null elsewhere) and `lag` (= k, constant, float flag-kind-free column). The chart shifts the marker back k bars to the pivot bar by index (as Ichimoku). Nothing in a stored row uses bars after it, so chunks are immutable and the scanner/AI can never read a pivot earlier than it was knowable. Rolling kernel, carries the last 2k bars. Cluster `trend_following`, family `trend`.

**Levels** `POST /analysis/levels` (stateless, inline, same body fields as stats plus `k` [5], `tolerance_atr` [0.5], `min_touches` [2]): take the pivots in the window; cluster the pivot prices of highs and lows pooled together greedily (a broken level acts as the opposite kind afterwards; `side` comes from the last close, not from the pivot kind) (sorted by price, a new cluster starts when the gap to the cluster's running mean exceeds `tolerance_atr` × the ATR(14) at the latest pivot of the cluster; ATR via the existing kernel). Each level: `price` (cluster mean), `band` (min and max pivot price), `touches` (pivots in cluster), `first_ts`, `last_ts`, `side` relative to the last close (`support` below, `resistance` above, `at` when inside the band), and **history**: for each later bar whose range enters the band, whether within 10 bars the close left the band by at least 1 ATR on the original side ("held") or on the other side ("broke"); report `tests`, `held`, `broke` (counts only; small counts are shown as such). Levels with fewer than `min_touches` are dropped. Cap 12 levels returned, nearest the last close first.

**Multi-timeframe** `POST /analysis/mtf` (stateless, inline): for one instrument/source/adjust/sessions and a list of timeframes (default: every timeframe the instrument has a dataset for), per timeframe, read the most recent 400 bars and return the explicit state: `trend` (close vs SMA(50) and SMA(50) slope over 10 bars: `up`, `down`, `flat`, with the numbers), `trend_strength` (ADX(14)), `momentum` (RSI(14) and its zone: `above 70`, `below 30`, `neutral`), `volatility` (ATR(14) as % of close and its percentile over the 400 bars), `range_position` (close within the 100-bar high-low range, 0..1), `volume` (relative volume of the last bar, null without volume), plus the evidence for each timeframe (dataset, last bar ts, flagged counts, provisional). A short `agreement` block states which timeframes agree and disagree on `trend` in words generated from the numbers. No composite score and no single direction. Timeframes without a dataset are omitted and listed.

**Patterns** (2D.2) `POST /analysis/patterns` (stateless, inline), from the pivots of the window (k [5]) and ATR:
- **Double top / double bottom:** two same-side pivots whose prices are within `0.5×ATR` of each other, separated by 10..120 bars, with an intervening opposite pivot at least `1.5×ATR` away; confirmed when the close breaks the intervening pivot level (neckline). Measured move = neckline distance.
- **Head and shoulders / inverse:** five alternating pivots (peak, trough, higher peak, trough, lower peak for H&S) with shoulders within `0.5×ATR` and the head above both by at least `1×ATR`; neckline through the two troughs; confirmed on a close through the neckline.
- **Consolidation range:** the last N≥20 bars where (HH−LL)/mean(ATR) ≤ 4 and at least 2 pivots touch each edge band.
- **Trend channel:** least-squares line through the closes of the last N bars (N 30..200) plus parallel lines through the highest and lowest residuals, reported only when R² ≥ 0.6; slope in ATR per bar.
Each detection returns `id`, `kind`, `start_ts`, `end_ts`, `confirmed_ts` (null if unconfirmed), the defining points (ts, price), and **history**: over all earlier detections of the same kind in the same dataset, `count`, and for confirmed ones the share whose close moved ≥ 1 ATR in the pattern's implied direction before ≥ 1 ATR the other way within 20 bars (`followed`), `opposed`, `neither`, plus the median favourable and adverse excursion in ATR. These are measured outcomes of past detections on this instrument, with the sample size beside them; the text never says "will" and warns when `count < 20`.

## 4. Evidence and honesty rules
Every result carries the evidence block (kind `calculated`, dataset, adjust, sessions, ranges, flagged-bar counts, provisional flag, definitions version) and notes: pivots are confirmed k bars late; levels and patterns are descriptions of past price, not predictions; patterns have subjective-looking names but fixed numeric rules; results depend on the chosen source/adjust/sessions. Engine version bumps for `swing`; level/pattern definitions carry their own `definitions_version` in the response.

## 5. Engine and resource policy
`swing` is one more kernel/registry entry on the 2A/2B/2C chunk cache. Levels, MTF and patterns are stateless computations over bounded reads (levels and patterns: the 20,000-bar window cap; MTF: ≤ 400 bars per timeframe, ≤ 9 timeframes), inline under an interactive lease, uncached. MTF reuses the service to compute its indicators (so cache and flags behave as on the chart). Strict JSON, plain-language errors, auth as for series.

## 6. Chart
- `swing`: not a line; pivot markers on the price pane at the pivot bar (shifted back k), triangle up/down shapes plus colour from rise/fall tokens, legend "pivot high 123.4 (confirmed 5 bars later)". Counts toward the 8 indicator cap.
- Levels: horizontal price lines on the price pane with text labels ("support 118.2, 4 touches") from a "Structure" toggle in the toolbar; at most 12; colour never the only cue (dashed for resistance, solid for support).
- Patterns (2D.2): polyline through the defining points plus a neckline/edges, label with the kind; toggle per kind in the Structure menu.
- Evidence drawer tabs: Statistics (existing), **Structure** (levels table with history counts, later patterns with history), **Timeframes** (the MTF table as real text, one row per timeframe, the agreement sentences).
- Keyboard and VoiceOver: the tables are the accessible form; toggles are menu items.

## 7. Tests and docs
Engine: hand-checkable pivot cases (ties, edges, fewer than 2k+1 bars), chunked == one-shot and append tests for `swing`, independent numpy references for level clustering/history, MTF on seeded multi-timeframe data, pattern detection on synthetic series with known double tops/H&S/ranges/channels plus negative cases, history classification boundaries, strict-JSON and auth tests, bench with `swing` added. App: vitest for marker shift, level lines, drawer tabs, accessibility text; one e2e addition. Docs: ANALYSIS.md definitions, KNOWN_LIMITATIONS, rulings, PROGRESS, VERIFICATION owner checks.

## 8. My calls (open to correction)
- Pivots emit at the confirmation bar (chunk-safe, no look-ahead) and the chart shifts them back; the price of the pivot is exact.
- Levels use ATR-scaled clustering rather than fixed percentages so they work across assets and timeframes; "held/broke" counts use fixed 10-bar and 1-ATR rules.
- MTF gives per-timeframe facts and agreement sentences, deliberately no combined score.
- Triangles, flags and wedges are deferred to 2D.3; 2D.2 ships double top/bottom, H&S, ranges and channels.
- All three analyses are stateless and uncached; if profiling shows repeated cost they can be cached later without API change.

## 9. Left to the builder
Exact clustering tie-breaks, label placement, the pattern minimum-spacing constants (documented per rule), and drawing details.
