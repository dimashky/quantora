/** Plain-language summaries of a scan's configuration, and number formats for its values. */

import type { components } from "../../engine/schema";
import { formatDate, formatDateTime } from "../AssetWorkspace/format";
import { opLabel } from "./drafts";

type ScanBody = components["schemas"]["ScanBody"];
type FeatureDef = components["schemas"]["FeatureDef"];

export function describeCondition(
  c: ScanBody["conditions"][number],
  features: readonly FeatureDef[],
): string {
  const label = features.find((f) => f.id === c.feature)?.label ?? c.feature;
  return c.op === "between"
    ? `${label} between ${String(c.value)} and ${String(c.value2 ?? "")}`
    : `${label} ${opLabel(c.op)} ${String(c.value)}`;
}

export function describeUniverse(
  u: ScanBody["universe"],
  watchlists: readonly { id: number; name: string }[],
): string {
  if (u.kind === "all") return "All instruments";
  const name = watchlists.find((w) => w.id === u.id)?.name;
  return name === undefined ? "A watchlist" : `Watchlist ${name}`;
}

export function describeConfig(
  config: ScanBody,
  features: readonly FeatureDef[],
  watchlists: readonly { id: number; name: string }[],
): string {
  return [
    describeUniverse(config.universe, watchlists),
    `${config.tf} bars`,
    config.conditions.map((c) => describeCondition(c, features)).join(" and "),
  ].join(" · ");
}

/** Two requests that ask the same question (the engine's stored copy adds a sort). */
export function sameRequest(a: ScanBody, b: ScanBody): boolean {
  const key = (s: ScanBody) =>
    JSON.stringify([
      s.tf,
      s.adjust,
      s.sessions,
      s.universe.kind,
      s.universe.id ?? null,
      s.benchmark_id ?? null,
      s.conditions.map((c) => [c.feature, c.op, c.value, c.value2 ?? null]),
    ]);
  return key(a) === key(b);
}

export const runTime = (ms: number): string => `${formatDateTime(ms)} UTC`;

/** A feature value with its unit, to the precision the unit deserves. */
export function formatValue(
  feature: FeatureDef | undefined,
  v: number | null,
): string {
  if (v === null) return "n/a";
  switch (feature?.unit) {
    case "x":
      return `${v.toFixed(2)}x`;
    case "%":
      return `${v.toFixed(2)}%`;
    case "epoch ms":
      return formatDate(v);
    case "bars":
    case "-1, 0 or 1":
      return String(Math.round(v));
    default:
      return v.toFixed(2);
  }
}

export function caveatText(c: {
  flagged_bars: number;
  stale_bars: number | null;
  provisional: boolean;
}): string {
  const parts: string[] = [];
  if (c.flagged_bars > 0)
    parts.push(
      `${String(c.flagged_bars)} flagged ${c.flagged_bars === 1 ? "bar" : "bars"}`,
    );
  if (c.stale_bars !== null && c.stale_bars > 0)
    parts.push(
      `${String(c.stale_bars)} ${c.stale_bars === 1 ? "bar" : "bars"} stale`,
    );
  if (c.provisional) parts.push("provisional");
  return parts.length === 0 ? "None" : parts.join("; ");
}
