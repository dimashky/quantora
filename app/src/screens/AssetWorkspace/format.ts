/**
 * Plain-language labels and number/date formats for the Asset workspace. Times are shown
 * in UTC in the mockup (the display-timezone setting arrives with Plan B2), and say so.
 */

import type { Timeframe } from "../../engine/bars";
import type { Instrument } from "./data";

const DATE = new Intl.DateTimeFormat("en-GB", {
  day: "numeric",
  month: "short",
  year: "numeric",
  timeZone: "UTC",
});

const DATE_TIME = new Intl.DateTimeFormat("en-GB", {
  day: "numeric",
  month: "short",
  year: "numeric",
  hour: "2-digit",
  minute: "2-digit",
  hourCycle: "h23",
  timeZone: "UTC",
});

const COUNT = new Intl.NumberFormat("en-US");
const COMPACT = new Intl.NumberFormat("en-US", {
  notation: "compact",
  maximumFractionDigits: 2,
});

/** "4 Dec 2025". */
export function formatDate(ms: number): string {
  return DATE.format(ms);
}

/** "4 Dec 2025, 14:00" (UTC). */
export function formatDateTime(ms: number): string {
  return DATE_TIME.format(ms);
}

/** A bar's open time at the dataset's resolution. */
export function formatBarTime(ms: number, tf: Timeframe): string {
  return tf === "1D" || tf === "1W" || tf === "1M"
    ? formatDate(ms)
    : `${formatDateTime(ms)} UTC`;
}

export function formatCount(n: number): string {
  return COUNT.format(n);
}

export function formatCompact(n: number): string {
  return COMPACT.format(n);
}

export function formatPrice(n: number, precision: number): string {
  return n.toLocaleString("en-US", {
    minimumFractionDigits: precision,
    maximumFractionDigits: precision,
  });
}

export function plural(n: number, one: string, many = `${one}s`): string {
  return `${formatCount(n)} ${n === 1 ? one : many}`;
}

/** Decimal places for prices: the instrument's, else enough for the price's size. */
export function pricePrecision(
  instrument: Instrument | undefined,
  sample: number | undefined,
): number {
  const p = instrument?.price_precision;
  if (p !== null && p !== undefined && p >= 0) return Math.min(p, 8);
  if (sample === undefined || sample === 0) return 2;
  const abs = Math.abs(sample);
  if (abs >= 1) return 2;
  return Math.min(8, Math.max(2, 1 - Math.floor(Math.log10(abs)) + 2));
}

export function instrumentName(instrument: Instrument): string {
  if (instrument.name) return instrument.name;
  if (instrument.base_asset && instrument.quote_asset)
    return `${instrument.base_asset} in ${instrument.quote_asset}`;
  return instrument.provider_symbol;
}

export interface Explained {
  label: string;
  detail: string;
}

export function evidenceKind(
  kind: string,
  derivedFrom: string | null,
): Explained {
  if (kind === "calculated")
    return {
      label: "Calculated",
      detail: derivedFrom
        ? `Built by Quantora from ${derivedFrom} bars, regular hours only.`
        : "Built by Quantora from shorter bars.",
    };
  return {
    label: "Observed",
    detail: "Bars as the source recorded them. Nothing is filled or smoothed.",
  };
}

export function volumeScope(scope: string, assetClass: string): Explained {
  switch (scope) {
    case "single_venue":
      return {
        label: "Single venue",
        detail:
          assetClass === "crypto"
            ? "Volume traded on this exchange only, in the base asset."
            : "Volume traded on this venue only.",
      };
    case "consolidated":
      return {
        label: "Consolidated",
        detail:
          "Volume across all US venues, extended hours included on daily bars.",
      };
    default:
      return {
        label: "Unknown",
        detail: "The source does not say where its volume was counted.",
      };
  }
}

export const ISSUE_LABELS: Readonly<Record<string, string>> = {
  gap: "Gap",
  missing_volume: "Missing volume",
  zero_volume: "Zero volume",
  ohlc_invalid: "OHLC invalid",
  outlier: "Outlier",
  revised: "Revised",
  duplicate_in_source: "Duplicate in source",
};

export function issueLabel(kind: string): string {
  return ISSUE_LABELS[kind] ?? kind.replace(/_/g, " ");
}

export function corporateActionLabel(
  kind: string,
  ratio: number | null,
): string {
  if (kind === "split" && ratio !== null) {
    return ratio >= 1
      ? `Split ${formatCount(ratio)} for 1`
      : `Reverse split 1 for ${formatCount(Math.round(1 / ratio))}`;
  }
  return kind === "dividend" ? "Dividend" : issueLabel(kind);
}
