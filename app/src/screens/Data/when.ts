/**
 * Times and provenance words shared by Coverage and Issues. Times are shown in the
 * display-time-zone setting (`zoneFor`); daily and longer bars are named by their session
 * date, which does not depend on the zone.
 */

import type { components } from "../../engine/schema";
import { type DisplayTz, formatInZone, zoneFor } from "../../shared/time";
import { formatDayMs } from "./data";

type Instrument = components["schemas"]["Instrument"];

const DAILY = new Set(["1D", "1W", "1M"]);
const DISPLAY_TZ = new Set<string>(["exchange", "local", "utc"]);

/** Evidence kind is computed, never stored: a `derived:` source is calculated. */
export function evidenceOf(source: string): "Calculated" | "Observed" {
  return source.startsWith("derived:") ? "Calculated" : "Observed";
}

/** A moment (a sync, a bar open) in the display zone: "4 Dec 2026, 09:00 EST". */
export function formatWhenIn(ms: number, zone: string): string {
  return formatInZone(ms, zone);
}

/** A bar's open: its session date for daily and longer bars, else the moment in the zone. */
export function formatBarIn(ms: number, tf: string, zone: string): string {
  return DAILY.has(tf) ? formatDayMs(ms) : formatInZone(ms, zone);
}

/** From one bar's open to another's; one bar alone is named once. */
export function formatSpan(
  start: number,
  end: number,
  tf: string,
  zone: string,
): string {
  const a = formatBarIn(start, tf, zone);
  return start === end ? a : `${a} – ${formatBarIn(end, tf, zone)}`;
}

/**
 * The display zone for an instrument's rows: the setting, resolved with the instrument's
 * own zone ("exchange") or asset class. Given a daily or longer timeframe, the zone its
 * bars are keyed in.
 */
export function zonesFor(
  displayTz: string | undefined,
  instruments: readonly Instrument[] | undefined,
): (instrumentId: number, assetClass?: string, tf?: string) => string {
  const tz: DisplayTz =
    displayTz !== undefined && DISPLAY_TZ.has(displayTz)
      ? (displayTz as DisplayTz)
      : "exchange";
  const byId = new Map((instruments ?? []).map((i) => [i.id, i]));
  return (instrumentId, assetClass, tf) => {
    const i = byId.get(instrumentId);
    return zoneFor(tz, assetClass ?? i?.asset_class ?? "", i?.tz, tf);
  };
}
