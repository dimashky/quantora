/** The scanner's named condition sets. Thresholds are stated defaults, all editable. */

import type { components } from "../../engine/schema";

export type Condition = components["schemas"]["Condition"];

export interface Preset {
  id: string;
  label: string;
  conditions: readonly Condition[];
}

const c = (feature: string, op: Condition["op"], value: number): Condition => ({
  feature,
  op,
  value,
  value2: null,
});

export const PRESETS: readonly Preset[] = [
  {
    id: "unusual-volume",
    label: "Unusual volume",
    conditions: [c("rel_volume", ">=", 2)],
  },
  {
    id: "high-volatility",
    label: "High volatility",
    conditions: [c("atr_percentile", ">=", 0.9)],
  },
  {
    id: "large-move",
    label: "Large recent move",
    conditions: [c("abs_ret_5", ">=", 10)],
  },
  { id: "rsi-high", label: "RSI high", conditions: [c("rsi", ">=", 70)] },
  { id: "rsi-low", label: "RSI low", conditions: [c("rsi", "<=", 30)] },
  {
    id: "near-high",
    label: "Near 250-bar high",
    conditions: [c("dist_high_250_pct", ">=", -2)],
  },
  {
    id: "near-low",
    label: "Near 250-bar low",
    conditions: [c("dist_low_250_pct", "<=", 2)],
  },
  {
    id: "breakout-participation",
    label: "Breakout with participation",
    conditions: [c("breakout", ">=", 1), c("rel_volume", ">=", 1.5)],
  },
  {
    id: "corr-break",
    label: "Correlation break",
    conditions: [c("abs_corr_change", ">=", 0.4)],
  },
];

/** Features that compare an instrument with a benchmark. */
export const CORR_FEATURES: ReadonlySet<string> = new Set([
  "corr_change",
  "abs_corr_change",
]);

export const MAX_CONDITIONS = 4;
