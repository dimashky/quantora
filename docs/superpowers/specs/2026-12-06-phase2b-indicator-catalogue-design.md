# Phase 2B: indicator catalogue — design

Status: draft for approval. Builds on `2026-12-05-phase2a-analysis-foundation-design.md` (binding for everything not restated here) and `docs/ANALYSIS.md`.

## 1. Intent
Finish the technical-indicator list of `docs/PRODUCT_SPEC.md` §7.3 on the engine and cache that 2A built. No new infrastructure: each indicator is a kernel, a registry entry and a chart placement entry. Same evidence, flagging, chunk-cache and resource rules as 2A.

## 2. Scope
Add 13 indicators: ADX, Supertrend, Ichimoku, Stochastic RSI, Stochastic, ROC, CCI, Williams %R, Keltner, Historical volatility, Money Flow Index, Accumulation/Distribution, Chaikin Money Flow.

Non-goals: new request/response shapes, new cache layout, ⌘K indicator commands, anything from 2C onward. Anti-goal: results that need rows beyond the last bar (see Ichimoku).

## 3. Approaches considered
Only Ichimoku had a real fork. (1) Engine returns unshifted values; the chart applies the displacement by index (**chosen**). (2) Project 26 future bars (needs a future time axis and rows past the last bar; touches cache and alignment rules). (3) Defer Ichimoku. Option 1 keeps the one-row-per-bar invariant; the cost is that the cloud ends at the last bar instead of extending 26 bars ahead. This is stated in the docs and the legend.

## 4. Definitions (textbook; float64; same null/flag rules as 2A)
Defaults in brackets; bounds as 2A (`n` 2..1000 unless noted). Warm-up values are null, never zero.

| Id | Definition | Outputs |
|---|---|---|
| `adx` [n=14] | Wilder-smoothed +DM, −DM, TR; DI = 100·smoothed DM / smoothed TR; DX = 100·|+DI−−DI|/(+DI+−DI); ADX = Wilder smoothing of DX seeded by the mean of the first n DX | `adx`, `plus_di`, `minus_di` |
| `supertrend` [n=10, mult=3.0] | ATR(n) Wilder; basic bands hl2 ± mult·ATR; standard final-band carry rules; line = the active band | `value`, `direction` (+1 up / −1 down, flag-kind column) |
| `ichimoku` [tenkan=9, kijun=26, senkou_b=52, disp=26] | tenkan = (HH+LL)/2 over 9; kijun over 26; senkou A = (tenkan+kijun)/2; senkou B over 52; chikou = close. **All unshifted** in the engine; the chart displaces senkou A/B forward and chikou back by `disp` bars | `tenkan`, `kijun`, `senkou_a`, `senkou_b`, `chikou` |
| `stochrsi` [rsi=14, stoch=14, k=3, d=3] | (RSI − min RSI)/(max RSI − min RSI) over `stoch`, ×100; %K = SMA(k); %D = SMA(d) of %K; null when max = min | `k`, `d` |
| `stoch` [n=14, k=3, d=3] | raw %K = 100·(C − LL)/(HH − LL); %K = SMA(k) of raw; %D = SMA(d); null when HH = LL | `k`, `d` |
| `roc` [n=12] | 100·(C/C[n] − 1) | `value` |
| `cci` [n=20] | (TP − SMA(TP))/(0.015·mean absolute deviation); TP = (H+L+C)/3 | `value` |
| `willr` [n=14] | −100·(HH − C)/(HH − LL); null when HH = LL | `value` |
| `keltner` [ema=20, atr=10, mult=2.0] | EMA(close) ± mult·ATR (Wilder) | `mid`, `upper`, `lower` |
| `hv` [n=20] | sample stdev of log returns over n, × sqrt(periods per year) × 100 | `value` |
| `mfi` [n=14] | typical price × volume; positive/negative flow sums over n; 100 − 100/(1+ratio); needs volume | `value` |
| `ad` | cumulative sum of CLV × volume, CLV = ((C−L)−(H−C))/(H−L), 0 when H = L; restarts after a missing-volume bar like OBV | `value`, `restart` |
| `cmf` [n=20] | Σ(CLV·volume)/Σ volume over n; needs volume | `value` |

**My calls (open to correction):**
- **HV annualisation:** periods per year = 365 × bars per day for crypto; 252 × bars per regular session for equities/ETFs (bars per session from the timeframe and the 390-minute regular session; with `sessions=all` the same constants are used and the evidence notes it). Overnight gaps are included in intraday returns and documented. Daily and above: 365 (crypto) or 252 (equity) divided by the bars per year of the timeframe.
- **MFI and CMF with missing volume:** null while the window contains a missing-volume bar (these are windowed sums, unlike relvol's "n most recent valid"); the null reason is `missing_volume`. A/D follows OBV's restart rule.
- **Flat windows** (HH = LL, zero denominators) give null with reason `undefined`, as flat-series RSI does.
- **Independence metadata:** each registry entry gets `cluster` (trend-following, oscillator, volatility-band, volume-flow) beside `family`, returned by `GET /analysis/indicators`. It serves spec §7.3 ("do not count similar indicators as independent evidence") for the later scanner and AI use. No UI use yet beyond showing it in the picker's help text.

## 5. Engine
- `kernels/rolling.py`, `kernels/recursive.py` (or two new modules if either passes ~400 lines) gain the kernels; `KERNELS` and `REGISTRY` gain the entries. Rolling kernels carry the last (w−1) inputs; recursive ones carry their recurrences (ADX: smoothed +DM/−DM/TR and the DX seed state; Supertrend: previous final bands and direction).
- Chunked result must equal one-shot **bit for bit** (hypothesis tests as for 2A). `ENGINE_VERSION` bumps because indicator ids are added to the same code path; `CACHE_SCHEMA_VERSION` does not change.
- Golden fixtures from independent implementations, committed as CSV with provenance (as `engine/tools/make_golden.py`), plus hand-checkable tiny cases for each definition above. Quality tests: gap, zero/missing volume, flat window.
- Requests still carry at most 8 specs; the 20,000-bar window cap and the resource policy are unchanged.

## 6. Chart (small)
- Placement: overlays — `supertrend`, `ichimoku`, `keltner`; sub-panes — `adx`, `stochrsi`, `stoch`, `roc`, `cci`, `willr`, `hv`, `mfi`, `ad`, `cmf`.
- Reference lines: 20/80 (`stoch`, `stochrsi`, `mfi`), −20/−80 (`willr`), 25 (`adx`), ±100 (`cci`), 0 (`roc`).
- Ichimoku: senkou A/B and chikou displaced by `disp` by index; cloud fill between senkou A and B as a custom series primitive (rise/fall tinted by which span is higher; alpha from the series tokens). Displaced points that fall outside the bars are dropped. The legend says "cloud shifted +26 bars; projection beyond the last bar not drawn".
- Supertrend line colour follows `direction` using the existing rise/fall tokens (with a shape cue as well as colour, e.g. dashed when down).
- The picker already groups by family and enforces the cap; the colour tokens (8 series) are unchanged.

## 7. Tests and docs
Engine: golden, hypothesis (chunked == one-shot, appends), invalidation matrix rows for the new ids, flag propagation, registry/API tests, the bench extended with all 22 indicators (no network, tmp dir) against the Economy memory budget. App: vitest for placement, displacement and cloud primitive maths, picker listing, legend text; one keyboard e2e addition (add Ichimoku). Docs: `ANALYSIS.md` definitions table, KNOWN_LIMITATIONS (Ichimoku no projection; HV annualisation; MFI/CMF null windows), rulings file, PROGRESS, VERIFICATION owner checks (eye check of cloud and Supertrend in both themes).

## 8. Plans and milestones
- **2B.1 Engine:** three kernel groups (rolling-window: stoch, willr, roc, cci, cmf, mfi, hv; recursive: adx, supertrend, keltner, ad; composed: stochrsi, ichimoku), registry/`cluster`, goldens, bench. Exit: golden + property tests pass, bench within budget.
- **2B.2 Chart:** placement, reference lines, Ichimoku displacement and cloud primitive, Supertrend styling, docs, e2e.
Reviews in bands as in 2A.2, one final whole-branch review on the most capable model.

## 9. Left to the builder
Exact kernel numerics where textbook sources differ in seeding (documented per indicator), the cloud primitive's drawing details, and thresholds for any new contrast checks.
