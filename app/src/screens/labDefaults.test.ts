import { describe, expect, it } from "vitest";

import { COPY } from "./forecastCopy";
import {
  LAB_DEFAULTS,
  type CapModel,
  horizonReading,
  stricterCap,
} from "./labDefaults";
import { summaryLines } from "./summaryLines";

const FORBIDDEN =
  /\b(buy|sell|target|signal|recommend|guarantee|will|going to)\b/i;

const KRONOS: CapModel = {
  id: "kronos-base",
  name: "Kronos-base",
  max_context: 512,
  max_horizon: 120,
  uses_volume: true,
  outputs: "sample_paths",
};

const CHRONOS: CapModel = {
  id: "chronos-bolt-small",
  name: "Chronos-Bolt small",
  max_context: 2048,
  max_horizon: 64,
  uses_volume: false,
  outputs: "quantiles",
};

describe("lab defaults", () => {
  it("follows the timeframe table", () => {
    expect(LAB_DEFAULTS["1m"]).toEqual({ context: 256, horizon: 12 });
    expect(LAB_DEFAULTS["5m"]).toEqual({ context: 256, horizon: 12 });
    expect(LAB_DEFAULTS["15m"]).toEqual({ context: 256, horizon: 12 });
    expect(LAB_DEFAULTS["30m"]).toEqual({ context: 256, horizon: 12 });
    expect(LAB_DEFAULTS["1h"]).toEqual({ context: 512, horizon: 24 });
    expect(LAB_DEFAULTS["4h"]).toEqual({ context: 512, horizon: 24 });
    expect(LAB_DEFAULTS["1D"]).toEqual({ context: 256, horizon: 20 });
    expect(LAB_DEFAULTS["1W"]).toEqual({ context: 400, horizon: 12 });
    expect(LAB_DEFAULTS["1M"]).toEqual({ context: 400, horizon: 12 });
  });

  it("reads a horizon in bars and in clock time", () => {
    expect(horizonReading("1m", 12)).toBe(
      "12 bars. On a market that trades all day, that is 12 minutes.",
    );
    expect(horizonReading("1h", 24)).toBe(
      "24 bars. On a market that trades all day, that is 1 day.",
    );
    expect(FORBIDDEN.test(horizonReading("1D", 20))).toBe(false);
  });

  it("names the stricter model", () => {
    expect(stricterCap([KRONOS, CHRONOS])).toEqual({
      context: 512,
      horizon: 64,
      contextModel: "Kronos-base",
      horizonModel: "Chronos-Bolt small",
    });
  });
});

describe("summary lines", () => {
  it("keeps the 0.5 quantile even when it is not the median of the rows", () => {
    const lines = summaryLines({
      distribution: "quantiles",
      channels: ["close"],
      values: [[[5]], [[0]], [[6]]],
      quantileLevels: [0.1, 0.5, 0.9],
    });
    expect(lines.map((line) => line.label)).toEqual([
      "0.1 close",
      "0.5 close",
      "0.9 close",
    ]);
    expect(lines.map((line) => line.values)).toEqual([[5], [0], [6]]);
  });

  it("draws a sample-path band from the lowest, median and highest close", () => {
    const lines = summaryLines({
      distribution: "sample_paths",
      channels: ["close"],
      values: [[[1]], [[9]], [[5]]],
      quantileLevels: null,
    });
    expect(lines.map((line) => [line.label, line.values[0]])).toEqual([
      ["Median close", 5],
      ["Lowest close", 1],
      ["Highest close", 9],
    ]);
  });
});

describe("forecast copy", () => {
  it("has none of the forbidden words", () => {
    const texts = JSON.stringify(COPY);
    expect(FORBIDDEN.exec(texts)).toBeNull();
  });
});
