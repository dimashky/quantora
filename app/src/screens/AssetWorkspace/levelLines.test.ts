import { LineStyle } from "lightweight-charts";
import { describe, expect, it } from "vitest";

import { MAX_LEVEL_LINES, levelLineOptions, levelTitle } from "./levelLines";

const level = (
  price: number,
  touches: number,
  side: "support" | "resistance" | "at",
) => ({
  price,
  touches,
  side,
  band_low: price,
  band_high: price,
  first_ts: 0,
  last_ts: 0,
  tests: 0,
  held: 0,
  broke: 0,
});

const tokens = { rise: "#rise", fall: "#fall", mist: "#mist" };
const DASHED = LineStyle.Dashed;
const SOLID = LineStyle.Solid;

describe("level lines", () => {
  it("level_title_names_side_price_and_touches", () => {
    expect(levelTitle(level(118.2, 4, "support"), 2)).toBe(
      "support 118.20 · 4 touches",
    );
    expect(levelTitle(level(1234.5, 1, "resistance"), 1)).toBe(
      "resistance 1,234.5 · 1 touch",
    );
    expect(levelTitle(level(10, 2, "at"), 0)).toBe("at 10 · 2 touches");
  });

  it("level lines dashed for resistance", () => {
    const opts = (side: "support" | "resistance" | "at") =>
      levelLineOptions(level(100, 2, side), tokens, 2, DASHED, SOLID);
    expect(opts("resistance")).toMatchObject({
      lineStyle: DASHED,
      color: "#fall",
      price: 100,
    });
    expect(opts("support")).toMatchObject({ lineStyle: SOLID, color: "#rise" });
    expect(opts("at")).toMatchObject({ lineStyle: SOLID, color: "#mist" });
    // The title carries the side in words, so colour and dash are not the only cues.
    expect(opts("support").title).toBe("support 100.00 · 2 touches");
  });

  it("is_capped_at_twelve", () => {
    expect(MAX_LEVEL_LINES).toBe(12);
  });
});
