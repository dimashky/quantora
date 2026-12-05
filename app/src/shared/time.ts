/**
 * Display time zones. Bars are stored and fetched as UTC epoch ms; the chart axis shows them
 * shifted into the display zone, and the real UTC time is always shown alongside (design §7).
 *
 * Pure and free of DOM globals, so the bars worker can import it.
 */

/** `settings.display_tz`: the engine's literal values. */
export type DisplayTz = "exchange" | "local" | "utc";

const EXCHANGE_ZONE_EQUITY = "America/New_York";
const DAY_MS = 86_400_000;
const QUARTER_MS = 900_000;
/** Lightweight Charts works in whole seconds: display times must differ by at least this. */
const CHART_STEP_MS = 1000;

function isZone(zone: string | null | undefined): zone is string {
  if (!zone) return false;
  try {
    new Intl.DateTimeFormat("en-US", { timeZone: zone });
    return true;
  } catch {
    return false;
  }
}

/** Daily and longer bars: named by their session date, whatever the display zone. */
const PERIOD_TF = new Set(["1D", "1W", "1M"]);

/**
 * The zone a dataset's period bars are keyed in: equity daily, weekly and monthly bars open
 * at 00:00 New York on the session date, every other asset class's at 00:00 UTC.
 */
export function keyZone(assetClass: string): string {
  return assetClass === "equity" || assetClass === "etf"
    ? EXCHANGE_ZONE_EQUITY
    : "UTC";
}

/**
 * The IANA zone a display setting resolves to. "exchange" is the instrument's own `tz` when
 * that is a valid IANA zone, else the asset class's (equities New York, the rest UTC).
 *
 * Daily and longer bars (`tf` 1D/1W/1M) ignore the setting and use their key zone, so each
 * bar keeps its session date: shifted into a zone west of the key, 00:00 would fall on the
 * day before.
 */
export function zoneFor(
  tz: DisplayTz,
  assetClass: string,
  instrumentTz?: string | null,
  tf?: string,
): string {
  if (tf !== undefined && PERIOD_TF.has(tf)) return keyZone(assetClass);
  if (tz === "utc") return "UTC";
  if (tz === "local") {
    return new Intl.DateTimeFormat().resolvedOptions().timeZone;
  }
  if (isZone(instrumentTz)) return instrumentTz;
  return keyZone(assetClass);
}

const zoneParts = new Map<string, Intl.DateTimeFormat>();

function partsFormat(zone: string): Intl.DateTimeFormat {
  let f = zoneParts.get(zone);
  if (!f) {
    f = new Intl.DateTimeFormat("en-US", {
      timeZone: zone,
      hourCycle: "h23",
      year: "numeric",
      month: "numeric",
      day: "numeric",
      hour: "numeric",
      minute: "numeric",
      second: "numeric",
    });
    zoneParts.set(zone, f);
  }
  return f;
}

/** The zone's offset from UTC at `ts`, in ms (negative west of Greenwich). */
export function offsetMs(ts: number, zone: string): number {
  if (zone === "UTC") return 0;
  const whole = Math.floor(ts / 1000) * 1000;
  let y = 0;
  let mo = 0;
  let d = 0;
  let h = 0;
  let mi = 0;
  let s = 0;
  for (const p of partsFormat(zone).formatToParts(whole)) {
    const v = Number(p.value);
    if (p.type === "year") y = v;
    else if (p.type === "month") mo = v;
    else if (p.type === "day") d = v;
    else if (p.type === "hour") h = v;
    else if (p.type === "minute") mi = v;
    else if (p.type === "second") s = v;
  }
  return Date.UTC(y, mo - 1, d, h, mi, s) - whole;
}

/** The last bar of the previous window, so a following window continues its display times. */
export interface ShiftSeed {
  /** Informational; only `prevShifted` is used. */
  prevTs?: number;
  prevShifted: number;
}

/**
 * Display times for every bar: `ts + offset`, each by its own offset, clamped to be at least
 * one second after the previous bar's display time. When clocks go back an hour repeats; the
 * bars inside it get compressed display times one second apart (the chart spaces bars by
 * index, so layout is unaffected), and the first bar whose true local time is later resumes
 * the real local clock. Output is strictly increasing, as Lightweight Charts requires. The
 * real time stays in `ts`.
 *
 * Merged pages must be re-shifted from their first bar, or seeded with the display time of
 * the bar before the window.
 *
 * The offset is read twice per UTC day; only a day on which it changes is resolved per
 * quarter hour, so 20k bars cost a few thousand `Intl` calls, not 20k.
 */
export function shiftToZone(
  ts: Float64Array,
  zone: string,
  seed?: ShiftSeed,
): Float64Array {
  const n = ts.length;
  const out = new Float64Array(n);
  let day = Number.NaN;
  let dayOffset = 0;
  let dayFlat = true;
  const quarters = new Map<number, number>();
  let prev = seed?.prevShifted ?? Number.NEGATIVE_INFINITY;
  for (let i = 0; i < n; i++) {
    const t = ts[i] ?? 0;
    let shifted: number;
    if (zone === "UTC") {
      shifted = t;
    } else {
      const d = Math.floor(t / DAY_MS);
      if (d !== day) {
        day = d;
        const start = offsetMs(d * DAY_MS, zone);
        const end = offsetMs((d + 1) * DAY_MS - 1, zone);
        dayOffset = start;
        dayFlat = start === end;
        quarters.clear();
      }
      if (dayFlat) {
        shifted = t + dayOffset;
      } else {
        const q = Math.floor(t / QUARTER_MS);
        let off = quarters.get(q);
        if (off === undefined) {
          off = offsetMs(q * QUARTER_MS, zone);
          quarters.set(q, off);
        }
        shifted = t + off;
      }
    }
    if (shifted < prev + CHART_STEP_MS) shifted = prev + CHART_STEP_MS;
    out[i] = shifted;
    prev = shifted;
  }
  return out;
}

const UTC_STAMP = new Intl.DateTimeFormat("en-GB", {
  timeZone: "UTC",
  day: "numeric",
  month: "short",
  year: "numeric",
  hour: "2-digit",
  minute: "2-digit",
  hourCycle: "h23",
});

/** "4 Dec 2025, 14:00 UTC". */
export function formatUtc(ms: number): string {
  return `${UTC_STAMP.format(ms)} UTC`;
}

/** The same instant in `zone`, with the zone's abbreviation: "4 Dec 2025, 09:00 EST". */
export function formatInZone(ms: number, zone: string): string {
  const clock = new Intl.DateTimeFormat("en-GB", {
    timeZone: zone,
    day: "numeric",
    month: "short",
    year: "numeric",
    hour: "2-digit",
    minute: "2-digit",
    hourCycle: "h23",
  }).format(ms);
  // en-GB spells New York as "GMT-5"; en-US has the familiar EST/EDT.
  const name = new Intl.DateTimeFormat("en-US", {
    timeZone: zone,
    timeZoneName: "short",
  })
    .formatToParts(ms)
    .find((p) => p.type === "timeZoneName")?.value;
  return name ? `${clock} ${name}` : clock;
}
