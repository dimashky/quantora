/**
 * The price chart: Lightweight Charts v5, candles over a volume pane (22 % of the height
 * unless the layout says otherwise; a splitter over the pane border resizes it, by pointer
 * or keyboard), provenance marks in amber, and a legend that follows the crosshair.
 *
 * The chart is created once per mount and fed from the window's typed arrays in one pass.
 * When the visible range nears an edge of the window it asks for the next page there
 * (`onEdge`); when a merge changes the window, the view is moved by the bars added or
 * dropped in front, so the same bars stay on screen.
 * Colours come from the live tokens; a theme or colour-blind switch re-applies options
 * without recreating anything. The legend is painted straight into the DOM on crosshair
 * moves, so hovering never re-renders React.
 */

import {
  CandlestickSeries,
  ColorType,
  CrosshairMode,
  HistogramSeries,
  type CandlestickData,
  type HistogramData,
  type IChartApi,
  type IPriceLine,
  type ISeriesApi,
  type ISeriesMarkersPluginApi,
  LineSeries,
  type LineSeriesPartialOptions,
  LineStyle,
  type LogicalRange,
  type MouseEventParams,
  type Time,
  type UTCTimestamp,
  createChart,
  createSeriesMarkers,
} from "lightweight-charts";
import {
  type CSSProperties,
  useCallback,
  useEffect,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
} from "react";

import { Splitter } from "./Splitter";
import {
  LAYOUT_DEFAULTS,
  VOLUME_MAX,
  VOLUME_MIN,
  VOLUME_STEP,
  clampVolumeRatio,
} from "./layout";

import { CANVAS_FONT, type ColorTokens } from "../../design/tokens";
import {
  type IndicatorDef,
  type IndicatorResult,
  columnPrefixFor,
} from "../../engine/indicators";
import {
  FLAG_GAP,
  FLAG_MISSING_VOLUME,
  FLAG_OHLC_INVALID,
  FLAG_OUTLIER,
  FLAG_REVISED,
  FLAG_ZERO_VOLUME,
  type Timeframe,
} from "../../engine/bars";
import { afterPaint, markLaunch } from "../../shell/launchTiming";
import { useChartColors, withAlpha } from "../../shared/chartColors";
import { formatInZone, formatUtc, shiftToZone } from "../../shared/time";
import { nameAttribution } from "../../shared/chartAttribution";
import { EDGE_BARS, type Edge, isIntraday } from "./data";
import {
  formatBarTime,
  formatDate,
  formatCompact,
  formatPrice,
  issueLabel,
  plural,
} from "./format";
import { CloudPrimitive } from "./cloudPrimitive";
import { type Level, MAX_LEVEL_LINES, levelLineOptions } from "./levelLines";
import {
  type Detection,
  type LineSpec,
  lineSeriesData,
  patternLines,
} from "./patternLines";
import { ProvenanceMarks } from "./gapPrimitive";
import {
  DrawingContextMenu,
  type DrawingContextTarget,
} from "./DrawingContextMenu";
import { type Drawing, drawingColor, drawingSpecs } from "./drawings";
import {
  type DrawingInteraction,
  ManualDrawingLayer,
} from "./ManualDrawingLayer";
import type { ManualDrawings } from "./useManualDrawings";
import { ZonesPrimitive } from "./zonePrimitive";
import { NO_VOLUME_TEXT, deriveStates } from "./deriveStates";
import type { IndicatorStatus } from "./useIndicators";
import {
  type ChartIndicator,
  DIVERGENCE_TEXT,
  IndicatorMisalignedError,
  MARKER_TARGET,
  breakoutMarkers,
  displaceByIndex,
  displacementFor,
  type OutputPlacement,
  PLACEMENT,
  REFERENCE_LINES,
  belowPriceShare,
  divergenceMarkers,
  paneStretch,
  pivotLegend,
  priceFloorBinds,
  seriesData,
  swingMarkers,
  volumeRatioFromBelow,
} from "./indicatorSeries";
import { type BarWindow, lowerBound, viewShift } from "./window";
import {
  FEED_LABEL,
  type FormingCandle,
  type LiveCandleFrame,
} from "./liveCandle";

/** Bars in view when a dataset opens (the rest are a scroll away). */
const INITIAL_BARS = 160;
const MIN_SLOTS = 60;
/** The time axis under the panes, in px: the panes share the height above it. */
const TIME_AXIS_PX = 28;

const FLAG_NAMES: readonly (readonly [number, string])[] = [
  [FLAG_GAP, "gap"],
  [FLAG_MISSING_VOLUME, "missing_volume"],
  [FLAG_ZERO_VOLUME, "zero_volume"],
  [FLAG_OHLC_INVALID, "ohlc_invalid"],
  [FLAG_OUTLIER, "outlier"],
  [FLAG_REVISED, "revised"],
];

/** A request to bring a bar into view; `nonce` repeats a request for the same time. */
export interface ChartFocus {
  ts: number;
  nonce: number;
}

export interface ChartProps {
  /** The bars to draw, with their dataset, timeframe and display zone. */
  win: BarWindow;
  live?: LiveCandleFrame | null;
  precision: number;
  focus?: ChartFocus | null;
  /** The visible range came within `EDGE_BARS` of an edge that has more bars past it. */
  onEdge: (edge: Edge) => void;
  onViewport?: (
    key: string,
    range: { from: number; to: number } | null,
  ) => void;
  /** A click on the chart: the bar (UTC ms) and price under it, for "ask about this". */
  onPin?: (pin: { ts: number; price: number }) => void;
  /** The volume pane's share of the pane area. */
  volumeRatio?: number;
  /** Shows the volume splitter; called with the new share. */
  onVolumeRatio?: (ratio: number) => void;
  /**
   * Jump to now, when the window stops short of the dataset's latest bar: load the
   * latest bars (the window is rebuilt); the view moves there once they arrive.
   */
  onLatest?: () => void;
  /**
   * Indicators to draw: overlays on the price pane, each sub-pane instrument in a pane
   * of its own. `result` is for this window's bars (null while it loads); `defs` is the
   * registry, to name each output's column.
   */
  indicators?: {
    items: ChartIndicator[];
    result: IndicatorResult | null;
    defs: IndicatorDef[];
    /** The hook's status: `calculating` shows the chip (the drawn values stay). */
    status?: IndicatorStatus;
  };
  /** The result's rows do not match the window's bars: nothing was drawn for it. */
  onIndicatorsMisaligned?: () => void;
  /**
   * Support and resistance lines on the price pane, from the Structure toggle. `key` is
   * the window key the levels were calculated for: lines only draw while it is the key of
   * `win`, so another dataset never shows them. Null (toggle off, not yet answered) draws
   * none.
   */
  levels?: { key: string; items: readonly Level[] } | null;
  /**
   * Chart patterns on the price pane, from the Patterns toggle: each as lines through its
   * defining points with a label at the end. `key` is the window key they were calculated
   * for; they only draw while it is the key of `win`. Null (toggle off, not yet answered)
   * draws none.
   */
  patterns?: { key: string; items: readonly Detection[] } | null;
  manualDrawings?: ManualDrawings | undefined;
  /**
   * The assistant's drawings for this chart: levels, trend lines, zones and marks. `key` is
   * the window key they belong to; they only draw while it is the key of `win`. Each is named
   * "AI" on the chart.
   */
  drawings?: { key: string; items: readonly Drawing[] } | null;
  /** A stored forecast projected beyond the candles for the active window. */
  forecast?: {
    key: string;
    lines: readonly {
      label: string;
      role: "middle" | "low" | "high" | "recorded";
      points: readonly { time: number; value: number }[];
    }[];
  } | null;
}

interface Handles {
  chart: IChartApi;
  candles: ISeriesApi<"Candlestick">;
  volume: ISeriesApi<"Histogram">;
  marks: ProvenanceMarks;
}

function chartOptions(c: ColorTokens) {
  const grid = withAlpha(c.hairline, 0.55);
  const cross = withAlpha(c.mist, 0.5);
  return {
    layout: {
      background: { type: ColorType.Solid, color: c.night },
      textColor: c.mist,
      fontFamily: CANVAS_FONT,
      fontSize: 12,
      attributionLogo: true,
      panes: {
        // The splitter over the border is the one way to resize: the layout remembers it.
        enableResize: false,
        separatorColor: c.hairline,
        separatorHoverColor: withAlpha(c.mist, 0.18),
      },
    },
    grid: {
      vertLines: { color: grid, style: LineStyle.Solid },
      horzLines: { color: grid, style: LineStyle.Solid },
    },
    crosshair: {
      mode: CrosshairMode.Normal,
      vertLine: {
        color: cross,
        labelBackgroundColor: c.raised,
        style: LineStyle.Dashed,
      },
      horzLine: {
        color: cross,
        labelBackgroundColor: c.raised,
        style: LineStyle.Dashed,
      },
    },
    rightPriceScale: { borderColor: c.hairline },
    timeScale: { borderColor: c.hairline },
  };
}

function candleOptions(c: ColorTokens) {
  return {
    upColor: c.rise,
    downColor: c.fall,
    wickUpColor: c.rise,
    wickDownColor: c.fall,
    borderVisible: false,
  };
}

function volumeData(win: BarWindow, c: ColorTokens): HistogramData[] {
  const up = withAlpha(c.rise, 0.42);
  const down = withAlpha(c.fall, 0.42);
  const n = win.ts.length;
  const out = new Array<HistogramData>(n);
  for (let i = 0; i < n; i++) {
    const open = win.o[i] ?? 0;
    const close = win.c[i] ?? 0;
    out[i] = {
      time: ((win.tsDisplay[i] ?? 0) / 1000) as UTCTimestamp,
      value: win.v[i] ?? 0,
      color: close >= open ? up : down,
    };
  }
  return out;
}

function candleData(win: BarWindow): CandlestickData[] {
  const n = win.ts.length;
  const out = new Array<CandlestickData>(n);
  for (let i = 0; i < n; i++) {
    out[i] = {
      time: ((win.tsDisplay[i] ?? 0) / 1000) as UTCTimestamp,
      open: win.o[i] ?? 0,
      high: win.h[i] ?? 0,
      low: win.l[i] ?? 0,
      close: win.c[i] ?? 0,
    };
  }
  return out;
}

/** Index of the first bar at or after `ts` (the last bar if none). */
function indexAtOrAfter(ts: Float64Array, target: number): number {
  return Math.min(lowerBound(ts, target), Math.max(0, ts.length - 1));
}

interface LegendState {
  win: BarWindow;
  precision: number;
}

interface FormingLegend {
  point: FormingCandle;
  time: UTCTimestamp;
  feed: LiveCandleFrame["feed"];
}

/** The bar's open time in the display zone, with the real UTC time alongside. */
function legendTime(
  ts: number,
  tsDisplay: number,
  tf: Timeframe,
  zone: string,
): string {
  if (zone === "UTC") return formatBarTime(ts, tf);
  const shown = isIntraday(tf) ? formatInZone(ts, zone) : formatDate(tsDisplay);
  return `${shown} · ${formatUtc(ts)}`;
}

/** Writes bar `idx` (clamped; the last bar when off the data) into the legend's spans. */
function paintLegend(
  root: HTMLElement,
  state: LegendState,
  idx: number,
  forming?: FormingLegend,
): void {
  const { win: p, precision } = state;
  const { tf, zone } = p;
  const n = p.ts.length;
  if (n === 0) return;
  const i = Math.min(Math.max(0, idx), n - 1);
  const el = (k: string) => root.querySelector<HTMLElement>(`[data-k="${k}"]`);
  const put = (k: string, text: string) => {
    const e = el(k);
    if (e) e.textContent = text;
  };
  const point = forming?.point;
  const open = point?.open ?? p.o[i] ?? 0;
  const close = point?.close ?? p.c[i] ?? 0;
  const prev = point ? (p.c[i] ?? open) : i > 0 ? (p.c[i - 1] ?? open) : open;
  const change = prev === 0 ? 0 : ((close - prev) / prev) * 100;
  const fmt = (v: number | undefined) => formatPrice(v ?? 0, precision);
  put(
    "time",
    legendTime(
      point?.ts ?? p.ts[i] ?? 0,
      forming ? forming.time * 1000 : (p.tsDisplay[i] ?? 0),
      tf,
      zone,
    ),
  );
  put("o", fmt(open));
  put("h", fmt(point?.high ?? p.h[i]));
  put("l", fmt(point?.low ?? p.l[i]));
  put("c", fmt(close));
  put("chg", `${change >= 0 ? "+" : "−"}${Math.abs(change).toFixed(2)}%`);
  const chg = el("chg");
  if (chg) chg.dataset.dir = change >= 0 ? "rise" : "fall";
  put("v", forming ? "—" : formatCompact(p.v[i] ?? 0));
  const f = p.flags[i] ?? 0;
  const names = forming
    ? [`Forming · ${FEED_LABEL[forming.feed]}`]
    : FLAG_NAMES.filter(([bit]) => (f & bit) !== 0).map(([, k]) =>
        issueLabel(k),
      );
  put("flags", names.join(", "));
  const flags = el("flags");
  if (flags) flags.hidden = names.length === 0;
}

const SERIES_TOKENS = [
  "series1",
  "series2",
  "series3",
  "series4",
  "series5",
  "series6",
  "series7",
  "series8",
] as const;

function seriesColor(c: ColorTokens, colorIndex: number): string {
  return c[SERIES_TOKENS[colorIndex % SERIES_TOKENS.length] ?? "series1"];
}

const EMPTY_F64 = new Float64Array(0);

/** The bars Ichimoku's cloud is shifted by: the instance's kijun, else the registry's. */
function cloudShift(item: ChartIndicator, defs?: IndicatorDef[]): number {
  const def = defs?.find((d) => d.id === item.spec.id);
  return displacementFor(
    item.spec.id,
    "senkou_a",
    item.spec.params,
    def?.params.find((p) => p.name === "kijun")?.default,
  );
}

/** One drawn output of an indicator instance. */
interface IndPart {
  out: OutputPlacement;
  api: ISeriesApi<"Line"> | ISeriesApi<"Histogram">;
  /** Reference lines (RSI 30/70, relative volume 1.0), with their price. */
  lines: { line: IPriceLine; price: number }[];
}

interface IndEntry {
  item: ChartIndicator;
  sub: boolean;
  parts: IndPart[];
  /** Per output, one value per window bar (NaN for a gap): what the legend reads. */
  values: Map<string, Float64Array>;
  drawnWin: BarWindow | null;
  drawnResult: IndicatorResult | null;
  /** Ichimoku's cloud, attached to the candles (which outlive any indicator). */
  cloud: CloudPrimitive | null;
  /** Breakout and divergence markers, on the candles or on the first line of the pane. */
  marks: ISeriesMarkersPluginApi<Time> | null;
  /** What the markers are built from, kept to redraw them in new colours. */
  markData: MarkData | null;
}

/** Per-bar inputs of an indicator's markers, for the window they were drawn for. */
interface MarkData {
  times: Float64Array;
  /** Breakout's direction, pv_flow's divergence, swing's pivot highs. */
  dir: Float64Array;
  /** Breakout's relative volume, swing's pivot lows (pv_flow: the same as `dir`). */
  value: Float64Array;
  /** Swing's confirmation distance in bars; 0 for the others. */
  lag: number;
}

/** (Re)draws an entry's markers from its stored data, in the current colours. */
function refreshMarks(entry: IndEntry, c: ColorTokens): void {
  if (!entry.marks) return;
  const d = entry.markData;
  if (!d) {
    entry.marks.setMarkers([]);
    return;
  }
  const tokens = { rise: c.rise, fall: c.fall };
  const id = entry.item.spec.id;
  entry.marks.setMarkers(
    id === "breakout"
      ? breakoutMarkers(d.times, d.dir, d.value, tokens)
      : id === "swing"
        ? swingMarkers(d.times, d.dir, d.value, d.lag, tokens)
        : divergenceMarkers(d.times, d.dir, tokens),
  );
}

function lineOptions(
  color: string,
  out: OutputPlacement,
): LineSeriesPartialOptions {
  return {
    color,
    lineWidth:
      out.name === "mid" || out.name === "signal" || out.name === "chikou"
        ? 1
        : 2,
    // Dashed is the shape cue for "down" and for the signal line; colour is not alone.
    lineStyle:
      out.name === "signal" || out.side === "down"
        ? LineStyle.Dashed
        : LineStyle.Solid,
    priceLineVisible: false,
    lastValueVisible: false,
    crosshairMarkerVisible: false,
  };
}

/** One pattern line on the chart, and the label marker on its end when it has one. */
interface PatternDrawing {
  api: ISeriesApi<"Line">;
  label: ISeriesMarkersPluginApi<Time> | null;
}

/** A pattern line's look: solid when confirmed and dashed when not, in the direction's colour. */
function patternOptions(spec: LineSpec): LineSeriesPartialOptions {
  return {
    color: spec.color,
    lineWidth: spec.width,
    lineStyle: spec.dashed ? LineStyle.Dashed : LineStyle.Solid,
    priceLineVisible: false,
    lastValueVisible: false,
    crosshairMarkerVisible: false,
  };
}

function applyPartColor(
  part: IndPart,
  item: ChartIndicator,
  c: ColorTokens,
): void {
  const color = part.out.side
    ? part.out.side === "up"
      ? c.rise
      : c.fall
    : seriesColor(c, item.colorIndex);
  if (part.out.style === "histogram")
    (part.api as ISeriesApi<"Histogram">).applyOptions({
      color: withAlpha(color, 0.5),
    });
  else
    (part.api as ISeriesApi<"Line">).applyOptions(lineOptions(color, part.out));
  for (const { line } of part.lines)
    line.applyOptions({ color: withAlpha(c.mist, 0.7) });
}

function addEntry(
  chart: IChartApi,
  candles: ISeriesApi<"Candlestick">,
  item: ChartIndicator,
  c: ColorTokens,
): IndEntry {
  const place = PLACEMENT[item.spec.id];
  const sub = place?.kind === "sub";
  // A new pane goes after the last one; an overlay shares the price pane.
  const pane = sub ? chart.panes().length : 0;
  const parts: IndPart[] = (place?.outputs ?? []).map((out) => {
    const part: IndPart = {
      out,
      api:
        out.style === "histogram"
          ? chart.addSeries(
              HistogramSeries,
              {
                priceLineVisible: false,
                lastValueVisible: false,
                priceFormat: { type: "custom", formatter: formatCompact },
              },
              pane,
            )
          : chart.addSeries(LineSeries, lineOptions("", out), pane),
      lines: [],
    };
    if (out.style === "line" && out.name === place?.outputs[0]?.name) {
      for (const { value: price, label } of REFERENCE_LINES[item.spec.id] ??
        []) {
        part.lines.push({
          price,
          line: (part.api as ISeriesApi<"Line">).createPriceLine({
            price,
            color: c.mist,
            lineWidth: 1,
            lineStyle: LineStyle.Dashed,
            axisLabelVisible: false,
            title: label,
          }),
        });
      }
    }
    applyPartColor(part, item, c);
    return part;
  });
  let cloud: CloudPrimitive | null = null;
  if (item.spec.id === "ichimoku") {
    cloud = new CloudPrimitive();
    cloud.setColors(c.rise, c.fall);
    candles.attachPrimitive(cloud);
  }
  const target = MARKER_TARGET[item.spec.id];
  const host = target === "candles" ? candles : parts[0]?.api;
  const marks = target && host ? createSeriesMarkers(host, []) : null;
  return {
    item,
    sub,
    parts,
    values: new Map(),
    drawnWin: null,
    drawnResult: null,
    cloud,
    marks,
    markData: null,
  };
}

function removeEntry(
  chart: IChartApi,
  candles: ISeriesApi<"Candlestick">,
  entry: IndEntry,
): void {
  if (entry.cloud) candles.detachPrimitive(entry.cloud);
  entry.marks?.detach();
  // The library drops a pane when its last series goes.
  for (const part of entry.parts) chart.removeSeries(part.api);
}

function formatIndicator(id: string, v: number | undefined, precision: number) {
  if (v === undefined || Number.isNaN(v)) return "\u2014";
  if (PLACEMENT[id]?.kind === "overlay" || id === "atr")
    return formatPrice(v, precision);
  return id === "obv" || id === "ad" ? formatCompact(v) : v.toFixed(2);
}

/**
 * Writes bar `idx` of `win` (the last bar when off the data) into the indicator legend.
 * The values belong to the window the series were drawn for, which may differ from `win`
 * (a page merged since): the bar is found there by its UTC time, else a dash.
 */
function paintIndicators(
  root: HTMLElement,
  entries: Map<string, IndEntry>,
  precision: number,
  win: BarWindow,
  idx: number,
): void {
  const n = win.ts.length;
  if (n === 0) return;
  const ts = win.ts[Math.min(Math.max(0, idx), n - 1)] ?? 0;
  for (const el of root.querySelectorAll<HTMLElement>("[data-ik]")) {
    const entry = entries.get(el.dataset.ik ?? "");
    if (!entry) continue;
    const drawn = entry.drawnWin;
    const at = drawn ? lowerBound(drawn.ts, ts) : -1;
    const found = drawn !== null && drawn.ts[at] === ts;
    const id = entry.item.spec.id;
    if (id === "breakout") {
      const d = found ? entry.values.get("dir")?.[at] : undefined;
      const v = found ? entry.values.get("value")?.[at] : undefined;
      el.textContent =
        d === undefined || Number.isNaN(d) || d === 0
          ? "\u2014"
          : `breakout ${d > 0 ? "up" : "down"}, relative volume ${
              v === undefined || Number.isNaN(v)
                ? "\u2014"
                : `${v.toFixed(1)}\u00d7`
            }`;
      continue;
    }
    if (id === "swing") {
      const lag = entry.values.get("lag")?.find((v) => !Number.isNaN(v));
      const high = found ? entry.values.get("high") : undefined;
      const low = found ? entry.values.get("low") : undefined;
      el.textContent =
        lag === undefined || !high || !low
          ? "\u2014"
          : pivotLegend(high, low, lag, at);
      continue;
    }
    const text = entry.parts
      .filter((p) => p.out.side !== "down")
      .map((p) => {
        const v = found ? entry.values.get(p.out.name)?.[at] : undefined;
        const text = formatIndicator(entry.item.spec.id, v, precision);
        if (!p.out.side) return text;
        // A split line reads as text too: the direction at this bar, not colour alone.
        const d = found ? entry.values.get("direction")?.[at] : undefined;
        return d === undefined || Number.isNaN(d) || text === "\u2014"
          ? text
          : `${text} ${d > 0 ? "up" : "down"}`;
      })
      .join("  ");
    // A divergence is named in words too: the arrow's direction is not the only cue.
    const div = found ? entry.values.get("div")?.[at] : undefined;
    el.textContent =
      id === "pv_flow" && div !== undefined && !Number.isNaN(div) && div !== 0
        ? `${text}  ${DIVERGENCE_TEXT[div > 0 ? "up" : "down"]}`
        : text;
  }
}

/** The latest bar in view, at the current zoom, with the usual room on its right. */
function showLatest(h: Handles, n: number) {
  const ts = h.chart.timeScale();
  const range = ts.getVisibleLogicalRange();
  const width = range ? range.to - range.from : INITIAL_BARS;
  ts.setVisibleLogicalRange({ from: n + 6 - width, to: n + 6 });
}

/** Two chevrons pointing right: to the latest bar. */
function NowGlyph() {
  return (
    <svg width="12" height="12" viewBox="0 0 12 12" aria-hidden="true">
      <path
        d="M2.5 3l3 3-3 3M6.5 3l3 3-3 3"
        fill="none"
        stroke="currentColor"
        strokeWidth="1.5"
        strokeLinecap="round"
        strokeLinejoin="round"
      />
    </svg>
  );
}

export function Chart({
  win,
  live,
  precision,
  focus,
  onEdge,
  onViewport,
  onPin,
  volumeRatio = LAYOUT_DEFAULTS.volumeRatio,
  onVolumeRatio,
  onLatest,
  indicators,
  onIndicatorsMisaligned,
  levels,
  patterns,
  drawings,
  manualDrawings,
  forecast,
}: ChartProps) {
  const colors = useChartColors();
  const hostRef = useRef<HTMLDivElement>(null);
  const handles = useRef<Handles | null>(null);
  const drawingInteraction = useRef<DrawingInteraction | null>(null);
  const [drawingContext, setDrawingContext] =
    useState<DrawingContextTarget | null>(null);
  const contextDrawing =
    drawingContext?.key === win.key && !manualDrawings?.hidden
      ? manualDrawings?.items.find((item) => item.id === drawingContext.id)
      : undefined;
  if (drawingContext && !contextDrawing) setDrawingContext(null);
  const drawingClick = useRef<{ x: number; y: number; expires: number } | null>(
    null,
  );
  const suppressDrawingClick = useCallback(
    (point: { x: number; y: number }) => {
      drawingClick.current = { ...point, expires: performance.now() + 300 };
    },
    [],
  );
  const registerDrawingInteraction = useCallback(
    (interaction: DrawingInteraction | null) => {
      drawingInteraction.current = interaction;
    },
    [],
  );
  const forming = useRef<{
    series: ISeriesApi<"Candlestick">;
    legend: FormingLegend;
    colors: ColorTokens;
    precision: number;
  } | null>(null);
  const liveLine = useRef<IPriceLine | null>(null);
  const crosshairTime = useRef<Time | undefined>(undefined);
  const legendRef = useRef<HTMLDivElement>(null);
  const tf: Timeframe = win.tf;
  const datasetKey = `${String(win.instrumentId)}:${win.tf}:${win.source}`;
  // The latest props, for the handlers (subscribed once).
  const latest = useRef({ win, precision, onEdge, onViewport, onPin });
  useLayoutEffect(() => {
    latest.current = { win, precision, onEdge, onViewport, onPin };
  });
  const indLegendRef = useRef<HTMLDivElement>(null);
  // The indicator instances on the chart, by key.
  const ind = useRef(new Map<string, IndEntry>());
  const paint = (idx: number, preview?: FormingLegend) => {
    if (legendRef.current)
      paintLegend(legendRef.current, latest.current, idx, preview);
    if (indLegendRef.current)
      paintIndicators(
        indLegendRef.current,
        ind.current,
        latest.current.precision,
        latest.current.win,
        idx,
      );
  };
  const indItems = (indicators?.items ?? []).filter(
    (i) => PLACEMENT[i.spec.id],
  );
  const indResult = indicators?.result ?? null;
  const indDefs = indicators?.defs;
  const states = useMemo(
    () =>
      deriveStates(
        indResult?.evidence ?? null,
        indDefs ?? [],
        indItems.map((i) => i.spec),
        indicators?.status ?? "idle",
        indResult
          ? { count: indResult.ts.length, flags: indResult.flags }
          : undefined,
      ),
    // `indItems` is derived from `indicators?.items` each render.
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [indResult, indDefs, indicators?.items, indicators?.status],
  );
  const noVolumeKey = Object.keys(states.noVolume).sort().join("|");
  const subKeys = indItems
    .filter((i) => PLACEMENT[i.spec.id]?.kind === "sub")
    .map((i) => i.key)
    .join("|");
  const subCount = subKeys === "" ? 0 : subKeys.split("|").length;
  const floorBinds = priceFloorBinds(volumeRatio, subCount);
  const latestMisaligned = useRef(onIndicatorsMisaligned);
  useLayoutEffect(() => {
    latestMisaligned.current = onIndicatorsMisaligned;
  });
  // The level lines on the candles, kept to remove them.
  const levelLines = useRef<IPriceLine[]>([]);
  const clearLevelLines = () => {
    const h = handles.current;
    for (const line of levelLines.current) h?.candles.removePriceLine(line);
    levelLines.current = [];
  };
  // The pattern lines (and their end labels) on the price pane, kept to remove them.
  const patternSeries = useRef<PatternDrawing[]>([]);
  const forecastSeries = useRef<ISeriesApi<"Line">[]>([]);
  const drawnLines = useRef<IPriceLine[]>([]);
  const drawnSeries = useRef<PatternDrawing[]>([]);
  const drawnZones = useRef<ZonesPrimitive | null>(null);
  const clearDrawings = () => {
    const h = handles.current;
    for (const line of drawnLines.current) h?.candles.removePriceLine(line);
    drawnLines.current = [];
    for (const d of drawnSeries.current) {
      d.label?.detach();
      h?.chart.removeSeries(d.api);
    }
    drawnSeries.current = [];
    if (drawnZones.current) {
      h?.candles.detachPrimitive(drawnZones.current);
      drawnZones.current = null;
    }
  };
  const clearPatternSeries = () => {
    const h = handles.current;
    for (const d of patternSeries.current) {
      d.label?.detach();
      h?.chart.removeSeries(d.api);
    }
    patternSeries.current = [];
  };
  // The window last drawn, to keep the view on the same bars across a merge.
  const drawn = useRef<BarWindow | null>(null);
  // True while the chart applies new data itself. Lightweight Charts reports range
  // changes synchronously from inside setData (and follows new bars on the right when
  // the last one is in view); those are not the user moving toward an edge, and asking
  // for another page on them would chain reads until the dataset ran out.
  const applying = useRef(false);
  // The latest bar is out of view (or not in the window): offer Jump to now.
  const [away, setAway] = useState(false);
  // Jump to now asked for while the latest bars were still loading.
  const pendingNow = useRef(false);
  const latestOnLatest = useRef(onLatest);
  useLayoutEffect(() => {
    latestOnLatest.current = onLatest;
  });

  // Create once.
  useLayoutEffect(() => {
    const host = hostRef.current;
    if (!host) return;
    const indEntries = ind.current;
    const c = colors;
    const chart = createChart(host, {
      autoSize: true,
      ...chartOptions(c),
      timeScale: {
        borderColor: c.hairline,
        rightOffset: 6,
        barSpacing: 7,
        minBarSpacing: 0.5,
        timeVisible: true,
        secondsVisible: false,
      },
      rightPriceScale: {
        borderColor: c.hairline,
        scaleMargins: { top: 0.12, bottom: 0.06 },
      },
      localization: { locale: "en-GB" },
    });
    const unnamed = nameAttribution(host);
    const candles = chart.addSeries(CandlestickSeries, candleOptions(c), 0);
    const volume = chart.addSeries(
      HistogramSeries,
      {
        priceFormat: { type: "custom", formatter: formatCompact },
        priceLineVisible: false,
        lastValueVisible: false,
      },
      1,
    );
    // The pane shares are applied by the effect below.
    const marks = new ProvenanceMarks();
    marks.setColor(c.amber);
    candles.attachPrimitive(marks);
    handles.current = { chart, candles, volume, marks };

    const onMove = (param: MouseEventParams) => {
      drawingInteraction.current?.move(param);
      const n = latest.current.win.ts.length;
      const logical = param.logical;
      const preview = forming.current?.legend;
      crosshairTime.current = param.time;
      paint(
        logical === undefined || logical < 0 || logical >= n
          ? n - 1
          : Math.round(logical),
        preview?.time === param.time ? preview : undefined,
      );
    };
    chart.subscribeCrosshairMove(onMove);

    const onClick = (param: MouseEventParams) => {
      const placed = drawingClick.current;
      drawingClick.current = null;
      if (
        placed &&
        param.paneIndex === 0 &&
        param.point &&
        placed.expires > performance.now() &&
        Math.hypot(param.point.x - placed.x, param.point.y - placed.y) < 3
      )
        return;
      if (drawingInteraction.current?.click(param)) return;
      const { win: w, onPin: pin } = latest.current;
      const y = param.point?.y;
      if (!pin || param.logical === undefined || y === undefined) return;
      const ts = w.ts[Math.round(param.logical)];
      const price = candles.coordinateToPrice(y);
      if (ts !== undefined && price !== null) pin({ ts, price });
    };
    chart.subscribeClick(onClick);

    // Near an edge with more bars past it: ask for the next page there.
    const onRange = (range: LogicalRange | null) => {
      if (!range) return;
      const { win: w, onEdge: ask, onViewport } = latest.current;
      const n = w.ts.length;
      if (n === 0) return;
      // The first bar in view (UTC ms), for the e2e check that scrolling back moves it.
      const first = Math.min(n - 1, Math.max(0, Math.ceil(range.from)));
      host.dataset.firstVisibleTs = String(w.ts[first] ?? "");
      const left = w.ts[Math.max(0, Math.ceil(range.from))];
      const right = w.ts[Math.min(n - 1, Math.floor(range.to))];
      onViewport?.(
        w.key,
        left !== undefined && right !== undefined && left <= right
          ? { from: left, to: right }
          : null,
      );
      setAway(w.hasMoreAfter || range.to < n - 1);
      if (applying.current) return;
      if (w.hasMoreBefore && range.from < EDGE_BARS) ask("older");
      if (w.hasMoreAfter && range.to > n - 1 - EDGE_BARS) ask("newer");
    };
    chart.timeScale().subscribeVisibleLogicalRangeChange(onRange);

    // Geist arrives from the bundle; repaint the axes once it has.
    let alive = true;
    void document.fonts.ready.then(() => {
      if (alive) chart.applyOptions({ layout: { fontFamily: CANVAS_FONT } });
    });

    return () => {
      alive = false;
      drawingInteraction.current?.detach();
      // Lines go before the chart does (an unmount is one of the ways they are removed).
      for (const line of levelLines.current) candles.removePriceLine(line);
      levelLines.current = [];
      for (const d of patternSeries.current) {
        d.label?.detach();
        chart.removeSeries(d.api);
      }
      patternSeries.current = [];
      for (const series of forecastSeries.current) chart.removeSeries(series);
      forecastSeries.current = [];
      for (const line of drawnLines.current) candles.removePriceLine(line);
      drawnLines.current = [];
      for (const d of drawnSeries.current) {
        d.label?.detach();
        chart.removeSeries(d.api);
      }
      drawnSeries.current = [];
      if (drawnZones.current) candles.detachPrimitive(drawnZones.current);
      drawnZones.current = null;
      chart.unsubscribeClick(onClick);
      chart.unsubscribeCrosshairMove(onMove);
      chart.timeScale().unsubscribeVisibleLogicalRangeChange(onRange);
      candles.detachPrimitive(marks);
      indEntries.clear();
      unnamed();
      chart.remove();
      handles.current = null;
      forming.current = null;
      liveLine.current = null;
      crosshairTime.current = undefined;
    };
    // Colours are applied by the effect below; the chart is created once.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  // Theme and colour-blind switches.
  useEffect(() => {
    const h = handles.current;
    if (!h) return;
    h.chart.applyOptions(chartOptions(colors));
    h.candles.applyOptions(candleOptions(colors));
    h.marks.setColor(colors.amber);
  }, [colors]);

  // Data.
  useEffect(() => {
    const h = handles.current;
    if (!h) return;
    h.candles.applyOptions({
      priceFormat: {
        type: "custom",
        minMove: 10 ** -precision,
        formatter: (p: number) => formatPrice(p, precision),
      },
    });
    h.chart.applyOptions({
      timeScale: { timeVisible: isIntraday(tf) },
    });
    const prev = drawn.current;
    const range = h.chart.timeScale().getVisibleLogicalRange();
    applying.current = true;
    try {
      h.candles.setData(candleData(win));
      h.volume.setData(volumeData(win, colors));
      h.marks.setBars(win.ts, win.flags, win.h);
      drawn.current = win;
      // The same request, merged: keep the same bars in view. A view on the latest bar
      // of a window that reaches the dataset's end keeps following it instead.
      if (prev && prev !== win && prev.key === win.key && range) {
        const followsLatest =
          !prev.hasMoreAfter && range.to >= prev.ts.length - 1;
        if (!followsLatest) {
          const shift = viewShift(prev, win);
          h.chart.timeScale().setVisibleLogicalRange({
            from: range.from + shift,
            to: range.to + shift,
          });
        }
      }
      if (pendingNow.current && !win.hasMoreAfter) {
        pendingNow.current = false;
        showLatest(h, win.ts.length);
        setAway(false);
      } else {
        const now = h.chart.timeScale().getVisibleLogicalRange();
        setAway(
          win.hasMoreAfter || (now !== null && now.to < win.ts.length - 1),
        );
      }
    } finally {
      applying.current = false;
    }
    paint(win.ts.length - 1);
    if (win.ts.length > 0) {
      afterPaint(() => {
        markLaunch("chart-ready");
      });
    }
    // Colours alone re-colour the volume below, without moving the view.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [win, precision, tf]);

  useEffect(() => {
    const h = handles.current;
    if (!h) return;
    const active = live?.status === "live" && !win.hasMoreAfter ? live : null;
    const point = active?.candle;
    const last = win.ts.at(-1);
    if (active?.price != null) {
      const style = {
        price: active.price,
        color: colors.accent,
        lineStyle: LineStyle.Dashed,
        axisLabelVisible: true,
        title: active.feed === "binance" ? "Live" : FEED_LABEL[active.feed],
      };
      if (liveLine.current) liveLine.current.applyOptions(style);
      else {
        liveLine.current = h.candles.createPriceLine(style);
        h.candles.applyOptions({
          lastValueVisible: false,
          priceLineVisible: false,
        });
      }
    } else if (liveLine.current) {
      h.candles.removePriceLine(liveLine.current);
      liveLine.current = null;
      h.candles.applyOptions({
        lastValueVisible: true,
        priceLineVisible: true,
      });
    }
    // A preview belongs to the chart's right edge and never enters its saved bar window.
    const scale = h.chart.timeScale();
    const range = scale.getVisibleLogicalRange();
    const preserve = range !== null && range.to < win.ts.length - 1;
    const wasApplying = applying.current;
    applying.current = true;
    try {
      const legend = legendRef.current;
      if (!active || !point || last === undefined || point.ts <= last) {
        if (forming.current) {
          if (legend && crosshairTime.current === forming.current.legend.time)
            paintLegend(legend, { win, precision }, win.ts.length - 1);
          h.chart.removeSeries(forming.current.series);
          forming.current = null;
          if (preserve) scale.setVisibleLogicalRange(range);
        }
        return;
      }
      const options = {
        ...candleOptions(colors),
        upColor: withAlpha(colors.rise, 0.23),
        downColor: withAlpha(colors.fall, 0.23),
        borderUpColor: colors.rise,
        borderDownColor: colors.fall,
        borderVisible: true,
        lastValueVisible: false,
        priceLineVisible: false,
        priceFormat: {
          type: "custom" as const,
          minMove: 10 ** -precision,
          formatter: (price: number) => formatPrice(price, precision),
        },
      };
      const previous = win.tsDisplay.at(-1);
      const shifted = shiftToZone(
        Float64Array.of(point.ts),
        win.zone,
        previous === undefined ? undefined : { prevShifted: previous },
      );
      const time = ((shifted[0] ?? point.ts) / 1000) as UTCTimestamp;
      const data = {
        time,
        open: point.open,
        high: point.high,
        low: point.low,
        close: point.close,
      };
      const before = forming.current;
      const series =
        before?.series ?? h.chart.addSeries(CandlestickSeries, options, 0);
      if (
        before &&
        (before.colors !== colors || before.precision !== precision)
      )
        series.applyOptions(options);
      const preview = { point, time, feed: active.feed };
      forming.current = { series, legend: preview, colors, precision };
      if (time === before?.legend.time) series.update(data);
      else {
        series.setData([data]);
        if (preserve) scale.setVisibleLogicalRange(range);
      }
      if (legend && crosshairTime.current === time)
        paintLegend(legend, { win, precision }, win.ts.length - 1, preview);
      else if (legend && before && crosshairTime.current === before.legend.time)
        paintLegend(legend, { win, precision }, win.ts.length - 1);
    } finally {
      applying.current = wasApplying;
    }
  }, [win, live, colors, precision]);

  useEffect(() => {
    if (drawn.current === win)
      handles.current?.volume.setData(volumeData(win, colors));
    // A new window is drawn (volume included) by the data effect.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [colors]);

  // Indicators: one set of series per instance, made and removed with the selection,
  // coloured by selection order, and fed from the result aligned to the window's bars.
  useEffect(() => {
    const h = handles.current;
    if (!h) return;
    const entries = ind.current;
    const want = new Set(indItems.map((i) => i.key));
    for (const [key, entry] of entries) {
      if (want.has(key)) continue;
      removeEntry(h.chart, h.candles, entry);
      entries.delete(key);
    }
    let misaligned = false;
    for (const item of indItems) {
      let entry = entries.get(item.key);
      if (!entry) {
        entry = addEntry(h.chart, h.candles, item, colors);
        entries.set(item.key, entry);
      } else if (entry.item !== item) {
        entry.item = item;
      }
      for (const part of entry.parts) applyPartColor(part, item, colors);
      entry.cloud?.setColors(colors.rise, colors.fall);
      refreshMarks(entry, colors);
      if (!indResult) {
        // No answer for this window yet. The same dataset keeps what is drawn (points are
        // keyed by time, so they stay where they belong); another one must not show it.
        if (entry.drawnWin && entry.drawnWin.key !== win.key) {
          for (const part of entry.parts) part.api.setData([]);
          entry.cloud?.setData(EMPTY_F64, EMPTY_F64, EMPTY_F64);
          entry.values.clear();
          entry.markData = null;
          refreshMarks(entry, colors);
          entry.drawnWin = null;
          entry.drawnResult = null;
        }
        continue;
      }
      const def = indDefs?.find((d) => d.id === item.spec.id);
      if (!def) continue;
      if (entry.drawnWin === win && entry.drawnResult === indResult) continue;
      entry.drawnWin = win;
      entry.drawnResult = indResult;
      const prefix = columnPrefixFor(def, item.spec.params);
      try {
        entry.values.clear();
        entry.markData = null;
        if (states.noVolume[item.key]) {
          // Nothing to calculate from: draw nothing (no zeros, no flat line).
          for (const part of entry.parts) part.api.setData([]);
          refreshMarks(entry, colors);
          continue;
        }
        if (entry.marks) {
          // Breakout's `dir` and `value`, swing's `high` and `low` (and `lag`), or
          // pv_flow's `div`, as markers.
          const col = (name: string) => {
            const c = indResult.columns.find(
              (x) => x.key === `${prefix}.${name}`,
            );
            return Float64Array.from(
              c ? seriesData(win, indResult, c) : [],
              (p) => p.value ?? NaN,
            );
          };
          const id = item.spec.id;
          let dir: Float64Array;
          let value: Float64Array;
          let lag = 0;
          if (id === "swing") {
            dir = col("high");
            value = col("low");
            const lagCol = col("lag");
            lag = lagCol.find((v) => !Number.isNaN(v)) ?? 0;
            entry.values.set("high", dir);
            entry.values.set("low", value);
            entry.values.set("lag", lagCol);
          } else {
            dir = col(id === "breakout" ? "dir" : "div");
            value = id === "breakout" ? col("value") : dir;
            entry.values.set(id === "breakout" ? "dir" : "div", dir);
            if (id === "breakout") entry.values.set("value", value);
          }
          entry.markData = {
            times: Float64Array.from(win.tsDisplay, (t) => t / 1000),
            dir,
            value,
            lag,
          };
          refreshMarks(entry, colors);
        }
        const kijun = def.params.find((p) => p.name === "kijun")?.default;
        const dirColumn = indResult.columns.find(
          (c) => c.key === `${prefix}.direction`,
        );
        const dirPoints = dirColumn
          ? seriesData(win, indResult, dirColumn)
          : [];
        if (PLACEMENT[item.spec.id]?.outputs.some((o) => o.side))
          entry.values.set(
            "direction",
            Float64Array.from(dirPoints, (p) => p.value ?? NaN),
          );
        for (const part of entry.parts) {
          const column = indResult.columns.find(
            (c) => c.key === `${prefix}.${part.out.name}`,
          );
          let points = column ? seriesData(win, indResult, column) : [];
          if (part.out.side) {
            // One column, two series: each keeps the bars of its own direction.
            const want = part.out.side === "up" ? 1 : -1;
            points = points.map((p, i) =>
              p.value !== undefined &&
              Math.sign(dirPoints[i]?.value ?? 0) === want
                ? p
                : { time: p.time },
            );
            entry.values.set(
              "value",
              Float64Array.from(
                column ? seriesData(win, indResult, column) : [],
                (p) => p.value ?? NaN,
              ),
            );
          }
          // Ichimoku's spans and chikou are drawn displaced by index; the legend reads
          // the same displaced values.
          const shift = displacementFor(
            item.spec.id,
            part.out.name,
            item.spec.params,
            kijun,
          );
          let vals: Float64Array = Float64Array.from(
            points,
            (p) => p.value ?? NaN,
          );
          if (shift !== 0) {
            vals = displaceByIndex(vals, shift);
            points = points.map((p, i) => {
              const v = vals[i] ?? NaN;
              return Number.isNaN(v)
                ? { time: p.time }
                : { time: p.time, value: v };
            });
          }
          part.api.setData(points);
          // A split line's legend reads the whole column, set above, not one side.
          if (!part.out.side) entry.values.set(part.out.name, vals);
        }
        if (entry.cloud)
          entry.cloud.setData(
            win.tsDisplay,
            entry.values.get("senkou_a") ?? EMPTY_F64,
            entry.values.get("senkou_b") ?? EMPTY_F64,
          );
      } catch (e) {
        if (!(e instanceof IndicatorMisalignedError)) throw e;
        // Never draw what does not line up: clear it and let the owner reload.
        entry.values.clear();
        entry.markData = null;
        refreshMarks(entry, colors);
        for (const part of entry.parts) part.api.setData([]);
        entry.cloud?.setData(EMPTY_F64, EMPTY_F64, EMPTY_F64);
        misaligned = true;
      }
    }
    paint(win.ts.length - 1);
    if (misaligned) latestMisaligned.current?.();
    // `paint` reads refs only.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [win, indicators?.items, indResult, indDefs, colors, noVolumeKey]);

  // Support and resistance lines: drawn only for the window they were calculated for, and
  // made again (never added to) when the levels, the dataset, the colours or the price
  // format change, so none is left behind.
  const levelKey = levels?.key;
  const levelItems = levels?.items;
  useEffect(() => {
    const h = handles.current;
    if (!h) return;
    clearLevelLines();
    if (levelKey !== win.key || !levelItems) return;
    const tokens = {
      rise: colors.rise,
      fall: colors.fall,
      mist: colors.mist,
    };
    levelLines.current = levelItems
      .slice(0, MAX_LEVEL_LINES)
      .map((level) =>
        h.candles.createPriceLine(
          levelLineOptions(
            level,
            tokens,
            precision,
            LineStyle.Dashed,
            LineStyle.Solid,
          ),
        ),
      );
  }, [levelKey, levelItems, win.key, colors, precision]);

  // Pattern lines: drawn only for the window they were calculated for, and made again
  // (never added to) when the patterns, the window, or the colours change, so no series or
  // label is left behind.
  const patternKey = patterns?.key;
  const patternItems = patterns?.items;
  useEffect(() => {
    const h = handles.current;
    if (!h) return;
    clearPatternSeries();
    if (patternKey !== win.key || !patternItems) return;
    const specs = patternLines(patternItems, {
      rise: colors.rise,
      fall: colors.fall,
      mist: colors.mist,
    });
    for (const spec of specs) {
      const data = lineSeriesData(spec.points, win.ts, win.tsDisplay);
      const end = data[data.length - 1];
      if (data.length < 2 || end === undefined) continue;
      const api = h.chart.addSeries(LineSeries, patternOptions(spec), 0);
      api.setData(
        data.map((d) => ({ time: d.time as UTCTimestamp, value: d.value })),
      );
      patternSeries.current.push({
        api,
        label:
          spec.label === null
            ? null
            : createSeriesMarkers(api, [
                {
                  time: end.time as UTCTimestamp,
                  position: spec.labelAbove ? "aboveBar" : "belowBar",
                  shape: "circle",
                  color: spec.color,
                  size: 0.5,
                  text: spec.label,
                },
              ]),
      });
    }
  }, [patternKey, patternItems, win, colors]);

  // The assistant's drawings: made again (never added to) when they, the window or the colours
  // change. Each has its own series, so nothing shares the candles' marks.
  const drawingKey = drawings?.key;
  const drawingItems = drawings?.items;
  useEffect(() => {
    const h = handles.current;
    if (!h) return;
    clearDrawings();
    if (drawingKey !== win.key || !drawingItems?.length) return;
    const zones: {
      t0: number;
      t1: number;
      p0: number;
      p1: number;
      title: string;
      color: string;
    }[] = [];
    for (const spec of drawingSpecs(drawingItems, win)) {
      const [a, b] = spec.points;
      if (a === undefined) continue;
      const color = drawingColor(spec.color, colors);
      if (spec.shape === "hline") {
        drawnLines.current.push(
          h.candles.createPriceLine({
            price: a.price,
            color,
            lineWidth: 1,
            lineStyle: LineStyle.LargeDashed,
            axisLabelVisible: true,
            title: spec.title,
          }),
        );
      } else if (spec.shape === "zone") {
        if (b !== undefined)
          zones.push({
            t0: a.time,
            t1: b.time,
            p0: a.price,
            p1: b.price,
            title: spec.title,
            color,
          });
      } else {
        const pts = spec.shape === "trend" && b !== undefined ? [a, b] : [a];
        const api = h.chart.addSeries(
          LineSeries,
          {
            color,
            lineWidth: 2,
            lineStyle: LineStyle.Solid,
            lineVisible: spec.shape === "trend",
            priceLineVisible: false,
            lastValueVisible: false,
            crosshairMarkerVisible: false,
          },
          0,
        );
        api.setData(
          pts.map((p) => ({ time: p.time as UTCTimestamp, value: p.price })),
        );
        const end = pts[pts.length - 1];
        drawnSeries.current.push({
          api,
          label:
            end === undefined
              ? null
              : createSeriesMarkers(api, [
                  {
                    time: end.time as UTCTimestamp,
                    position: "aboveBar",
                    shape: spec.shape === "marker" ? "arrowDown" : "circle",
                    color,
                    size: spec.shape === "marker" ? 1 : 0.5,
                    text: spec.title,
                  },
                ]),
        });
      }
    }
    if (zones.length > 0) {
      const prim = new ZonesPrimitive();
      h.candles.attachPrimitive(prim);
      prim.setZones(zones, colors.amber, colors.snow);
      drawnZones.current = prim;
    }
  }, [drawingKey, drawingItems, win, colors]);

  const forecastKey = forecast?.key;
  const forecastLines = forecast?.lines;
  useEffect(() => {
    const h = handles.current;
    if (!h) return;
    for (const series of forecastSeries.current) h.chart.removeSeries(series);
    forecastSeries.current = [];
    if (forecastKey !== win.key || !forecastLines) return;
    for (const line of forecastLines) {
      if (line.points.length === 0) continue;
      const middle = line.role === "middle";
      const api = h.chart.addSeries(
        LineSeries,
        {
          title: line.label,
          color:
            line.role === "recorded"
              ? colors.amber
              : middle
                ? colors.snow
                : colors.mist,
          lineWidth: middle ? 2 : 1,
          lineStyle: middle ? LineStyle.Solid : LineStyle.Dashed,
          priceLineVisible: false,
          lastValueVisible: false,
        },
        0,
      );
      api.setData(
        line.points.map((point) => ({
          time: point.time as UTCTimestamp,
          value: point.value,
        })),
      );
      forecastSeries.current.push(api);
    }
  }, [forecastKey, forecastLines, win.key, colors]);

  // The panes' shares of the height: price, volume, then one per sub-pane instrument.
  useEffect(() => {
    const h = handles.current;
    if (!h) return;
    const sizes = paneStretch(volumeRatio, subCount);
    h.chart.panes().forEach((pane, i) => {
      const size = sizes[i];
      if (size !== undefined) pane.setStretchFactor(size);
    });
  }, [volumeRatio, subCount, subKeys]);

  // A new dataset opens on its latest bars.
  useEffect(() => {
    const h = handles.current;
    if (!h) return;
    const n = latest.current.win.ts.length;
    // At least MIN_SLOTS slots wide, so a short dataset reads as short rather than huge.
    const slots = Math.min(INITIAL_BARS, Math.max(n, MIN_SLOTS));
    h.chart.timeScale().setVisibleLogicalRange({
      from: n - slots,
      to: n + 6,
    });
    // The chart reports a range set from code lazily; the latest bar is in view now.
    setAway(latest.current.win.hasMoreAfter);
  }, [datasetKey]);

  // Bring a bar into view (an issue chosen in the Evidence drawer).
  useEffect(() => {
    const h = handles.current;
    if (!h || !focus) return;
    const w = latest.current.win;
    if (w.ts.length === 0) return;
    const idx = indexAtOrAfter(w.ts, focus.ts);
    const range = h.chart.timeScale().getVisibleLogicalRange();
    const width = range ? Math.max(20, range.to - range.from) : INITIAL_BARS;
    h.chart.timeScale().setVisibleLogicalRange({
      from: idx - width / 2,
      to: idx + width / 2,
    });
    h.chart.setCrosshairPosition(
      w.h[idx] ?? 0,
      ((w.tsDisplay[idx] ?? 0) / 1000) as UTCTimestamp,
      h.candles,
    );
    paint(idx);
    // Only a new focus request moves the view.
  }, [focus]);

  const jumpToNow = () => {
    const h = handles.current;
    if (!h) return;
    if (latest.current.win.hasMoreAfter) {
      pendingNow.current = true;
      latestOnLatest.current?.();
      return;
    }
    showLatest(h, latest.current.win.ts.length);
    setAway(false);
  };

  return (
    <div
      className="q-chart"
      style={
        {
          "--q-below-price": String(belowPriceShare(volumeRatio, subCount)),
        } as CSSProperties
      }
    >
      <div className="q-chart-legend" aria-hidden="true" ref={legendRef}>
        <span className="q-legend-time" data-k="time" />
        <span className="q-legend-ohlc">
          <span className="q-legend-key">O</span>
          <span data-k="o" />
          <span className="q-legend-key">H</span>
          <span data-k="h" />
          <span className="q-legend-key">L</span>
          <span data-k="l" />
          <span className="q-legend-key">C</span>
          <span data-k="c" />
          <span className="q-legend-chg" data-k="chg" />
          <span className="q-legend-key">Vol</span>
          <span data-k="v" />
        </span>
        <span className="q-legend-flags" data-k="flags" hidden />
      </div>
      {indItems.length > 0 && (
        <div
          className="q-chart-indicators"
          role="group"
          aria-label="Indicators"
          aria-live="off"
          ref={indLegendRef}
        >
          {indItems.map((item) => (
            <span
              className="q-ind-item"
              key={item.key}
              data-state={states.noVolume[item.key] ? "no-volume" : undefined}
            >
              <span
                className="q-ind-swatch"
                aria-hidden="true"
                style={{ background: seriesColor(colors, item.colorIndex) }}
              />
              <span className="q-ind-label">{item.label}</span>
              {states.noVolume[item.key] ? (
                <span className="q-ind-note">{NO_VOLUME_TEXT}</span>
              ) : (
                <span className="q-ind-value" data-ik={item.key} />
              )}
              {item.spec.id === "ichimoku" && !states.noVolume[item.key] && (
                <span className="q-ind-note">
                  {`cloud shifted +${String(cloudShift(item, indDefs))} bars; projection beyond the last bar not drawn`}
                </span>
              )}
            </span>
          ))}
          {states.provisional.active && (
            <span className="q-ind-provisional">
              {states.provisional.message ?? "Provisional"}
            </span>
          )}
          {states.flaggedBars > 0 && (
            <span className="q-ind-flagged">
              {plural(states.flaggedBars, "flagged bar")}
            </span>
          )}
          {states.calculating && (
            <span className="q-ind-chip" role="status">
              Calculating…
            </span>
          )}
        </div>
      )}
      <div
        ref={hostRef}
        className="q-chart-canvas"
        data-testid="price-chart"
        role={manualDrawings?.tool ? "application" : "img"}
        tabIndex={manualDrawings?.tool ? 0 : undefined}
        data-drawing={manualDrawings?.tool ? "" : undefined}
        aria-label={`Price chart, ${String(win.ts.length)} bars`}
      />
      {manualDrawings &&
        (manualDrawings.tool !== null ||
          (!manualDrawings.hidden && manualDrawings.items.length > 0)) && (
          <ManualDrawingLayer
            key={`${win.key}:${manualDrawings.tool ? String(manualDrawings.activation) : "cursor"}`}
            drawing={manualDrawings}
            win={win}
            handles={handles}
            host={hostRef}
            register={registerDrawingInteraction}
            suppressClick={suppressDrawingClick}
            openContextMenu={setDrawingContext}
            colors={colors}
            precision={precision}
          />
        )}
      {drawingContext && contextDrawing && manualDrawings && (
        <DrawingContextMenu
          target={drawingContext}
          item={contextDrawing}
          drawing={manualDrawings}
          onClose={() => {
            setDrawingContext(null);
          }}
        />
      )}
      {away && (
        <button
          type="button"
          className="q-chart-now q-press"
          onClick={jumpToNow}
        >
          Jump to now
          <NowGlyph />
        </button>
      )}
      {onVolumeRatio && (
        <Splitter
          label="Resize volume pane"
          orientation="horizontal"
          className="q-volume-splitter"
          value={volumeRatio}
          min={VOLUME_MIN}
          max={VOLUME_MAX}
          step={VOLUME_STEP}
          grow="ArrowUp"
          shrink="ArrowDown"
          disabled={floorBinds}
          valueText={
            floorBinds
              ? "Fixed: the price pane is at its smallest"
              : `Volume takes ${String(Math.round(volumeRatio * 100))} percent of the chart`
          }
          onChange={(r) => {
            onVolumeRatio(clampVolumeRatio(r));
          }}
          fromPointer={(point, el) => {
            const box = el.parentElement?.getBoundingClientRect();
            if (!box || box.height <= TIME_AXIS_PX) return volumeRatio;
            // The border's distance from the axis, as a share of the pane area; the
            // sub-panes under the price pane's border are not the volume pane's.
            return volumeRatioFromBelow(
              (box.bottom - TIME_AXIS_PX - point.clientY) /
                (box.height - TIME_AXIS_PX),
              subCount,
            );
          }}
        />
      )}
    </div>
  );
}
