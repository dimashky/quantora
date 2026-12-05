/**
 * Provenance marks: a series primitive that draws the engine's data-quality flags on the
 * price pane, in Signal amber and nothing else.
 *
 * - Bands: bars flagged `gap` (the first stored bar after missing opens) or
 *   `missing_volume` are shaded at 18 % alpha behind the candles. A gap also gets a dashed
 *   rule on its left edge, where the missing bars would have been.
 * - Marks: `outlier`, `ohlc_invalid` and `revised` bars get a small mark above the high.
 *   The shape names the kind (ring, diamond, dot), so colour is never the only cue.
 *
 * Bad data is flagged, never fixed: the candles themselves are drawn as stored.
 * Coordinates use logical indices, which equal the bar's index in the page.
 */

import { withAlpha } from "../../shared/chartColors";
import type {
  IChartApi,
  IPrimitivePaneRenderer,
  IPrimitivePaneView,
  ISeriesApi,
  ISeriesPrimitive,
  PrimitivePaneViewZOrder,
  SeriesAttachedParameter,
  SeriesType,
} from "lightweight-charts";

import {
  FLAG_GAP,
  FLAG_MISSING_VOLUME,
  FLAG_OHLC_INVALID,
  FLAG_OUTLIER,
  FLAG_REVISED,
} from "../../engine/bars.decode";

/** fancy-canvas's target, as the renderer receives it (fancy-canvas is not a direct dependency). */
type CanvasRenderingTarget2D = Parameters<IPrimitivePaneRenderer["draw"]>[0];

export type BandKind = "gap" | "missing_volume";
export type PointKind = "outlier" | "ohlc_invalid" | "revised";

export interface FlaggedRange {
  fromIdx: number;
  toIdx: number;
  kind: BandKind;
}

export interface FlaggedPoint {
  idx: number;
  kind: PointKind;
}

const BAND_BITS: readonly (readonly [BandKind, number])[] = [
  ["gap", FLAG_GAP],
  ["missing_volume", FLAG_MISSING_VOLUME],
];

/** One mark per bar; the most serious kind wins. */
const POINT_BITS: readonly (readonly [PointKind, number])[] = [
  ["ohlc_invalid", FLAG_OHLC_INVALID],
  ["outlier", FLAG_OUTLIER],
  ["revised", FLAG_REVISED],
];

/**
 * Runs of consecutive bars carrying a band flag, one run per kind, ordered by first bar.
 * `ts` and `flags` are the page's columns and must be the same length.
 */
export function flaggedRanges(
  ts: Float64Array,
  flags: Uint8Array,
): FlaggedRange[] {
  if (ts.length !== flags.length)
    throw new RangeError("flaggedRanges: ts and flags differ in length");
  const out: FlaggedRange[] = [];
  for (const [kind, bit] of BAND_BITS) {
    let from = -1;
    for (let i = 0; i <= flags.length; i++) {
      const on = i < flags.length && ((flags[i] ?? 0) & bit) !== 0;
      if (on && from < 0) from = i;
      else if (!on && from >= 0) {
        out.push({ fromIdx: from, toIdx: i - 1, kind });
        from = -1;
      }
    }
  }
  return out.sort((a, b) => a.fromIdx - b.fromIdx);
}

/** Bars that get a point mark, in order. */
export function flaggedPoints(flags: Uint8Array): FlaggedPoint[] {
  const out: FlaggedPoint[] = [];
  for (let i = 0; i < flags.length; i++) {
    const f = flags[i] ?? 0;
    if (f === 0) continue;
    const hit = POINT_BITS.find(([, bit]) => (f & bit) !== 0);
    if (hit) out.push({ idx: i, kind: hit[0] });
  }
  return out;
}

export const BAND_ALPHA = 0.18;

interface MarksData {
  ranges: FlaggedRange[];
  points: FlaggedPoint[];
  high: Float64Array;
}

const EMPTY: MarksData = {
  ranges: [],
  points: [],
  high: new Float64Array(0),
};

type Attached = SeriesAttachedParameter;

class MarksView implements IPrimitivePaneView {
  private readonly drawer: IPrimitivePaneRenderer;

  constructor(
    private readonly layer: PrimitivePaneViewZOrder,
    draw: (target: CanvasRenderingTarget2D) => void,
  ) {
    this.drawer = { draw };
  }

  zOrder(): PrimitivePaneViewZOrder {
    return this.layer;
  }

  renderer(): IPrimitivePaneRenderer {
    return this.drawer;
  }
}

export class ProvenanceMarks implements ISeriesPrimitive {
  private data: MarksData = EMPTY;
  private amber = "#F2B84B";
  private chart: IChartApi | null = null;
  private series: ISeriesApi<SeriesType> | null = null;
  private requestUpdate: (() => void) | null = null;
  private readonly views: readonly IPrimitivePaneView[] = [
    new MarksView("bottom", (t) => {
      this.drawBands(t);
    }),
    new MarksView("top", (t) => {
      this.drawPoints(t);
    }),
  ];

  attached({ chart, series, requestUpdate }: Attached): void {
    this.chart = chart;
    this.series = series;
    this.requestUpdate = requestUpdate;
  }

  detached(): void {
    this.chart = null;
    this.series = null;
    this.requestUpdate = null;
  }

  paneViews(): readonly IPrimitivePaneView[] {
    return this.views;
  }

  setBars(ts: Float64Array, flags: Uint8Array, high: Float64Array): void {
    this.data = {
      ranges: flaggedRanges(ts, flags),
      points: flaggedPoints(flags),
      high,
    };
    this.requestUpdate?.();
  }

  setColor(amber: string): void {
    this.amber = amber;
    this.requestUpdate?.();
  }

  /** The visible bars as logical indices, widened by one bar each side. */
  private visible(): { from: number; to: number; spacing: number } | null {
    const range = this.chart?.timeScale().getVisibleLogicalRange();
    if (!this.chart || !range) return null;
    return {
      from: Math.floor(range.from) - 1,
      to: Math.ceil(range.to) + 1,
      spacing: this.chart.timeScale().options().barSpacing,
    };
  }

  private x(idx: number): number | null {
    return this.chart?.timeScale().logicalToCoordinate(idx as never) ?? null;
  }

  private drawBands(target: CanvasRenderingTarget2D): void {
    const view = this.visible();
    if (!view || this.data.ranges.length === 0) return;
    target.useBitmapCoordinateSpace(
      ({ context: ctx, horizontalPixelRatio: hr, bitmapSize }) => {
        const half = view.spacing / 2;
        for (const r of this.data.ranges) {
          if (r.toIdx < view.from || r.fromIdx > view.to) continue;
          const x1 = this.x(r.fromIdx);
          const x2 = this.x(r.toIdx);
          if (x1 === null || x2 === null) continue;
          const left = Math.round((x1 - half) * hr);
          const right = Math.round((x2 + half) * hr);
          ctx.fillStyle = withAlpha(this.amber, BAND_ALPHA);
          ctx.fillRect(left, 0, Math.max(1, right - left), bitmapSize.height);
          if (r.kind === "gap") {
            // Where the missing bars would have been.
            ctx.fillStyle = this.amber;
            const w = Math.max(1, Math.round(hr));
            const dash = Math.round(3 * hr);
            for (let y = 0; y < bitmapSize.height; y += dash * 2)
              ctx.fillRect(left, y, w, dash);
          }
        }
      },
    );
  }

  private drawPoints(target: CanvasRenderingTarget2D): void {
    const view = this.visible();
    const series = this.series;
    if (!view || !series || this.data.points.length === 0) return;
    target.useBitmapCoordinateSpace(
      ({ context: ctx, horizontalPixelRatio: hr, verticalPixelRatio: vr }) => {
        const r = Math.max(2.5, Math.min(3.5, view.spacing * 0.35));
        ctx.lineWidth = Math.max(1, 1.25 * hr);
        ctx.strokeStyle = this.amber;
        ctx.fillStyle = this.amber;
        for (const p of this.data.points) {
          if (p.idx < view.from || p.idx > view.to) continue;
          const x = this.x(p.idx);
          const high = this.data.high[p.idx];
          if (x === null || high === undefined) continue;
          const y = series.priceToCoordinate(high);
          if (y === null) continue;
          const cx = x * hr;
          const cy = (y - 6 - r) * vr;
          const rr = r * hr;
          ctx.beginPath();
          if (p.kind === "outlier") {
            ctx.arc(cx, cy, rr, 0, Math.PI * 2);
            ctx.stroke();
          } else if (p.kind === "ohlc_invalid") {
            ctx.moveTo(cx, cy - rr * 1.2);
            ctx.lineTo(cx + rr * 1.2, cy);
            ctx.lineTo(cx, cy + rr * 1.2);
            ctx.lineTo(cx - rr * 1.2, cy);
            ctx.closePath();
            ctx.fill();
          } else {
            ctx.arc(cx, cy, rr * 0.7, 0, Math.PI * 2);
            ctx.fill();
          }
        }
      },
    );
  }
}
