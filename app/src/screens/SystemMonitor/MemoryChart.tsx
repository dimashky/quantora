/**
 * Memory over the last 10 minutes: swap and compressed memory in the upper pane, the
 * engine's own footprint (phys_footprint) in the lower one.
 *
 * Samples come from the metrics history (recorded from app start, bounded to 10 minutes).
 * The chart subscribes to the system store outside React and is fed at most once per
 * second, so a metrics event never re-renders this screen. The time axis is a fixed
 * 10-minute window at the engine's 2 s cadence: a short history fills from the right
 * rather than stretching to look longer than it is. The legend is painted straight into the
 * DOM, like the Asset chart's.
 */

import {
  AreaSeries,
  ColorType,
  CrosshairMode,
  type IChartApi,
  type ISeriesApi,
  LineSeries,
  LineStyle,
  type LineData,
  type WhitespaceData,
  type MouseEventParams,
  type Time,
  type UTCTimestamp,
  createChart,
} from "lightweight-charts";
import { memo, useEffect, useLayoutEffect, useRef } from "react";

import type { ColorTokens } from "../../design/tokens";
import {
  type MemorySample,
  metricsHistory,
  WINDOW_MS,
} from "../../state/metricsHistory";
import { useSystem } from "../../state/system";
import { useChartColors, withAlpha } from "../../shared/chartColors";
import { nameAttribution } from "../../shared/chartAttribution";
import { FEED_INTERVAL_MS, formatBytes, formatClock, throttle } from "./data";

/** Axis labels need a decimal below 1 GB: the engine's footprint moves by fractions of a MB. */
function axisBytes(n: number): string {
  return Math.abs(n) >= 1024 ** 3
    ? formatBytes(n)
    : `${(n / 1024 ** 2).toFixed(1)} MB`;
}

/** The engine samples every 2 s: 300 slots make the 10-minute window. */
const SAMPLE_MS = 2000;
const WINDOW_SLOTS = WINDOW_MS / SAMPLE_MS;
const ENGINE_SHARE = 0.34;
const AXIS_FONT =
  '"IBM Plex Sans Condensed", "IBM Plex Sans", system-ui, sans-serif';

interface Handles {
  chart: IChartApi;
  swap: ISeriesApi<"Line">;
  compressed: ISeriesApi<"Line">;
  engine: ISeriesApi<"Area">;
}

function chartOptions(c: ColorTokens) {
  const grid = withAlpha(c.hairline, 0.55);
  const cross = withAlpha(c.mist, 0.5);
  return {
    layout: {
      background: { type: ColorType.Solid, color: c.night },
      textColor: c.mist,
      fontFamily: AXIS_FONT,
      fontSize: 12,
      attributionLogo: true,
      panes: {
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

/** Monochrome on purpose: up/down colours mean price moves, amber means attention. */
function seriesColors(c: ColorTokens) {
  return {
    swap: { color: c.snow },
    // Dashed, so it never depends on telling two greys apart.
    compressed: {
      color: withAlpha(c.mist, 0.9),
      lineStyle: LineStyle.Dashed,
      lineWidth: 2 as const,
    },
    engine: {
      lineColor: c.snow,
      topColor: withAlpha(c.snow, 0.16),
      bottomColor: withAlpha(c.snow, 0.02),
    },
  };
}

const toTime = (ms: number) => (ms / 1000) as UTCTimestamp;

function feed(h: Handles, samples: readonly MemorySample[]): void {
  const swap: (LineData | WhitespaceData)[] = [];
  const compressed: LineData[] = [];
  const engine: (LineData | WhitespaceData)[] = [];
  // Empty slots back to the start of the window, so the axis always spans 10 minutes and
  // a short history reads as short.
  const first = samples[0]?.t;
  const last = samples.at(-1)?.t;
  if (first !== undefined && last !== undefined) {
    for (let t = last - WINDOW_MS; t < first; t += SAMPLE_MS)
      swap.push({ time: toTime(t) });
  }
  for (const s of samples) {
    const time = toTime(s.t);
    swap.push({ time, value: s.swap });
    compressed.push({ time, value: s.compressed });
    // A sample the engine could not read stays a gap, not a zero.
    engine.push(s.engine === null ? { time } : { time, value: s.engine });
  }
  h.swap.setData(swap);
  h.compressed.setData(compressed);
  h.engine.setData(engine);
  const n = swap.length;
  h.chart.timeScale().setVisibleLogicalRange({
    from: Math.min(0, n - WINDOW_SLOTS),
    to: n + 1,
  });
}

/** Writes sample `s` (or the latest) into the legend's value spans. */
function paintLegend(root: HTMLElement | null, s: MemorySample | undefined) {
  if (!root) return;
  const put = (k: string, text: string) => {
    const el = root.querySelector<HTMLElement>(`[data-k="${k}"]`);
    if (el) el.textContent = text;
  };
  put("time", s ? formatClock(s.t) : "");
  put("swap", s ? formatBytes(s.swap) : "—");
  put("compressed", s ? formatBytes(s.compressed) : "—");
  put("engine", s?.engine != null ? formatBytes(s.engine) : "—");
}

function sampleAt(time: Time | undefined): MemorySample | undefined {
  const samples = metricsHistory.samples();
  if (typeof time !== "number") return samples.at(-1);
  const ms = time * 1000;
  return samples.find((s) => s.t === ms) ?? samples.at(-1);
}

export const MemoryChart = memo(function MemoryChart() {
  const colors = useChartColors();
  const hostRef = useRef<HTMLDivElement>(null);
  const legendRef = useRef<HTMLDivElement>(null);
  const handles = useRef<Handles | null>(null);
  const hovering = useRef(false);

  useLayoutEffect(() => {
    const host = hostRef.current;
    if (!host) return;
    const c = colors;
    const sc = seriesColors(c);
    const time = (t: Time) =>
      typeof t === "number" ? formatClock(t * 1000) : "";
    const chart = createChart(host, {
      autoSize: true,
      ...chartOptions(c),
      timeScale: {
        borderColor: c.hairline,
        timeVisible: true,
        secondsVisible: false,
        fixLeftEdge: false,
        lockVisibleTimeRangeOnResize: true,
        tickMarkFormatter: (t: Time) => time(t).slice(0, 5),
      },
      localization: {
        locale: "en-GB",
        timeFormatter: time,
        priceFormatter: axisBytes,
      },
      handleScroll: false,
      handleScale: false,
      rightPriceScale: {
        borderColor: c.hairline,
        scaleMargins: { top: 0.14, bottom: 0.08 },
      },
    });
    const unnamed = nameAttribution(host);
    const common = {
      lineWidth: 2 as const,
      priceLineVisible: false,
      // The legend prints the latest values; axis labels would cover the ticks.
      lastValueVisible: false,
      crosshairMarkerRadius: 3,
      priceFormat: {
        type: "custom" as const,
        formatter: axisBytes,
        minMove: 1,
      },
    };
    const swap = chart.addSeries(LineSeries, { ...common, ...sc.swap }, 0);
    const compressed = chart.addSeries(
      LineSeries,
      { ...common, ...sc.compressed },
      0,
    );
    const engine = chart.addSeries(AreaSeries, { ...common, ...sc.engine }, 1);
    const [systemPane, enginePane] = chart.panes();
    systemPane?.setStretchFactor(1 - ENGINE_SHARE);
    enginePane?.setStretchFactor(ENGINE_SHARE);
    const h: Handles = { chart, swap, compressed, engine };
    handles.current = h;

    const update = () => {
      const samples = metricsHistory.samples();
      feed(h, samples);
      if (!hovering.current) paintLegend(legendRef.current, samples.at(-1));
    };
    // The first feed counts toward the rate too.
    const throttled = throttle(update, FEED_INTERVAL_MS);
    throttled.request();
    const unsubscribe = useSystem.subscribe((s, prev) => {
      if (s.metrics !== prev.metrics) throttled.request();
    });

    const onMove = (param: MouseEventParams) => {
      hovering.current = param.time !== undefined;
      paintLegend(legendRef.current, sampleAt(param.time));
    };
    chart.subscribeCrosshairMove(onMove);

    let alive = true;
    void document.fonts.ready.then(() => {
      if (alive) chart.applyOptions({ layout: { fontFamily: AXIS_FONT } });
    });

    return () => {
      alive = false;
      unsubscribe();
      throttled.cancel();
      chart.unsubscribeCrosshairMove(onMove);
      unnamed();
      chart.remove();
      handles.current = null;
    };
    // Colours are applied by the effect below; the chart is created once.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  // Theme and colour-blind switches.
  useEffect(() => {
    const h = handles.current;
    if (!h) return;
    const sc = seriesColors(colors);
    h.chart.applyOptions(chartOptions(colors));
    h.swap.applyOptions(sc.swap);
    h.compressed.applyOptions(sc.compressed);
    h.engine.applyOptions(sc.engine);
  }, [colors]);

  return (
    <div className="q-memchart" ref={legendRef}>
      <div className="q-memchart-legend" aria-hidden="true">
        <span className="q-memchart-key" data-series="swap">
          Swap used <span data-k="swap" />
        </span>
        <span className="q-memchart-key" data-series="compressed">
          Compressed <span data-k="compressed" />
        </span>
        <span className="q-memchart-time" data-k="time" />
      </div>
      <div
        className="q-memchart-legend q-memchart-legend--engine"
        aria-hidden="true"
      >
        <span className="q-memchart-key" data-series="engine">
          Engine footprint <span data-k="engine" />
        </span>
      </div>
      <div
        ref={hostRef}
        className="q-memchart-canvas"
        data-testid="memory-chart"
        role="img"
        aria-label="Swap used, compressed memory and engine footprint over the last 10 minutes"
      />
    </div>
  );
});
