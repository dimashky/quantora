/**
 * The chart's bar window: up to 20,000 consecutive bars of one dataset, grown a page at a
 * time as the chart scrolls back (or forward again after a trim), and patched in place
 * when the engine says a range of the dataset changed.
 *
 * Pure functions over typed arrays; every merge returns a new window and never mutates its
 * inputs. `tsDisplay` stays strictly increasing over the whole window (ruling R12): a page
 * appended at the end continues the shift from the window's last display time; anything
 * else re-shifts the whole window from its first bar.
 */

import type { BarsMeta, BarsPage, Timeframe } from "../../engine/bars";
import { shiftToZone } from "../../shared/time";

/** The most bars the window holds (the engine's own per-read maximum). */
export const WINDOW_CAP = 20_000;

export interface BarWindow {
  /** The request key the window was read under (see `requestKey`). */
  key: string;
  instrumentId: number;
  tf: Timeframe;
  source: string;
  /** The display zone `tsDisplay` is shifted into. */
  zone: string;
  /** Bar open time, UTC epoch ms. The only time that goes back to the engine. */
  ts: Float64Array;
  /** `ts` in the display zone, strictly increasing: what the chart plots. */
  tsDisplay: Float64Array;
  o: Float64Array;
  h: Float64Array;
  l: Float64Array;
  c: Float64Array;
  v: Float64Array;
  flags: Uint8Array;
  session: Uint8Array;
  /** Provenance from the first page's headers. */
  meta: Pick<BarsMeta, "volumeScope" | "evidenceKind" | "adjust">;
  /** The dataset holds bars before the window's first bar. */
  hasMoreBefore: boolean;
  /** The dataset holds bars after the window's last bar (the window was trimmed). */
  hasMoreAfter: boolean;
}

export interface WindowIdent {
  key: string;
  instrumentId: number;
  tf: Timeframe;
  source: string;
  zone: string;
}

export interface DatasetIdent {
  instrumentId: number;
  tf: Timeframe;
  source: string;
}

/**
 * `instrumentId|tf|source|sessions|tz`: every bar response is tagged with the key it was
 * requested under, and dropped unless that key is still the current one. `zone` is the
 * resolved display zone, so a change of instrument zone invalidates too.
 */
export function requestKey(
  dataset: DatasetIdent,
  sessions: string,
  zone: string,
): string {
  return [
    String(dataset.instrumentId),
    dataset.tf,
    dataset.source,
    sessions,
    zone,
  ].join("|");
}

export function windowFromPage(page: BarsPage, ident: WindowIdent): BarWindow {
  return {
    ...ident,
    ts: page.ts,
    tsDisplay: page.tsDisplay,
    o: page.open,
    h: page.high,
    l: page.low,
    c: page.close,
    v: page.volume,
    flags: page.flags,
    session: page.session,
    meta: {
      volumeScope: page.meta.volumeScope,
      evidenceKind: page.meta.evidenceKind,
      adjust: page.meta.adjust,
    },
    hasMoreBefore: page.meta.hasMoreBefore,
    hasMoreAfter: page.meta.hasMoreAfter,
  };
}

type Column = "ts" | "o" | "h" | "l" | "c" | "v" | "flags" | "session";
const COLUMNS: readonly Column[] = [
  "ts",
  "o",
  "h",
  "l",
  "c",
  "v",
  "flags",
  "session",
];

/** A page's columns under the window's names (tsDisplay is handled separately). */
interface Cols {
  ts: Float64Array;
  o: Float64Array;
  h: Float64Array;
  l: Float64Array;
  c: Float64Array;
  v: Float64Array;
  flags: Uint8Array;
  session: Uint8Array;
}

function pageCols(page: BarsPage): Cols {
  return {
    ts: page.ts,
    o: page.open,
    h: page.high,
    l: page.low,
    c: page.close,
    v: page.volume,
    flags: page.flags,
    session: page.session,
  };
}

/** A view of rows [from, to) of every column (no copy). */
function slice(cols: Cols, from: number, to: number): Cols {
  const out = {} as Record<Column, Float64Array | Uint8Array>;
  for (const k of COLUMNS) out[k] = cols[k].subarray(from, to);
  return out as unknown as Cols;
}

/** The given row ranges, joined into fresh arrays in order. */
function join(parts: readonly Cols[]): Cols {
  const n = parts.reduce((sum, p) => sum + p.ts.length, 0);
  const out = {} as Record<Column, Float64Array | Uint8Array>;
  for (const k of COLUMNS) {
    const arr =
      k === "flags" || k === "session"
        ? new Uint8Array(n)
        : new Float64Array(n);
    let at = 0;
    for (const p of parts) {
      (arr as Float64Array).set(p[k], at);
      at += p.ts.length;
    }
    out[k] = arr;
  }
  return out as unknown as Cols;
}

/** Index of the first bar with ts >= target (n if none). */
export function lowerBound(ts: Float64Array, target: number): number {
  let lo = 0;
  let hi = ts.length;
  while (lo < hi) {
    const mid = (lo + hi) >> 1;
    if ((ts[mid] ?? 0) < target) lo = mid + 1;
    else hi = mid;
  }
  return lo;
}

/** Index of the first bar with ts > target (n if none). */
function upperBound(ts: Float64Array, target: number): number {
  let lo = 0;
  let hi = ts.length;
  while (lo < hi) {
    const mid = (lo + hi) >> 1;
    if ((ts[mid] ?? 0) <= target) lo = mid + 1;
    else hi = mid;
  }
  return lo;
}

function withCols(
  win: BarWindow,
  cols: Cols,
  tsDisplay: Float64Array,
  more: { hasMoreBefore: boolean; hasMoreAfter: boolean },
): BarWindow {
  return { ...win, ...cols, tsDisplay, ...more };
}

/**
 * Put an older page in front of the window. Bars at or after the window's first bar are
 * ignored. Over `cap`, the newest bars go (the window then has more after it).
 */
export function mergeOlder(
  win: BarWindow,
  page: BarsPage,
  cap = WINDOW_CAP,
): { win: BarWindow; prepended: number } {
  const first = win.ts[0];
  const p = pageCols(page);
  const take = first === undefined ? p.ts.length : lowerBound(p.ts, first);
  const n = win.ts.length;
  const keep = Math.min(n, Math.max(0, cap - take));
  const cols = join([slice(p, 0, take), slice(win, 0, keep)]);
  const trimmed = keep < n;
  return {
    win: withCols(win, cols, shiftToZone(cols.ts, win.zone), {
      hasMoreBefore: page.meta.hasMoreBefore,
      hasMoreAfter: win.hasMoreAfter || trimmed,
    }),
    prepended: take,
  };
}

/**
 * Put a newer page after the window. Bars at or before the window's last bar are ignored.
 * Over `cap`, the oldest bars go (the window then has more before it).
 */
export function mergeNewer(
  win: BarWindow,
  page: BarsPage,
  cap = WINDOW_CAP,
): { win: BarWindow; appended: number } {
  const n = win.ts.length;
  const last = win.ts[n - 1];
  const p = pageCols(page);
  const from = last === undefined ? 0 : upperBound(p.ts, last);
  const added = slice(p, from, p.ts.length);
  const appended = added.ts.length;
  const drop = Math.max(0, n + appended - cap);
  const cols = join([slice(win, drop, n), added]);
  const prevShifted = win.tsDisplay[n - 1];
  const addedDisplay = shiftToZone(
    added.ts,
    win.zone,
    prevShifted === undefined ? undefined : { prevShifted },
  );
  const tsDisplay = new Float64Array(cols.ts.length);
  tsDisplay.set(win.tsDisplay.subarray(drop, n), 0);
  tsDisplay.set(addedDisplay, n - drop);
  return {
    win: withCols(win, cols, tsDisplay, {
      hasMoreBefore: win.hasMoreBefore || drop > 0,
      hasMoreAfter: page.meta.hasMoreAfter,
    }),
    appended,
  };
}

/**
 * Swap the window's bars inside the page's span [first ts, last ts] for the page's bars
 * (a `data.updated` refresh). Bars outside that span are kept; a page reaching past the
 * window's end extends it. Over `cap`, the oldest bars go.
 */
export function replaceRange(
  win: BarWindow,
  page: BarsPage,
  cap = WINDOW_CAP,
): BarWindow {
  const m = page.ts.length;
  if (m === 0) return win;
  const n = win.ts.length;
  const lo = lowerBound(win.ts, page.ts[0] ?? 0);
  const hi = upperBound(win.ts, page.ts[m - 1] ?? 0);
  const joined = join([slice(win, 0, lo), pageCols(page), slice(win, hi, n)]);
  const drop = Math.max(0, joined.ts.length - cap);
  const cols =
    drop > 0 ? join([slice(joined, drop, joined.ts.length)]) : joined;
  return withCols(win, cols, shiftToZone(cols.ts, win.zone), {
    hasMoreBefore: win.hasMoreBefore || drop > 0,
    hasMoreAfter: win.hasMoreAfter,
  });
}

/**
 * How far the logical range must move so the same bars stay in view when `next` replaces
 * `prev` (a merge of the same request): the prepended count after `mergeOlder`, minus the
 * bars trimmed from the front after `mergeNewer`.
 */
export function viewShift(prev: BarWindow, next: BarWindow): number {
  const a = prev.ts[0];
  const b = next.ts[0];
  if (a === undefined || b === undefined) return 0;
  return b <= a ? lowerBound(next.ts, a) : -lowerBound(prev.ts, b);
}

/**
 * Whether a changed range [start, end] touches what the window shows. A window that reaches
 * the dataset's start (or end) owns everything before (or after) it too.
 */
export function overlapsWindow(
  win: BarWindow,
  start: number,
  end: number,
): boolean {
  const n = win.ts.length;
  const first = win.hasMoreBefore
    ? (win.ts[0] ?? Number.POSITIVE_INFINITY)
    : Number.NEGATIVE_INFINITY;
  const last = win.hasMoreAfter
    ? (win.ts[n - 1] ?? Number.NEGATIVE_INFINITY)
    : Number.POSITIVE_INFINITY;
  return start <= last && end >= first;
}

/**
 * Whether the window's edge is still at `at`, the ts an edge page was read against
 * (`before=at` for "older", `after=at` for "newer"). A merge at the other edge can trim this
 * one while the read is in flight; the page then no longer borders the window, and merging
 * it would leave a hole.
 */
export function bordersEdge(
  win: BarWindow,
  edge: "older" | "newer",
  at: number,
): boolean {
  const n = win.ts.length;
  return (edge === "older" ? win.ts[0] : win.ts[n - 1]) === at;
}

/**
 * The page's bars inside the window's current span. An edge with more bars past it bounds
 * the span there; an edge at the dataset's start or end does not.
 */
export function clipToWindow(win: BarWindow, page: BarsPage): BarsPage {
  const n = win.ts.length;
  const lo = win.hasMoreBefore ? lowerBound(page.ts, win.ts[0] ?? 0) : 0;
  const hi = win.hasMoreAfter
    ? upperBound(page.ts, win.ts[n - 1] ?? 0)
    : page.ts.length;
  if (lo === 0 && hi === page.ts.length) return page;
  const to = Math.max(lo, hi);
  return {
    ts: page.ts.subarray(lo, to),
    tsDisplay: page.tsDisplay.subarray(lo, to),
    open: page.open.subarray(lo, to),
    high: page.high.subarray(lo, to),
    low: page.low.subarray(lo, to),
    close: page.close.subarray(lo, to),
    volume: page.volume.subarray(lo, to),
    flags: page.flags.subarray(lo, to),
    session: page.session.subarray(lo, to),
    meta: page.meta,
  };
}

/**
 * Whether the window holds `ts`: between its first and last bar, or past an edge that is
 * the dataset's own start or end (nothing lies beyond it to read).
 */
export function holdsTs(win: BarWindow, ts: number): boolean {
  const n = win.ts.length;
  if (n === 0) return false;
  return (
    (ts >= (win.ts[0] ?? 0) || !win.hasMoreBefore) &&
    (ts <= (win.ts[n - 1] ?? 0) || !win.hasMoreAfter)
  );
}

const MINUTE_MS = 60_000;
const DAY_MS = 86_400_000;

/** The least time between two opens of a timeframe (a month is at least 28 days). */
const MIN_STEP_MS: Readonly<Record<Timeframe, number>> = {
  "1m": MINUTE_MS,
  "5m": 5 * MINUTE_MS,
  "15m": 15 * MINUTE_MS,
  "30m": 30 * MINUTE_MS,
  "1h": 60 * MINUTE_MS,
  "4h": 240 * MINUTE_MS,
  "1D": DAY_MS,
  "1W": 7 * DAY_MS,
  "1M": 28 * DAY_MS,
};

/**
 * A `start`/`end` read that centres on `ts`. At most half of `limit` opens fit between
 * `start` and `ts`, so the bar is always among the read's first `limit` bars (the engine
 * returns a window's first `limit`); `end` is far enough that the limit, not the span, ends
 * the read, which fills the rest with bars after it. Sessions with gaps (nights, weekends)
 * put fewer bars before the bar; scrolling back loads more as usual.
 */
export function aroundSpan(
  ts: number,
  tf: Timeframe,
  limit: number,
): { start: number; end: number } {
  const step = MIN_STEP_MS[tf];
  const half = Math.floor(limit / 2);
  return { start: ts - half * step, end: ts + limit * step * 8 };
}
