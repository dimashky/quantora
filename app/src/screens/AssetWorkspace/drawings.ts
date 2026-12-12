/**
 * Drawings the assistant made (levels, trend lines, zones and marks), in the form the chart
 * draws them. They are stored in UTC milliseconds and raw price; this file turns a time into
 * the chart's display time and drops what cannot be placed.
 */

import type { ColorTokens } from "../../design/tokens";
import { lowerBound } from "./window";

export type DrawingShape = "hline" | "trend" | "zone" | "marker";

/** The colour names the assistant may use, and the theme colour each one is drawn in. */
export const DRAWING_COLORS = {
  amber: "amber",
  green: "rise",
  red: "fall",
  blue: "series5",
  cyan: "series4",
  purple: "series6",
  pink: "series7",
  gray: "mist",
} as const satisfies Record<string, keyof ColorTokens>;

export type DrawingColor = keyof typeof DRAWING_COLORS;

export const DEFAULT_MANUAL_DRAWING_COLOR = "cyan" satisfies DrawingColor;

/** A stored colour name as a theme colour; an unknown name is amber. */
export function drawingColor(name: string | undefined, c: ColorTokens): string {
  const token =
    name !== undefined && name in DRAWING_COLORS
      ? DRAWING_COLORS[name as DrawingColor]
      : "amber";
  return c[token];
}

export interface Drawing {
  id: string;
  instrument_id: number;
  tf: string;
  shape: DrawingShape;
  points: { ts: number; price: number }[];
  label: string;
  created_by: string;
  evidence_ids: string[];
  /** One of `DRAWING_COLORS`; older drawings have none (amber). */
  color?: string;
}

/** What is drawn for one drawing: points in the chart's display seconds. */
export interface DrawingSpec {
  id: string;
  shape: DrawingShape;
  /** "AI · " and the label: the mark is always named as the assistant's. */
  title: string;
  color: string | undefined;
  points: { time: number; price: number }[];
}

/** The `ts` and `tsDisplay` arrays of a bar window. */
export interface TimeAxis {
  ts: Float64Array;
  tsDisplay: Float64Array;
}

/**
 * A stored time as the chart's display time in seconds. A time on or before the last bar is
 * placed on the nearest bar at or after it; a later time continues from the last bar at the
 * real elapsed time. A time before the first bar has no place on this chart (null).
 */
export function displayTime(ts: number, axis: TimeAxis): number | null {
  const n = axis.ts.length;
  const last = axis.ts[n - 1];
  const lastShown = axis.tsDisplay[n - 1];
  const first = axis.ts[0];
  if (
    n === 0 ||
    last === undefined ||
    lastShown === undefined ||
    first === undefined
  )
    return null;
  if (ts < first) return null;
  if (ts > last) return (lastShown + (ts - last)) / 1000;
  const shown = axis.tsDisplay[lowerBound(axis.ts, ts)];
  return shown === undefined ? null : shown / 1000;
}

export const AI_PREFIX = "AI · ";

/** The drawings of one chart as specs, each placed, with the ones that cannot be left out. */
export function drawingSpecs(
  drawings: readonly Drawing[],
  axis: TimeAxis,
): DrawingSpec[] {
  const out: DrawingSpec[] = [];
  for (const d of drawings) {
    const points: DrawingSpec["points"] = [];
    for (const p of d.points) {
      const time = displayTime(p.ts, axis);
      if (time !== null) points.push({ time, price: p.price });
    }
    const need = d.shape === "trend" || d.shape === "zone" ? 2 : 1;
    // A horizontal line has no time of its own: it is drawn across the chart.
    const placed =
      d.shape === "hline" ? d.points.length >= 1 : points.length >= need;
    if (!placed) continue;
    const price = d.points[0]?.price;
    out.push({
      id: d.id,
      shape: d.shape,
      title: AI_PREFIX + d.label,
      color: d.color,
      points:
        d.shape === "hline" && price !== undefined
          ? [{ time: 0, price }]
          : points,
    });
  }
  return out;
}
