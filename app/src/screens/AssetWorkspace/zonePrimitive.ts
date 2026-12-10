/**
 * Zones the assistant drew: a series primitive that fills a rectangle between two times and two
 * prices on the price pane, behind the candles, with a dashed edge (so the zone is not only a
 * colour) and its label at the top left.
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

export const ZONE_ALPHA = 0.14;

export interface Zone {
  /** Display seconds. */
  t0: number;
  t1: number;
  p0: number;
  p1: number;
  title: string;
  /** This zone's colour; the primitive's own when absent. */
  color?: string;
}

type Canvas = Parameters<IPrimitivePaneRenderer["draw"]>[0];

export class ZonesPrimitive implements ISeriesPrimitive {
  private zones: Zone[] = [];
  private color = "#f5a524";
  private text = "#ffffff";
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

  setZones(zones: Zone[], color: string, text: string): void {
    this.zones = zones;
    this.color = color;
    this.text = text;
    this.requestUpdate?.();
  }

  private draw(target: Canvas): void {
    const chart = this.chart;
    const series = this.series;
    if (!chart || !series || this.zones.length === 0) return;
    const scale = chart.timeScale();
    target.useBitmapCoordinateSpace(
      ({ context: ctx, horizontalPixelRatio: hr, verticalPixelRatio: vr }) => {
        for (const z of this.zones) {
          const x0 = scale.timeToCoordinate(z.t0 as UTCTimestamp);
          const x1 = scale.timeToCoordinate(z.t1 as UTCTimestamp);
          const y0 = series.priceToCoordinate(z.p0);
          const y1 = series.priceToCoordinate(z.p1);
          if (x0 === null || x1 === null || y0 === null || y1 === null)
            continue;
          const left = Math.min(x0, x1) * hr;
          const top = Math.min(y0, y1) * vr;
          const w = Math.abs(x1 - x0) * hr;
          const h = Math.abs(y1 - y0) * vr;
          const color = z.color ?? this.color;
          ctx.fillStyle = withAlpha(color, ZONE_ALPHA);
          ctx.fillRect(left, top, w, h);
          ctx.strokeStyle = color;
          ctx.lineWidth = Math.max(1, hr);
          ctx.setLineDash([4 * hr, 3 * hr]);
          ctx.strokeRect(left, top, w, h);
          ctx.setLineDash([]);
          ctx.fillStyle = this.text;
          ctx.font = `${String(11 * vr)}px sans-serif`;
          ctx.fillText(z.title, left + 4 * hr, top + 13 * vr);
        }
      },
    );
  }
}
