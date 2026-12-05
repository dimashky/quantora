import { afterEach, describe, expect, it } from "vitest";

import { shiftToZone, zoneFor, formatUtc, formatInZone } from "../shared/time";

const HOUR = 3_600_000;

function hourly(start: number, n: number): Float64Array {
  return Float64Array.from({ length: n }, (_, i) => start + i * HOUR);
}

describe("display timezone shift", () => {
  it("exchange zone for equity is America/New_York and shifts by -5h in January, -4h in July", () => {
    expect(zoneFor("exchange", "equity")).toBe("America/New_York");
    expect(zoneFor("exchange", "etf")).toBe("America/New_York");
    expect(zoneFor("exchange", "crypto")).toBe("UTC");
    const zone = zoneFor("exchange", "equity");
    const jan = Date.UTC(2026, 0, 15, 14, 30);
    const jul = Date.UTC(2026, 6, 15, 14, 30);
    const out = shiftToZone(Float64Array.of(jan, jul), zone);
    expect(out[0]).toBe(jan - 5 * HOUR);
    expect(out[1]).toBe(jul - 4 * HOUR);
  });

  it("DST transition day 2026-03-08 shifts bars before 07:00 UTC by -5h and after by -4h", () => {
    const start = Date.UTC(2026, 2, 8, 0);
    const ts = hourly(start, 24);
    const out = shiftToZone(ts, "America/New_York");
    for (let i = 0; i < 24; i++) {
      const expected = i < 7 ? -5 * HOUR : -4 * HOUR;
      expect((out[i] ?? 0) - (ts[i] ?? 0)).toBe(expected);
    }
  });

  it("utc leaves ts unchanged", () => {
    expect(zoneFor("utc", "equity")).toBe("UTC");
    const ts = hourly(Date.UTC(2026, 2, 8), 30);
    expect(Array.from(shiftToZone(ts, "UTC"))).toEqual(Array.from(ts));
  });

  it("local resolves to the system zone", () => {
    expect(zoneFor("local", "crypto")).toBe(
      new Intl.DateTimeFormat().resolvedOptions().timeZone,
    );
  });

  it("formats the real UTC time and a zoned time", () => {
    const ms = Date.UTC(2026, 11, 4, 14, 0);
    expect(formatUtc(ms)).toBe("4 Dec 2026, 14:00 UTC");
    expect(formatInZone(ms, "America/New_York")).toBe("4 Dec 2026, 09:00 EST");
  });

  it("decode+shift of 20k 1h bars takes < 50 ms", () => {
    const ts = hourly(Date.UTC(2024, 0, 1), 20_000);
    shiftToZone(ts.slice(0, 500), "America/New_York"); // warm the Intl formatter
    const runs: number[] = [];
    for (let r = 0; r < 5; r++) {
      const t0 = performance.now();
      const out = shiftToZone(ts, "America/New_York");
      runs.push(performance.now() - t0);
      expect(out.length).toBe(20_000);
    }
    runs.sort((a, b) => a - b);
    expect(runs[2]).toBeLessThan(50);
  });

  const strictlyIncreasing = (a: Float64Array) =>
    a.every((v, i) => i === 0 || v > (a[i - 1] ?? 0));

  it("fall-back 2026-11-01 New York: 1h bars strictly increase, then resume ts - 5h", () => {
    const ts = hourly(Date.UTC(2026, 10, 1, 0), 24);
    const out = shiftToZone(ts, "America/New_York");
    expect(strictlyIncreasing(out)).toBe(true);
    const seven = Date.UTC(2026, 10, 1, 7);
    ts.forEach((t, i) => {
      if (t >= seven) expect((out[i] ?? 0) - t).toBe(-5 * HOUR);
    });
  });

  it("fall-back 2026-11-01 New York: 1m bars compress the repeat, then resume ts - 5h", () => {
    const start = Date.UTC(2026, 10, 1, 5, 0);
    const ts = Float64Array.from({ length: 240 }, (_, i) => start + i * 60_000);
    const out = shiftToZone(ts, "America/New_York");
    expect(strictlyIncreasing(out)).toBe(true);
    const i0600 = 60;
    // The overlap is squeezed to one second a bar.
    expect((out[i0600 + 1] ?? 0) - (out[i0600] ?? 0)).toBe(1000);
    // The repeated hour holds 60 bars in the last 60 s before 02:00 local, so the 07:00
    // bar is one second late; from 07:01 the clock is exact.
    const sevenOne = Date.UTC(2026, 10, 1, 7, 1);
    ts.forEach((t, i) => {
      if (t >= sevenOne) expect((out[i] ?? 0) - t).toBe(-5 * HOUR);
    });
  });

  it("fall-back 2026-04-05 (local) Sydney: 30m bars strictly increase, then resume ts + 10h", () => {
    const ts = Float64Array.from(
      { length: 48 },
      (_, i) => Date.UTC(2026, 3, 4, 12) + i * 1_800_000,
    );
    const out = shiftToZone(ts, "Australia/Sydney");
    expect(strictlyIncreasing(out)).toBe(true);
    const resume = Date.UTC(2026, 3, 4, 17);
    ts.forEach((t, i) => {
      if (t < Date.UTC(2026, 3, 4, 16))
        expect((out[i] ?? 0) - t).toBe(11 * HOUR);
      if (t >= resume) expect((out[i] ?? 0) - t).toBe(10 * HOUR);
    });
  });

  it("a seeded continuation equals an unseeded run over the joined arrays", () => {
    const ts = Float64Array.from(
      { length: 240 },
      (_, i) => Date.UTC(2026, 10, 1, 5) + i * 60_000,
    );
    const whole = shiftToZone(ts, "America/New_York");
    for (const cut of [30, 60, 90, 130]) {
      const tail = shiftToZone(ts.slice(cut), "America/New_York", {
        prevShifted: whole[cut - 1] ?? 0,
      });
      expect(Array.from(tail)).toEqual(Array.from(whole.slice(cut)));
    }
  });

  it("exchange uses the instrument's own valid IANA zone, else the asset class", () => {
    expect(zoneFor("exchange", "equity", "Europe/London")).toBe(
      "Europe/London",
    );
    expect(zoneFor("exchange", "equity", "Not/AZone")).toBe("America/New_York");
    expect(zoneFor("exchange", "crypto", "")).toBe("UTC");
    expect(zoneFor("utc", "equity", "Europe/London")).toBe("UTC");
  });
});

describe("period bars keep their session date in every display zone", () => {
  const DATE = new Intl.DateTimeFormat("en-GB", {
    day: "numeric",
    month: "short",
    year: "numeric",
    timeZone: "UTC",
  });
  const saved = process.env.TZ;
  afterEach(() => {
    if (saved === undefined) delete process.env.TZ;
    else process.env.TZ = saved;
  });

  // Equity daily bars are keyed to 00:00 New York; crypto to 00:00 UTC.
  const SPY_4_DEC = Date.UTC(2026, 11, 4, 5); // 00:00 EST
  const SPY_JUL = Date.UTC(2026, 6, 1, 4); // 00:00 EDT, a monthly bar
  const BTC_4_DEC = Date.UTC(2026, 11, 4);
  const BTC_DEC = Date.UTC(2026, 11, 1); // a monthly bar

  for (const local of ["America/Los_Angeles", "Asia/Tokyo"]) {
    for (const tz of ["local", "exchange", "utc"] as const) {
      it(`${tz} display in ${local}: equity and crypto 1D/1M keep their date`, () => {
        process.env.TZ = local;
        const cases: [string, string, number, string][] = [
          ["equity", "1D", SPY_4_DEC, "4 Dec 2026"],
          ["etf", "1M", SPY_JUL, "1 Jul 2026"],
          ["crypto", "1D", BTC_4_DEC, "4 Dec 2026"],
          ["crypto", "1M", BTC_DEC, "1 Dec 2026"],
        ];
        for (const [cls, tf, ts, date] of cases) {
          const zone = zoneFor(tz, cls, null, tf);
          const shown = shiftToZone(Float64Array.of(ts, ts + 86_400_000), zone);
          expect(DATE.format(shown[0] ?? 0)).toBe(date);
          expect((shown[1] ?? 0) > (shown[0] ?? 0)).toBe(true);
        }
      });
    }

    it(`intraday bars still follow the local zone in ${local}`, () => {
      process.env.TZ = local;
      expect(zoneFor("local", "equity", null, "1h")).toBe(local);
      expect(zoneFor("local", "crypto", null, "1m")).toBe(local);
    });
  }

  it("1W keys like 1D; the instrument's own zone does not move period bars", () => {
    expect(zoneFor("exchange", "equity", "Europe/London", "1W")).toBe(
      "America/New_York",
    );
    expect(zoneFor("local", "crypto", "Asia/Tokyo", "1W")).toBe("UTC");
  });
});
