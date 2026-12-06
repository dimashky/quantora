/**
 * Pure state derivation for the indicators: calculating, provisional, no volume, flagged
 * bars, and the plain-language text for the engine's refusals.
 */

import {
  type IndicatorDef,
  type IndicatorEvidence,
  type IndicatorSpec,
  columnPrefixFor,
} from "../../engine/indicators";
import { specKey } from "./layout";
import type { IndicatorStatus } from "./useIndicators";

export interface IndicatorStates {
  calculating: boolean;
  provisional: { active: boolean; message: string | null };
  /** Spec key to true: a volume indicator whose every value in the window is missing volume. */
  noVolume: Record<string, boolean>;
  /** Bars in the window carrying any data flag. */
  flaggedBars: number;
}

/** The result's rows: how many bars the window has, and each bar's own data flags. */
export interface StateRows {
  count: number;
  flags?: Uint8Array | undefined;
}

export const NO_VOLUME_TEXT = "No volume for this range";

export function deriveStates(
  evidence: Partial<IndicatorEvidence> | null,
  defs: readonly IndicatorDef[],
  selection: readonly IndicatorSpec[],
  status: IndicatorStatus,
  rows: StateRows = { count: 0 },
): IndicatorStates {
  const noVolume: Record<string, boolean> = {};
  const nulls = evidence?.null_counts;
  if (nulls && rows.count > 0) {
    for (const spec of selection) {
      const def = defs.find((d) => d.id === spec.id);
      if (!def?.needs_volume) continue;
      const prefix = columnPrefixFor(def, spec.params);
      const cols = def.outputs
        .filter((o) => o.kind === "float")
        .map((o) => `${prefix}.${o.name}`);
      // The engine never refuses for a lack of volume; the nulls say it.
      if (
        cols.length > 0 &&
        cols.every((c) => (nulls[c]?.missing_volume ?? 0) >= rows.count)
      )
        noVolume[specKey(spec)] = true;
    }
  }
  let flaggedBars = 0;
  if (rows.flags) {
    for (const f of rows.flags) if (f !== 0) flaggedBars++;
  } else {
    for (const n of Object.values(evidence?.flagged_counts ?? {}))
      flaggedBars += n;
  }
  return {
    calculating: status === "calculating",
    provisional: {
      active: evidence?.provisional?.active === true,
      message: evidence?.provisional?.message ?? null,
    },
    noVolume,
    flaggedBars,
  };
}

const ENGINE_ERRORS: Record<string, { message: string; hint: string }> = {
  "analysis.bad_params": {
    message: "One of the indicator settings is not valid.",
    hint: "Open the indicator's settings and check the numbers.",
  },
  "analysis.window_too_large": {
    message: "That is too many bars to calculate at once.",
    hint: "Zoom in, or pick a longer timeframe.",
  },
  "analysis.data_changed": {
    message: "The bars changed while the indicators were being calculated.",
    hint: "Try again.",
  },
};

/** The message and hint to show for an indicator failure: ours for known engine codes. */
export function indicatorErrorText(error: Error | null): {
  message: string;
  hint: string | null;
} {
  const code =
    error && "code" in error && typeof error.code === "string"
      ? error.code
      : null;
  const known = code ? ENGINE_ERRORS[code] : undefined;
  if (known) return known;
  const hint =
    error && "hint" in error && typeof error.hint === "string"
      ? error.hint
      : null;
  return { message: error?.message ?? "", hint };
}
