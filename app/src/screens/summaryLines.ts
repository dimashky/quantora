/** One close series drawn for a stored forecast: a band, or three quantile levels. */

import { shiftToZone } from "../shared/time";
import { COPY } from "./forecastCopy";

export type LineRole = "middle" | "low" | "high";

export interface SummaryLine {
  role: LineRole;
  label: string;
  values: number[];
}

function closeIndex(channels: readonly string[]): number {
  const found = channels.indexOf("close");
  return found >= 0 ? found : Math.max(0, channels.length - 1);
}

function median(values: readonly number[]): number {
  const sorted = [...values].sort((a, b) => a - b);
  const mid = Math.floor(sorted.length / 2);
  if (sorted.length % 2 === 1) return sorted[mid] ?? Number.NaN;
  return ((sorted[mid - 1] ?? Number.NaN) + (sorted[mid] ?? Number.NaN)) / 2;
}

function at(
  values: readonly (readonly (readonly number[])[])[],
  row: number,
  step: number,
  channel: number,
): number | undefined {
  return values[row]?.[step]?.[channel];
}

/**
 * Sample paths become the median close and the lowest and highest close at each step.
 * Quantile rows stay the trained levels nearest 0.1, 0.5 and 0.9. The 0.5 row is that
 * level, even when it is not the median of the rows.
 */
export function summaryLines(input: {
  distribution: string;
  channels: readonly string[];
  values: readonly (readonly (readonly number[])[])[];
  quantileLevels: readonly number[] | null;
}): SummaryLine[] {
  const channel = closeIndex(input.channels);
  const height = input.values[0]?.length ?? 0;
  if (height === 0 || input.values.length === 0) return [];
  if (input.distribution === "quantiles") {
    const levels = input.quantileLevels ?? [];
    const wanted: { role: LineRole; level: number; label: string }[] = [
      { role: "low", level: 0.1, label: "0.1 close" },
      { role: "middle", level: 0.5, label: "0.5 close" },
      { role: "high", level: 0.9, label: "0.9 close" },
    ];
    const out: SummaryLine[] = [];
    for (const item of wanted) {
      let index = -1;
      for (let i = 0; i < levels.length; i++) {
        const level = levels[i];
        if (level !== undefined && Math.abs(level - item.level) <= 1e-6)
          index = i;
      }
      if (index < 0) continue;
      const values: number[] = [];
      for (let step = 0; step < height; step++) {
        values.push(at(input.values, index, step, channel) ?? Number.NaN);
      }
      out.push({ role: item.role, label: item.label, values });
    }
    return out;
  }
  const low: number[] = [];
  const mid: number[] = [];
  const high: number[] = [];
  for (let step = 0; step < height; step++) {
    const samples: number[] = [];
    for (let row = 0; row < input.values.length; row++) {
      const value = at(input.values, row, step, channel);
      if (value !== undefined && Number.isFinite(value)) samples.push(value);
    }
    if (samples.length === 0) {
      low.push(Number.NaN);
      mid.push(Number.NaN);
      high.push(Number.NaN);
    } else {
      low.push(Math.min(...samples));
      mid.push(median(samples));
      high.push(Math.max(...samples));
    }
  }
  return [
    { role: "middle", label: COPY.medianClose, values: mid },
    { role: "low", label: COPY.lowestClose, values: low },
    { role: "high", label: COPY.highestClose, values: high },
  ];
}

/** Chart times in seconds, strictly increasing, shifted into `zone` like the candles. */
export function displayPoints(
  ts: readonly number[],
  values: readonly number[],
  zone: string,
  prevShifted?: number,
): { time: number; value: number }[] {
  const shifted = shiftToZone(
    Float64Array.from(ts),
    zone,
    prevShifted === undefined ? undefined : { prevShifted },
  );
  const out: { time: number; value: number }[] = [];
  const n = Math.min(ts.length, values.length);
  for (let i = 0; i < n; i++) {
    const value = values[i];
    if (value === undefined || !Number.isFinite(value)) continue;
    const time = (shifted[i] ?? 0) / 1000;
    const last = out[out.length - 1];
    if (last !== undefined && time <= last.time) continue;
    out.push({ time, value });
  }
  return out;
}
