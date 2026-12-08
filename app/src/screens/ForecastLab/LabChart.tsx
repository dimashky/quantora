/**
 * The Lab chart: context closes, each model's summary lines, then recorded closes.
 * Created when there is something to draw. Colours are words in the legend as well.
 */

import { LineSeries, LineStyle, createChart } from "lightweight-charts";
import { useEffect, useRef } from "react";

import { useChartColors } from "../../shared/chartColors";

export interface LabPoint {
  time: number;
  value: number;
}

export interface LabSeries {
  label: string;
  role: "middle" | "low" | "high" | "context" | "recorded";
  points: readonly LabPoint[];
}

export function LabChart({ series }: { series: readonly LabSeries[] }) {
  const host = useRef<HTMLDivElement>(null);
  const colors = useChartColors();
  const drawn = series.filter((item) => item.points.length > 0);

  useEffect(() => {
    const node = host.current;
    const rows = series.filter((item) => item.points.length > 0);
    if (!node || rows.length === 0) return;
    const chart = createChart(node, {
      autoSize: true,
      layout: {
        background: { color: colors.night },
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
      const middle = item.role === "middle" || item.role === "context";
      const api = chart.addSeries(LineSeries, {
        title: item.label,
        color:
          item.role === "recorded"
            ? colors.amber
            : middle
              ? colors.snow
              : colors.mist,
        lineWidth: middle ? 2 : 1,
        lineStyle: middle ? LineStyle.Solid : LineStyle.Dashed,
        priceLineVisible: false,
        lastValueVisible: false,
      });
      api.setData(
        item.points.map((point) => ({
          time: point.time as never,
          value: point.value,
        })),
      );
    }
    return () => {
      chart.remove();
    };
  }, [series, colors]);

  if (drawn.length === 0) return null;
  return (
    <div
      className="q-lab-chart"
      ref={host}
      role="img"
      aria-label="Forecast chart"
    />
  );
}
