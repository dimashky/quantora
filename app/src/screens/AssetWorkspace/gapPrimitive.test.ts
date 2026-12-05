import { describe, expect, it } from "vitest";

import {
  FLAG_GAP,
  FLAG_MISSING_VOLUME,
  FLAG_OHLC_INVALID,
  FLAG_OUTLIER,
  FLAG_REVISED,
  FLAG_ZERO_VOLUME,
} from "../../engine/bars.decode";
import { flaggedPoints, flaggedRanges } from "./gapPrimitive";

const HOUR = 3_600_000;
const tsOf = (n: number) =>
  Float64Array.from({ length: n }, (_, i) => 1_700_000_000_000 + i * HOUR);

describe("flaggedRanges", () => {
  it("flaggedRanges merges consecutive flagged bars", () => {
    const flags = Uint8Array.from([
      0,
      FLAG_GAP,
      FLAG_GAP,
      0,
      FLAG_MISSING_VOLUME,
      FLAG_MISSING_VOLUME | FLAG_GAP,
      FLAG_MISSING_VOLUME,
      0,
      FLAG_GAP | FLAG_OUTLIER,
    ]);
    expect(flaggedRanges(tsOf(flags.length), flags)).toEqual([
      { fromIdx: 1, toIdx: 2, kind: "gap" },
      { fromIdx: 4, toIdx: 6, kind: "missing_volume" },
      { fromIdx: 5, toIdx: 5, kind: "gap" },
      { fromIdx: 8, toIdx: 8, kind: "gap" },
    ]);
  });

  it("ignores bars with only point flags, and handles empty input", () => {
    const flags = Uint8Array.from([
      FLAG_OUTLIER,
      FLAG_REVISED,
      FLAG_OHLC_INVALID,
      FLAG_ZERO_VOLUME,
    ]);
    expect(flaggedRanges(tsOf(4), flags)).toEqual([]);
    expect(flaggedRanges(new Float64Array(0), new Uint8Array(0))).toEqual([]);
  });

  it("a range runs to the last bar", () => {
    const flags = Uint8Array.from([
      0,
      FLAG_MISSING_VOLUME,
      FLAG_MISSING_VOLUME,
    ]);
    expect(flaggedRanges(tsOf(3), flags)).toEqual([
      { fromIdx: 1, toIdx: 2, kind: "missing_volume" },
    ]);
  });

  it("refuses columns of different lengths", () => {
    expect(() => flaggedRanges(tsOf(2), new Uint8Array(3))).toThrow();
  });
});

describe("flaggedPoints", () => {
  it("lists outlier, OHLC-invalid and revised bars, one mark per bar", () => {
    const flags = Uint8Array.from([
      0,
      FLAG_OUTLIER,
      FLAG_GAP,
      FLAG_OHLC_INVALID | FLAG_REVISED,
      FLAG_REVISED,
    ]);
    expect(flaggedPoints(flags)).toEqual([
      { idx: 1, kind: "outlier" },
      { idx: 3, kind: "ohlc_invalid" },
      { idx: 4, kind: "revised" },
    ]);
  });
});
