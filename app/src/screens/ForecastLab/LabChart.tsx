import {
  LineSeries,
  LineStyle,
  createChart,
  type UTCTimestamp,
} from "lightweight-charts";
import { useEffect, useRef } from "react";

import { nameAttribution } from "../../shared/chartAttribution";
import { useChartColors } from "../../shared/chartColors";
import type { ColorTokens } from "../../design/tokens";
import { COPY } from "../forecastCopy";

export interface LabPoint {
  time: number;
  value: number;
}

export interface LabSeries {
  label: string;
  role: "middle" | "low" | "high" | "context" | "recorded";
  colorIndex?: number;
  points: readonly LabPoint[];
}

function lineColor(item: LabSeries, colors: ColorTokens): string {
  if (item.role === "context") return colors.mist;
  if (item.role === "recorded") return colors.snow;
  const palette = [
    colors.series5,
    colors.series3,
    colors.series8,
    colors.series1,
    colors.series6,
    colors.series4,
    colors.series7,
    colors.series2,
  ];
  return palette[(item.colorIndex ?? 0) % palette.length] ?? colors.accent;
}

export function LabChart({ series }: { series: readonly LabSeries[] }) {
  const host = useRef<HTMLDivElement>(null);
  const colors = useChartColors();
  const drawn = series.filter((item) => item.points.length > 0);
  const legend = drawn.filter(
    (item) => item.role !== "low" && item.role !== "high",
  );

  useEffect(() => {
    const node = host.current;
    const rows = series.filter((item) => item.points.length > 0);
    if (!node || rows.length === 0) return;
    const chart = createChart(node, {
      autoSize: true,
      layout: {
        background: { color: colors.night },
        attributionLogo: true,
        textColor: colors.mist,
      },
      grid: {
        vertLines: { color: colors.hairline },
        horzLines: { color: colors.hairline },
      },
      rightPriceScale: { borderColor: colors.hairline },
      timeScale: { borderColor: colors.hairline, timeVisible: true },
    });
    for (const item of rows) {
      const outer = item.role === "low" || item.role === "high";
      const line = chart.addSeries(LineSeries, {
        color: lineColor(item, colors),
        lineWidth: outer ? 1 : 2,
        lineStyle: outer ? LineStyle.Dashed : LineStyle.Solid,
        lineVisible: item.role !== "recorded",
        pointMarkersVisible:
          item.role === "recorded" || item.points.length === 1,
        priceLineVisible: false,
        lastValueVisible: false,
      });
      line.setData(
        item.points.map(({ time, value }) => ({
          time: time as UTCTimestamp,
          value,
        })),
      );
    }
    chart.timeScale().fitContent();
    const stopNaming = nameAttribution(node);
    return () => {
      stopNaming();
      chart.remove();
    };
  }, [series, colors]);

  return (
    <>
      <div
        className="q-lab-chart"
        ref={host}
        role="img"
        aria-label={COPY.chart}
      />
      {legend.length > 0 ? (
        <ul className="q-lab-legend" aria-label={COPY.chartLegend}>
          {legend.map((item) => (
            <li key={item.label}>
              <span
                data-recorded={item.role === "recorded" || undefined}
                style={{ color: lineColor(item, colors) }}
                aria-hidden="true"
              />
              {item.label}
            </li>
          ))}
        </ul>
      ) : null}
    </>
  );
}
