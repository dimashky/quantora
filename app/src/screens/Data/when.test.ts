import { describe, expect, it } from "vitest";

import { formatBarIn, formatSpan, zonesFor } from "./when";

describe("daily bars are named by their session date", () => {
  it("equity daily bars are keyed to 00:00 New York: the NY date, in any zone", () => {
    // 00:00 EST (winter) and 00:00 EDT (summer) of the session date.
    const winter = Date.UTC(2026, 0, 5, 5);
    const summer = Date.UTC(2026, 6, 6, 4);
    for (const zone of ["America/New_York", "UTC", "Asia/Tokyo"]) {
      expect(formatBarIn(winter, "1D", zone)).toBe("5 Jan 2026");
      expect(formatBarIn(summer, "1D", zone)).toBe("6 Jul 2026");
    }
  });

  it("crypto daily bars are keyed to 00:00 UTC: the UTC date, in any zone", () => {
    const day = Date.UTC(2026, 0, 5);
    for (const zone of ["UTC", "America/New_York", "America/Los_Angeles"])
      expect(formatBarIn(day, "1D", zone)).toBe("5 Jan 2026");
    expect(
      formatSpan(day, Date.UTC(2026, 0, 9), "1W", "America/New_York"),
    ).toBe("5 Jan 2026 – 9 Jan 2026");
  });

  it("intraday bars are moments in the display zone", () => {
    expect(
      formatBarIn(Date.UTC(2026, 0, 5, 14, 30), "1m", "America/New_York"),
    ).toBe("5 Jan 2026, 09:30 EST");
  });
});

describe("zonesFor", () => {
  it("zonesFor passes the timeframe", () => {
    const zoneOf = zonesFor("utc", [
      { id: 7, asset_class: "equity", tz: "America/New_York" },
    ] as unknown as Parameters<typeof zonesFor>[1]);
    expect(zoneOf(7, "equity")).toBe("UTC"); // a moment: the display setting
    // Daily and longer bars are keyed in the instrument's own zone, whatever the setting.
    expect(zoneOf(7, "equity", "1D")).toBe("America/New_York");
  });
});
