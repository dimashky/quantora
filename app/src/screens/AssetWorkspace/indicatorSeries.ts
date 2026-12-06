/**
 * Pure mapping from an indicator result to chart series: where each indicator draws
 * (over the candles, or in a pane of its own), how each output is drawn, the points of
 * one output aligned to the window's bars, and the pane shares.
 */

import type { SeriesMarker, UTCTimestamp } from "lightweight-charts";

import type {
  IndicatorColumn,
  IndicatorDef,
  IndicatorResult,
  IndicatorSpec,
} from "../../engine/indicators";
import { type BarWindow, lowerBound } from "./window";

export type PaneKind = "overlay" | "sub";

export interface OutputPlacement {
  name: string;
  style: "line" | "histogram";
  role?: "band";
  /**
   * One column drawn as two series, split by the indicator's `direction` output: the
   * `up` part holds the bars where it is positive, the `down` part where it is negative.
   */
  side?: "up" | "down";
}

const line = (name: string, role?: "band"): OutputPlacement =>
  role ? { name, style: "line", role } : { name, style: "line" };
const value = [line("value")];

/**
 * Where each indicator draws. Outputs not listed (the `restart` flags of OBV and A/D,
 * Supertrend's `direction`, which only splits its line) are not drawn.
 */
export const PLACEMENT: Record<
  string,
  { kind: PaneKind; outputs: OutputPlacement[] }
> = {
  sma: { kind: "overlay", outputs: [{ name: "value", style: "line" }] },
  ema: { kind: "overlay", outputs: [{ name: "value", style: "line" }] },
  bbands: {
    kind: "overlay",
    outputs: [
      { name: "mid", style: "line" },
      { name: "upper", style: "line", role: "band" },
      { name: "lower", style: "line", role: "band" },
    ],
  },
  vwap: { kind: "overlay", outputs: [{ name: "value", style: "line" }] },
  rsi: { kind: "sub", outputs: [{ name: "value", style: "line" }] },
  macd: {
    kind: "sub",
    outputs: [
      { name: "macd", style: "line" },
      { name: "signal", style: "line" },
      { name: "hist", style: "histogram" },
    ],
  },
  atr: { kind: "sub", outputs: [{ name: "value", style: "line" }] },
  obv: { kind: "sub", outputs: [{ name: "value", style: "line" }] },
  relvol: { kind: "sub", outputs: [{ name: "value", style: "line" }] },
  supertrend: {
    kind: "overlay",
    outputs: [
      { name: "value", style: "line", side: "up" },
      { name: "value", style: "line", side: "down" },
    ],
  },
  keltner: {
    kind: "overlay",
    outputs: [line("mid"), line("upper", "band"), line("lower", "band")],
  },
  ichimoku: {
    kind: "overlay",
    outputs: [
      line("tenkan"),
      line("kijun"),
      line("senkou_a"),
      line("senkou_b"),
      line("chikou"),
    ],
  },
  adx: {
    kind: "sub",
    outputs: [line("adx"), line("plus_di"), line("minus_di")],
  },
  stochrsi: { kind: "sub", outputs: [line("k"), line("d")] },
  stoch: { kind: "sub", outputs: [line("k"), line("d")] },
  roc: { kind: "sub", outputs: value },
  cci: { kind: "sub", outputs: value },
  willr: { kind: "sub", outputs: value },
  hv: { kind: "sub", outputs: value },
  mfi: { kind: "sub", outputs: value },
  ad: { kind: "sub", outputs: value },
  cmf: { kind: "sub", outputs: value },
  relvol_tod: { kind: "sub", outputs: value },
  // `div` is not a line: it is drawn as markers on the flow line (see MARKER_TARGET).
  pv_flow: { kind: "sub", outputs: [line("flow")] },
  // No pane and no series: only markers on the candles.
  breakout: { kind: "overlay", outputs: [] },
  // Pivots are markers on the candles too (shifted back by `lag`), no series of their own.
  swing: { kind: "overlay", outputs: [] },
};

/** Where an indicator's markers go: on the candles, or on its own pane's first line. */
export const MARKER_TARGET: Record<string, "candles" | "pane"> = {
  breakout: "candles",
  swing: "candles",
  pv_flow: "pane",
};

/** The legend text of a volume-price divergence, in words as well as colour. */
export const DIVERGENCE_TEXT: Record<"up" | "down", string> = {
  up: "price rising, volume not backing it",
  down: "price falling, volume not backing it",
};

/** Dashed reference lines, drawn on a sub-pane's first output. */
export const REFERENCE_LINES: Record<
  string,
  { value: number; label: string }[]
> = {
  rsi: [
    { value: 30, label: "30" },
    { value: 70, label: "70" },
  ],
  relvol: [{ value: 1, label: "1" }],
  relvol_tod: [{ value: 1, label: "normal" }],
  pv_flow: [{ value: 0, label: "0" }],
  stoch: [
    { value: 20, label: "20" },
    { value: 80, label: "80" },
  ],
  stochrsi: [
    { value: 20, label: "20" },
    { value: 80, label: "80" },
  ],
  mfi: [
    { value: 20, label: "20" },
    { value: 80, label: "80" },
  ],
  willr: [
    { value: -20, label: "-20" },
    { value: -80, label: "-80" },
  ],
  adx: [{ value: 25, label: "25" }],
  cci: [
    { value: -100, label: "-100" },
    { value: 100, label: "100" },
  ],
  roc: [{ value: 0, label: "0" }],
};

/** One instrument on the chart: `colorIndex` picks series1..8 by selection order. */
export interface ChartIndicator {
  spec: IndicatorSpec;
  key: string;
  label: string;
  colorIndex: number;
}

/** `SMA (50)`, `MACD (12, 26, 9)`: the registry's label (else the id) and the parameters. */
export function instanceLabel(
  spec: IndicatorSpec,
  def?: Pick<IndicatorDef, "label" | "params">,
): string {
  const name = def?.label ?? spec.id.toUpperCase();
  const order = def?.params.map((p) => p.name) ?? Object.keys(spec.params);
  const values = order.flatMap((k) => {
    const v = spec.params[k];
    return v === undefined ? [] : [String(v)];
  });
  return values.length === 0 ? name : `${name} (${values.join(", ")})`;
}

/** The two colours markers use (the rise and fall tokens, so colour-blind mode applies). */
export interface MarkerTokens {
  rise: string;
  fall: string;
}

/**
 * Breakout markers for the candles: an up arrow under the bar for a breakout up, a down
 * arrow over it for one down (the shape differs, so colour is not the only cue), with the
 * relative volume on the bar as text ("2.3×"). Bars with no direction (NaN) or none (0)
 * get no marker. `times` are display times in seconds, as for the candles.
 */
export function breakoutMarkers(
  times: ArrayLike<number>,
  dir: ArrayLike<number>,
  value: ArrayLike<number>,
  tokens: MarkerTokens,
): SeriesMarker<UTCTimestamp>[] {
  const out: SeriesMarker<UTCTimestamp>[] = [];
  for (let i = 0; i < times.length; i++) {
    const d = dir[i] ?? Number.NaN;
    if (Number.isNaN(d) || d === 0) continue;
    const up = d > 0;
    const v = value[i] ?? Number.NaN;
    const marker: SeriesMarker<UTCTimestamp> = {
      time: (times[i] ?? 0) as UTCTimestamp,
      position: up ? "belowBar" : "aboveBar",
      shape: up ? "arrowUp" : "arrowDown",
      color: up ? tokens.rise : tokens.fall,
    };
    if (Number.isFinite(v)) marker.text = `${v.toFixed(1)}\u00d7`;
    out.push(marker);
  }
  return out;
}

/** A price as short text: up to six decimals, no trailing zeros ("123.4"). */
function priceText(v: number): string {
  return String(Number(v.toFixed(6)));
}

/**
 * Swing pivot markers for the candles. The engine emits a pivot at its confirmation bar
 * (`lag` bars after the pivot bar itself), so each marker is moved back `lag` bars by
 * index to the pivot bar. A pivot whose shifted index is outside the bars is dropped,
 * never clamped. A pivot high is a down arrow above the bar, a pivot low an up arrow
 * below it (the shape differs, so colour is not the only cue); the text is the price.
 * `high` and `low` hold one value per bar (NaN where there is no pivot).
 */
export function swingMarkers(
  times: ArrayLike<number>,
  high: ArrayLike<number>,
  low: ArrayLike<number>,
  lag: number,
  tokens: MarkerTokens,
): SeriesMarker<UTCTimestamp>[] {
  const out: SeriesMarker<UTCTimestamp>[] = [];
  const back = Math.trunc(lag);
  for (let i = 0; i < times.length; i++) {
    const j = i - back;
    if (j < 0 || j >= times.length) continue;
    const time = (times[j] ?? 0) as UTCTimestamp;
    const h = high[i] ?? Number.NaN;
    if (Number.isFinite(h))
      out.push({
        time,
        position: "aboveBar",
        shape: "arrowDown",
        color: tokens.fall,
        text: priceText(h),
      });
    const l = low[i] ?? Number.NaN;
    if (Number.isFinite(l))
      out.push({
        time,
        position: "belowBar",
        shape: "arrowUp",
        color: tokens.rise,
        text: priceText(l),
      });
  }
  return out;
}

/**
 * The legend text at bar `idx` for swing pivots: a pivot found on this bar was confirmed
 * `lag` bars later, so it is read from the values `lag` bars on ("pivot high 123.4
 * (confirmed 5 bars later)"). A dash when no pivot sits on this bar, or when it is not
 * confirmed inside the window yet.
 */
export function pivotLegend(
  high: ArrayLike<number>,
  low: ArrayLike<number>,
  lag: number,
  idx: number,
): string {
  const at = idx + Math.trunc(lag);
  const parts: string[] = [];
  const h = at < high.length ? (high[at] ?? Number.NaN) : Number.NaN;
  const l = at < low.length ? (low[at] ?? Number.NaN) : Number.NaN;
  const note = `(confirmed ${String(Math.trunc(lag))} bars later)`;
  if (Number.isFinite(h)) parts.push(`pivot high ${priceText(h)} ${note}`);
  if (Number.isFinite(l)) parts.push(`pivot low ${priceText(l)} ${note}`);
  return parts.length === 0 ? "\u2014" : parts.join(", ");
}

/**
 * Divergence markers for the flow pane: an up arrow where the price rose but the volume
 * did not back it (+1), a down arrow where it fell the same way (-1). No text on the
 * chart; the legend names it. Bars with no flag (NaN) or none (0) get no marker.
 */
export function divergenceMarkers(
  times: ArrayLike<number>,
  div: ArrayLike<number>,
  tokens: MarkerTokens,
): SeriesMarker<UTCTimestamp>[] {
  const out: SeriesMarker<UTCTimestamp>[] = [];
  for (let i = 0; i < times.length; i++) {
    const d = div[i] ?? Number.NaN;
    if (Number.isNaN(d) || d === 0) continue;
    const up = d > 0;
    out.push({
      time: (times[i] ?? 0) as UTCTimestamp,
      position: up ? "belowBar" : "aboveBar",
      shape: up ? "arrowUp" : "arrowDown",
      color: up ? tokens.rise : tokens.fall,
    });
  }
  return out;
}

/** The result and the window do not describe the same bars. */
export class IndicatorMisalignedError extends Error {
  constructor(detail: string) {
    super(`The indicators do not line up with the chart's bars: ${detail}.`);
    this.name = "IndicatorMisalignedError";
  }
}

export interface SeriesPoint {
  time: UTCTimestamp;
  value?: number;
}

/**
 * The points of `column` for the window's bars. Rows are matched by UTC `ts`: the result
 * must hold exactly the window's bars between its first and last bar (same count, same
 * `ts`), else this throws `IndicatorMisalignedError`. A null (NaN) becomes a whitespace
 * point, never a zero. Times are the display times, as for the candles.
 */
export function seriesData(
  win: Pick<BarWindow, "ts" | "tsDisplay">,
  result: Pick<IndicatorResult, "ts">,
  column: Pick<IndicatorColumn, "values">,
): SeriesPoint[] {
  const n = win.ts.length;
  if (n === 0) return [];
  const rows = result.ts.length;
  if (column.values.length !== rows)
    throw new IndicatorMisalignedError(
      "a column's length differs from its rows",
    );
  const first = lowerBound(result.ts, win.ts[0] ?? 0);
  if (first + n > rows)
    throw new IndicatorMisalignedError(
      `${String(n)} bars in the window, ${String(rows - first)} rows from its first bar`,
    );
  const out = new Array<SeriesPoint>(n);
  for (let i = 0; i < n; i++) {
    if (result.ts[first + i] !== win.ts[i])
      throw new IndicatorMisalignedError(
        `bar ${String(i)} has a different time`,
      );
    const time = ((win.tsDisplay[i] ?? 0) / 1000) as UTCTimestamp;
    const v = column.values[first + i];
    out[i] = v === undefined || Number.isNaN(v) ? { time } : { time, value: v };
  }
  return out;
}

/** Each sub-pane's share of the chart's height. */
export const SUB_PANE_RATIO = 0.18;
/** The price pane never gets less than this share. */
export const PRICE_PANE_MIN = 0.3;

/**
 * Stretch factors for price, volume, then one pane per sub instrument. The volume pane
 * keeps its `volumeRatio`; each sub-pane takes `SUB_PANE_RATIO`; the price pane gets the
 * rest, at least `PRICE_PANE_MIN` (the others shrink together to make room).
 */
export function paneStretch(volumeRatio: number, subs: number): number[] {
  const below = volumeRatio + SUB_PANE_RATIO * subs;
  let price = 1 - below;
  let scale = 1;
  if (price < PRICE_PANE_MIN) {
    price = PRICE_PANE_MIN;
    scale = (1 - PRICE_PANE_MIN) / below;
  }
  return [
    price,
    volumeRatio * scale,
    ...Array.from({ length: subs }, () => SUB_PANE_RATIO * scale),
  ];
}

/** True when the price pane's floor decides the layout, so the volume ratio has no effect. */
export function priceFloorBinds(volumeRatio: number, subs: number): boolean {
  return 1 - (volumeRatio + SUB_PANE_RATIO * subs) < PRICE_PANE_MIN;
}

/** The share of the pane area under the price pane (the splitter's position). */
export function belowPriceShare(volumeRatio: number, subs: number): number {
  const sizes = paneStretch(volumeRatio, subs);
  const total = sizes.reduce((a, b) => a + b, 0);
  return 1 - (sizes[0] ?? 0) / total;
}

/** The volume share that puts the price pane's border at `below` (the splitter drag). */
export function volumeRatioFromBelow(below: number, subs: number): number {
  return below - SUB_PANE_RATIO * subs;
}

/**
 * `values` moved by `offset` bars along the index: the value at bar i appears at bar
 * i + offset (positive is later in time). A point whose target falls outside the series
 * is dropped (no future bars are invented, nothing before the first); vacated slots are
 * NaN. The result is as long as the input.
 */
export function displaceByIndex(
  values: Float64Array,
  offset: number,
): Float64Array {
  const n = values.length;
  const out = new Float64Array(n).fill(Number.NaN);
  const d = Math.trunc(offset);
  for (let i = 0; i < n; i++) {
    const j = i + d;
    if (j >= 0 && j < n) out[j] = values[i] ?? Number.NaN;
  }
  return out;
}

/** Ichimoku's displacement (the kijun period) when the instance sets none. */
export const ICHIMOKU_KIJUN_DEFAULT = 26;

/**
 * How many bars an output is moved: Ichimoku's senkou spans forward by the instance's
 * kijun period, the chikou back by it, every other output not at all.
 */
export function displacementFor(
  id: string,
  output: string,
  params: Record<string, number>,
  kijunDefault = ICHIMOKU_KIJUN_DEFAULT,
): number {
  if (id !== "ichimoku") return 0;
  const d = params.kijun ?? kijunDefault;
  if (output === "senkou_a" || output === "senkou_b") return d;
  if (output === "chikou") return -d;
  return 0;
}
