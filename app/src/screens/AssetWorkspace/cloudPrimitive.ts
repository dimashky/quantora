/**
 * Ichimoku's cloud: a series primitive that fills the band between the (already
 * displaced) senkou spans on the price pane.
 *
 * Each pair of adjacent bars whose two spans are both valid gets one filled quad, tinted
 * rise when span A is above span B and fall when it is below (about 18 % alpha, behind
 * the candles). Pairs with a missing end draw nothing; nothing is drawn beyond the last
 * bar. Coordinates are looked up by the bars' display times.
 */

import type {
  IChartApi,
  IPrimitivePaneRenderer,
  IPrimitivePaneView,
  ISeriesApi,
  ISeriesPrimitive,
  SeriesAttachedParameter,
  SeriesType,
  UTCTimestamp,
} from "lightweight-charts";

import { withAlpha } from "../../shared/chartColors";

export const CLOUD_ALPHA = 0.18;

export interface CloudSegment {
  /** The segment runs from bar `i` to bar `i + 1`. */
  i: number;
  /** Span A is the higher one (rise tint); else span B is (fall tint). */
  up: boolean;
}

/**
 * The segments to fill: one per adjacent pair of bars with all four values valid and
 * the spans not level over it. The tint follows the higher span, judged on the pair's
 * mean (so a crossing inside one segment takes the side it spends more of it on).
 */
export function cloudSegments(
  a: Float64Array,
  b: Float64Array,
): CloudSegment[] {
  const out: CloudSegment[] = [];
  const n = Math.min(a.length, b.length);
  for (let i = 0; i + 1 < n; i++) {
    const a0 = a[i] ?? Number.NaN;
    const a1 = a[i + 1] ?? Number.NaN;
    const b0 = b[i] ?? Number.NaN;
    const b1 = b[i + 1] ?? Number.NaN;
    if (
      Number.isNaN(a0) ||
      Number.isNaN(a1) ||
      Number.isNaN(b0) ||
      Number.isNaN(b1)
    )
      continue;
    const diff = a0 + a1 - (b0 + b1);
    if (diff === 0) continue;
    out.push({ i, up: diff > 0 });
  }
  return out;
}

type Canvas = Parameters<IPrimitivePaneRenderer["draw"]>[0];

export class CloudPrimitive implements ISeriesPrimitive {
  private times: Float64Array = new Float64Array(0);
  private a: Float64Array = new Float64Array(0);
  private b: Float64Array = new Float64Array(0);
  private segments: CloudSegment[] = [];
  private up = "#4ade80";
  private down = "#ff6b6b";
  private chart: IChartApi | null = null;
  private series: ISeriesApi<SeriesType> | null = null;
  private requestUpdate: (() => void) | null = null;
  private readonly view: IPrimitivePaneView;

  constructor() {
    const renderer: IPrimitivePaneRenderer = {
      draw: (target) => {
        this.draw(target);
      },
    };
    this.view = { zOrder: () => "bottom", renderer: () => renderer };
  }

  attached({ chart, series, requestUpdate }: SeriesAttachedParameter): void {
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
    return [this.view];
  }

  /** `timesDisplay` are the bars' display times in ms; `spanA`/`spanB` are per bar. */
  setData(
    timesDisplay: Float64Array,
    spanA: Float64Array,
    spanB: Float64Array,
  ) {
    this.times = timesDisplay;
    this.a = spanA;
    this.b = spanB;
    this.segments = cloudSegments(spanA, spanB);
    this.requestUpdate?.();
  }

  /** The rise and fall tokens, as the chart's colours give them. */
  setColors(rise: string, fall: string): void {
    this.up = rise;
    this.down = fall;
    this.requestUpdate?.();
  }

  private draw(target: Canvas): void {
    const chart = this.chart;
    const series = this.series;
    if (!chart || !series || this.segments.length === 0) return;
    const scale = chart.timeScale();
    target.useBitmapCoordinateSpace(
      ({
        context: ctx,
        horizontalPixelRatio: hr,
        verticalPixelRatio: vr,
        bitmapSize,
      }) => {
        const x = (i: number): number | null => {
          const t = this.times[i];
          if (t === undefined) return null;
          return scale.timeToCoordinate((t / 1000) as UTCTimestamp);
        };
        const y = (p: number | undefined): number | null =>
          p === undefined ? null : series.priceToCoordinate(p);
        for (const { i, up } of this.segments) {
          const x0 = x(i);
          const x1 = x(i + 1);
          if (x0 === null || x1 === null) continue;
          if (x1 * hr < 0 || x0 * hr > bitmapSize.width) continue;
          const ya0 = y(this.a[i]);
          const ya1 = y(this.a[i + 1]);
          const yb0 = y(this.b[i]);
          const yb1 = y(this.b[i + 1]);
          if (ya0 === null || ya1 === null || yb0 === null || yb1 === null)
            continue;
          ctx.beginPath();
          ctx.moveTo(x0 * hr, ya0 * vr);
          ctx.lineTo(x1 * hr, ya1 * vr);
          ctx.lineTo(x1 * hr, yb1 * vr);
          ctx.lineTo(x0 * hr, yb0 * vr);
          ctx.closePath();
          ctx.fillStyle = withAlpha(up ? this.up : this.down, CLOUD_ALPHA);
          ctx.fill();
        }
      },
    );
  }
}
