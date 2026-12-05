import { describe, expect, it } from "vitest";

import type { BarsPage } from "../../engine/bars";
import { shiftToZone } from "../../shared/time";
import {
  type BarWindow,
  WINDOW_CAP,
  bordersEdge,
  aroundSpan,
  clipToWindow,
  holdsTs,
  mergeNewer,
  mergeOlder,
  overlapsWindow,
  replaceRange,
  requestKey,
  viewShift,
  windowFromPage,
} from "./window";

const HOUR = 3_600_000;
const T0 = Date.UTC(2026, 0, 1);

/** `n` hourly bars from `start`; close is `base + i` so bars can be told apart. */
function page(
  start: number,
  n: number,
  opts: {
    base?: number;
    zone?: string;
    hasMoreBefore?: boolean;
    hasMoreAfter?: boolean;
  } = {},
): BarsPage {
  const ts = Float64Array.from({ length: n }, (_, i) => start + i * HOUR);
  const base = opts.base ?? 0;
  const f = (k: number) =>
    Float64Array.from({ length: n }, (_, i) => base + i + k);
  return {
    ts,
    tsDisplay: shiftToZone(ts, opts.zone ?? "UTC"),
    open: f(0),
    high: f(2),
    low: f(-2),
    close: f(1),
    volume: f(50),
    flags: new Uint8Array(n),
    session: new Uint8Array(n),
    meta: {
      source: "binance",
      volumeScope: "single_venue",
      evidenceKind: "observed",
      adjust: "split",
      hasMoreBefore: opts.hasMoreBefore ?? false,
      hasMoreAfter: opts.hasMoreAfter ?? false,
    },
  };
}

function win(p: BarsPage, zone = "UTC"): BarWindow {
  return windowFromPage(p, {
    key: "2|1h|binance|all|UTC",
    instrumentId: 2,
    tf: "1h",
    source: "binance",
    zone,
  });
}

function strictlyIncreasing(a: Float64Array): boolean {
  for (let i = 1; i < a.length; i++)
    if ((a[i] ?? 0) <= (a[i - 1] ?? 0)) return false;
  return true;
}

describe("bar window", () => {
  it("mergeOlder prepends and reports count", () => {
    const w = win(page(T0 + 100 * HOUR, 100, { hasMoreBefore: true }));
    const older = page(T0, 100, { base: 1000, hasMoreBefore: true });
    const { win: out, prepended } = mergeOlder(w, older);
    expect(prepended).toBe(100);
    expect(out.ts.length).toBe(200);
    expect(out.ts[0]).toBe(T0);
    expect(out.ts[199]).toBe(T0 + 199 * HOUR);
    expect(out.c[0]).toBe(1001);
    expect(out.c[100]).toBe(1);
    expect(out.hasMoreBefore).toBe(true);
    expect(out.hasMoreAfter).toBe(false);
    expect(strictlyIncreasing(out.tsDisplay)).toBe(true);
    // Bars at or after the window's start are not taken twice.
    const overlap = page(T0 + 50 * HOUR, 60, { base: 2000 });
    const again = mergeOlder(w, overlap);
    expect(again.prepended).toBe(50);
    expect(again.win.c[50]).toBe(1);
    expect(again.win.hasMoreBefore).toBe(false);
  });

  it("mergeOlder trims newest beyond 20k", () => {
    const w = win(page(T0 + 5000 * HOUR, 18_000, { hasMoreBefore: true }));
    const older = page(T0, 5000, { base: 1e6, hasMoreBefore: true });
    const { win: out, prepended } = mergeOlder(w, older);
    expect(WINDOW_CAP).toBe(20_000);
    expect(prepended).toBe(5000);
    expect(out.ts.length).toBe(20_000);
    expect(out.ts[0]).toBe(T0);
    // The newest 3,000 bars went; the window says more exist after it.
    expect(out.ts[19_999]).toBe(T0 + 19_999 * HOUR);
    expect(out.hasMoreAfter).toBe(true);
    expect(out.tsDisplay.length).toBe(20_000);
    expect(out.o.length).toBe(20_000);
    expect(out.flags.length).toBe(20_000);
  });

  it("mergeNewer trims oldest beyond 20k", () => {
    const w = win(page(T0, 18_000, { hasMoreAfter: true }));
    const newer = page(T0 + 18_000 * HOUR, 5000, { base: 1e6 });
    const { win: out, appended } = mergeNewer(w, newer);
    expect(appended).toBe(5000);
    expect(out.ts.length).toBe(20_000);
    expect(out.ts[0]).toBe(T0 + 3000 * HOUR);
    expect(out.ts[19_999]).toBe(T0 + 22_999 * HOUR);
    expect(out.c[19_999]).toBe(1e6 + 5000);
    expect(out.hasMoreBefore).toBe(true);
    expect(out.hasMoreAfter).toBe(false);
    expect(strictlyIncreasing(out.tsDisplay)).toBe(true);
  });

  it("replaceRange swaps only overlapping bars", () => {
    const w = win(page(T0, 100));
    // Bars 40..59 revised, and 0 bars outside that range touched.
    const fresh = page(T0 + 40 * HOUR, 20, { base: 5000 });
    const out = replaceRange(w, fresh);
    expect(out.ts.length).toBe(100);
    expect(out.c[39]).toBe(40);
    expect(out.c[40]).toBe(5001);
    expect(out.c[59]).toBe(5020);
    expect(out.c[60]).toBe(61);
    expect(Array.from(out.ts)).toEqual(Array.from(w.ts));
    // A range past the end appends: the window had nothing newer.
    const tail = replaceRange(w, page(T0 + 98 * HOUR, 5, { base: 9000 }));
    expect(tail.ts.length).toBe(103);
    expect(tail.c[98]).toBe(9001);
    expect(tail.ts[102]).toBe(T0 + 102 * HOUR);
    expect(strictlyIncreasing(tail.tsDisplay)).toBe(true);
    // An empty page changes nothing.
    expect(replaceRange(w, page(T0, 0))).toBe(w);
  });

  it("mergeOlder across the NY 2026-11-01 fall-back keeps tsDisplay strictly increasing", () => {
    const zone = "America/New_York";
    // 04:00–08:00 UTC on 1 Nov 2026 holds the repeated 01:00 hour in New York. Split the
    // hourly series inside the overlap: the window starts at 06:00 UTC (01:00 EST), the
    // older page ends at 05:00 UTC (01:00 EDT).
    const split = Date.UTC(2026, 10, 1, 6);
    const w = win(page(split, 48, { zone, hasMoreBefore: true }), zone);
    const older = page(split - 48 * HOUR, 48, { zone, base: 500 });
    const { win: out } = mergeOlder(w, older);
    expect(out.ts.length).toBe(96);
    expect(strictlyIncreasing(out.tsDisplay)).toBe(true);
    // Identical to shifting the joined series from scratch.
    expect(Array.from(out.tsDisplay)).toEqual(
      Array.from(shiftToZone(out.ts, zone)),
    );
    // And a newer page continues it.
    const { win: more } = mergeNewer(
      out,
      page(split + 48 * HOUR, 24, { zone, base: 900 }),
    );
    expect(strictlyIncreasing(more.tsDisplay)).toBe(true);
    expect(Array.from(more.tsDisplay)).toEqual(
      Array.from(shiftToZone(more.ts, zone)),
    );
  });

  it("viewShift keeps the same bars in view across merges", () => {
    const w = win(page(T0 + 100 * HOUR, 100, { hasMoreBefore: true }));
    const { win: older, prepended } = mergeOlder(w, page(T0, 100));
    expect(viewShift(w, older)).toBe(prepended);
    const full = win(page(T0, WINDOW_CAP, { hasMoreAfter: true }));
    const { win: newer } = mergeNewer(full, page(T0 + WINDOW_CAP * HOUR, 300));
    expect(viewShift(full, newer)).toBe(-300);
    expect(viewShift(w, replaceRange(w, page(T0 + 120 * HOUR, 5)))).toBe(0);
  });

  it("overlap: a window that reaches the dataset's end takes anything newer", () => {
    const w = win(page(T0 + 100 * HOUR, 100, { hasMoreBefore: true }));
    expect(overlapsWindow(w, T0, T0 + 50 * HOUR)).toBe(false);
    expect(overlapsWindow(w, T0, T0 + 100 * HOUR)).toBe(true);
    expect(overlapsWindow(w, T0 + 500 * HOUR, T0 + 501 * HOUR)).toBe(true);
    const trimmed = { ...w, hasMoreAfter: true };
    expect(overlapsWindow(trimmed, T0 + 500 * HOUR, T0 + 501 * HOUR)).toBe(
      false,
    );
    const whole = { ...w, hasMoreBefore: false };
    expect(overlapsWindow(whole, T0, T0 + 50 * HOUR)).toBe(true);
  });

  it("request key names the dataset, sessions and display zone", () => {
    expect(
      requestKey(
        { instrumentId: 2, tf: "1h", source: "binance" },
        "all",
        "America/New_York",
      ),
    ).toBe("2|1h|binance|all|America/New_York");
  });
});

describe("bar window: late pages", () => {
  it("an older page read before the window's start moved is not merged", () => {
    // Both edges were read at once; the newer page merged first and trimmed the front.
    const full = win(
      page(T0, WINDOW_CAP, { hasMoreBefore: true, hasMoreAfter: true }),
    );
    const at = full.ts[0] ?? 0;
    const { win: trimmed } = mergeNewer(
      full,
      page(T0 + WINDOW_CAP * HOUR, 300),
    );
    expect(trimmed.ts[0]).toBe(T0 + 300 * HOUR);
    expect(bordersEdge(full, "older", at)).toBe(true);
    // Merging the older page now would leave bars T0..T0+299h missing.
    expect(bordersEdge(trimmed, "older", at)).toBe(false);
    const last = full.ts[full.ts.length - 1] ?? 0;
    const { win: front } = mergeOlder(
      full,
      page(T0 - 300 * HOUR, 300, { hasMoreBefore: true }),
    );
    expect(bordersEdge(full, "newer", last)).toBe(true);
    expect(bordersEdge(front, "newer", last)).toBe(false);
  });

  it("a range read is clipped to the window's current edges", () => {
    // The event was clipped to an older window; since then the front was trimmed.
    const w = {
      ...win(page(T0 + 100 * HOUR, 100)),
      hasMoreBefore: true,
      hasMoreAfter: true,
    };
    const fresh = page(T0 + 90 * HOUR, 120, { base: 5000 });
    const clipped = clipToWindow(w, fresh);
    expect(clipped.ts[0]).toBe(T0 + 100 * HOUR);
    expect(clipped.ts[clipped.ts.length - 1]).toBe(T0 + 199 * HOUR);
    expect(clipped.close[0]).toBe(5011);
    const out = replaceRange(w, clipped);
    expect(out.ts.length).toBe(100);
    expect(out.ts[0]).toBe(T0 + 100 * HOUR);
    // A window that reaches the dataset's ends takes the whole page.
    const whole = win(page(T0 + 100 * HOUR, 100));
    expect(clipToWindow(whole, fresh).ts.length).toBe(120);
  });

  it("holdsTs: inside the window, or past an edge the dataset ends at", () => {
    const mid = {
      ...win(page(T0 + 100 * HOUR, 100)),
      hasMoreBefore: true,
      hasMoreAfter: true,
    };
    expect(holdsTs(mid, T0 + 100 * HOUR)).toBe(true);
    expect(holdsTs(mid, T0 + 150 * HOUR + 1)).toBe(true);
    expect(holdsTs(mid, T0 + 199 * HOUR)).toBe(true);
    expect(holdsTs(mid, T0 + 99 * HOUR)).toBe(false);
    expect(holdsTs(mid, T0 + 200 * HOUR)).toBe(false);
    // A window that reaches the dataset's start (or end) owns what lies before (after) it.
    const latest = { ...mid, hasMoreAfter: false };
    expect(holdsTs(latest, T0 + 900 * HOUR)).toBe(true);
    const first = { ...mid, hasMoreBefore: false };
    expect(holdsTs(first, T0)).toBe(true);
    expect(holdsTs({ ...mid, ts: new Float64Array(0) }, T0)).toBe(false);
  });

  it("aroundSpan puts the bar after at most half a read of bars, so the read holds it", () => {
    const at = T0 + 7 * HOUR;
    const { start, end } = aroundSpan(at, "1h", 5000);
    // At most 2,500 hourly opens fit before the bar: it is always among the first 5,000.
    expect(start).toBe(at - 2500 * HOUR);
    // The far edge is generous: the read's limit, not the span, ends it.
    expect(end).toBeGreaterThanOrEqual(at + 2500 * HOUR);
    const daily = aroundSpan(at, "1D", 5000);
    expect(daily.start).toBe(at - 2500 * 86_400_000);
    // Months are at least 28 days: never more than half a read of them fits before.
    const monthly = aroundSpan(at, "1M", 10);
    expect(monthly.start).toBe(at - 5 * 28 * 86_400_000);
  });
});
