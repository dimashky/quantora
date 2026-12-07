/**
 * Chart patterns as lines on the candles: each detection becomes a polyline through its
 * defining points, plus its neckline (double tops and bottoms, head and shoulders) or its
 * parallel or converging edges (ranges, channels, triangles, wedges, flags and pennants, the
 * last two with their pole as a short extra line). A confirmed pattern is solid and an unconfirmed or
 * pending one is dashed; the colour follows the side the rule watches for a close through
 * the line (fall colour for down, rise colour for up, the quiet colour for either side), which
 * is not a forecast. Wedges are always drawn in the quiet colour: a rising wedge watches the
 * down side by rule, and a fall colour on a rising shape would read as a call. The label at
 * the end of the outline says the kind (and "unconfirmed" or "pending") in words, so neither
 * colour nor dash is the only cue.
 */

import type { components } from "../../engine/schema";
import { lowerBound } from "./window";

export type Detection = components["schemas"]["Detection"];

/** The most detections drawn; the engine already returns at most this many, newest first. */
export const MAX_PATTERN_LINES = 40;

/** The colours a pattern line uses (the rise and fall tokens, and the quiet text colour). */
export interface PatternTokens {
  rise: string;
  fall: string;
  mist: string;
}

export type LinePart =
  "outline" | "neckline" | "upper" | "lower" | "middle" | "pole";

/** One line of a drawing, in the engine's own times (UTC milliseconds) and prices. */
export interface LineSpec {
  id: string;
  detectionId: string;
  part: LinePart;
  color: string;
  dashed: boolean;
  /** 2 for the outline, 1 for the lines that frame it. */
  width: 1 | 2;
  /** Ascending in time. */
  points: { ts: number; price: number }[];
  /** The text at the end of the line; set on one line of each detection. */
  label: string | null;
  /** Put the label above the line's end (tops, ranges, channels) or below it (bottoms). */
  labelAbove: boolean;
}

export const KIND_NAMES: Readonly<Record<Detection["kind"], string>> = {
  double_top: "double top",
  double_bottom: "double bottom",
  head_shoulders: "head and shoulders",
  inverse_head_shoulders: "inverse head and shoulders",
  range: "range",
  channel: "channel",
  ascending_triangle: "ascending triangle",
  descending_triangle: "descending triangle",
  symmetrical_triangle: "symmetrical triangle",
  rising_wedge: "rising wedge",
  falling_wedge: "falling wedge",
  flag: "flag",
  pennant: "pennant",
};

/** Kinds drawn in the quiet colour whatever side their rule watches (see the file header). */
const NEUTRAL_KINDS: ReadonlySet<Detection["kind"]> = new Set([
  "rising_wedge",
  "falling_wedge",
]);

export type PatternKind = Detection["kind"];

/** Every kind, in the engine's order. */
export const PATTERN_KINDS: readonly PatternKind[] = Object.keys(
  KIND_NAMES,
) as PatternKind[];

/** The kinds as the Patterns switches group them. Every kind is in exactly one group. */
export const PATTERN_GROUPS: readonly {
  id: string;
  label: string;
  kinds: readonly PatternKind[];
}[] = [
  {
    id: "reversal",
    label: "Reversal patterns",
    kinds: [
      "double_top",
      "double_bottom",
      "head_shoulders",
      "inverse_head_shoulders",
    ],
  },
  {
    id: "triangles",
    label: "Triangles and wedges",
    kinds: [
      "ascending_triangle",
      "descending_triangle",
      "symmetrical_triangle",
      "rising_wedge",
      "falling_wedge",
    ],
  },
  { id: "flags", label: "Flags and pennants", kinds: ["flag", "pennant"] },
  { id: "bands", label: "Ranges and channels", kinds: ["range", "channel"] },
];

/** `double top`, or `double top, unconfirmed` while it is not confirmed. */
export function patternLabel(d: Pick<Detection, "kind" | "status">): string {
  const name = KIND_NAMES[d.kind];
  return d.status === "confirmed" ? name : `${name}, ${d.status}`;
}

interface Pt {
  ts: number;
  price: number;
}

const byTime = (a: Pt, b: Pt) => a.ts - b.ts;

const EDGE_ROLE = /^(upper|lower|middle|pole)_(start|end)$/;

/**
 * The points of a range, channel, triangle, wedge, flag or pennant grouped by edge (and the
 * pole of a flag or pennant), in the order they first appear.
 */
function edges(points: Detection["points"]): [LinePart, Pt[]][] | null {
  const out = new Map<LinePart, Pt[]>();
  for (const p of points) {
    const m = EDGE_ROLE.exec(p.role);
    if (!m) return null;
    const part = m[1] as LinePart;
    const list = out.get(part) ?? [];
    list.push({ ts: p.ts, price: p.price });
    out.set(part, list);
  }
  return [...out.entries()];
}

export function patternLines(
  detections: readonly Detection[],
  tokens: PatternTokens,
): LineSpec[] {
  const out: LineSpec[] = [];
  for (const d of detections.slice(0, MAX_PATTERN_LINES)) {
    const color =
      NEUTRAL_KINDS.has(d.kind) || d.direction === "either"
        ? tokens.mist
        : d.direction === "down"
          ? tokens.fall
          : tokens.rise;
    const dashed = d.status !== "confirmed";
    const labelAbove = d.direction !== "up";
    const parts: [LinePart, Pt[]][] = edges(d.points) ?? [
      ["outline", d.points.map((p) => ({ ts: p.ts, price: p.price }))],
    ];
    if (d.neckline)
      parts.push([
        "neckline",
        [
          { ts: d.neckline.ts0, price: d.neckline.price0 },
          { ts: d.neckline.ts1, price: d.neckline.price1 },
        ],
      ]);
    let labelled = false;
    for (const [part, raw] of parts) {
      const points = [...raw].sort(byTime);
      if (points.length < 2) continue;
      const main = part === "outline" || part === "upper";
      out.push({
        id: `${d.id}:${part}`,
        detectionId: d.id,
        part,
        color,
        dashed,
        width: part === "outline" ? 2 : 1,
        points,
        label: main && !labelled ? patternLabel(d) : null,
        labelAbove,
      });
      if (main) labelled = true;
    }
  }
  return out;
}

/**
 * A line's data for the chart: each point on its bar (by the bar's open time) at the chart's
 * display time in seconds. A point that is not a bar of the window is left out, and times
 * stay strictly ascending (the library requires it); of two points on one bar the later wins.
 */
export function lineSeriesData(
  points: readonly Pt[],
  ts: Float64Array,
  tsDisplay: Float64Array,
): { time: number; value: number }[] {
  const out: { time: number; value: number }[] = [];
  for (const p of [...points].sort(byTime)) {
    const i = lowerBound(ts, p.ts);
    const shown = tsDisplay[i];
    if (i >= ts.length || ts[i] !== p.ts || shown === undefined) continue;
    const time = shown / 1000;
    const last = out[out.length - 1];
    if (last?.time === time) last.value = p.price;
    else if (last === undefined || time > last.time)
      out.push({ time, value: p.price });
  }
  return out;
}
