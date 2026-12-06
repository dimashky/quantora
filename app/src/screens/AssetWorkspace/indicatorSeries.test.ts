import { describe, expect, it } from "vitest";

import {
  IndicatorMisalignedError,
  PLACEMENT,
  REFERENCE_LINES,
  belowPriceShare,
  displaceByIndex,
  displacementFor,
  paneStretch,
  seriesData,
  volumeRatioFromBelow,
} from "./indicatorSeries";

const HOUR = 3_600_000;
const T0 = Date.UTC(2026, 0, 1);

const times = (from: number, n: number) =>
  Float64Array.from({ length: n }, (_, i) => T0 + (from + i) * HOUR);

function win(from: number, n: number) {
  const ts = times(from, n);
  // A display zone shift: plotted times differ from UTC, rows still match by UTC.
  return { ts, tsDisplay: ts.map((t) => t - 5 * HOUR) };
}

const column = (values: number[]) => ({ values: Float64Array.from(values) });

describe("seriesData", () => {
  it("seriesData_aligns_by_ts_after_prepend", () => {
    // The result was computed for bars 3..12; the window now has 3 more bars in front.
    const old = { ts: times(3, 10) };
    const col = column(Array.from({ length: 10 }, (_, i) => i));
    expect(() => seriesData(win(0, 13), old, col)).toThrow(
      IndicatorMisalignedError,
    );
    // The same result against the window it was computed for lines up bar for bar.
    const data = seriesData(win(3, 10), old, col);
    expect(data).toHaveLength(10);
    expect(data[0]).toEqual({
      time: (T0 + 3 * HOUR - 5 * HOUR) / 1000,
      value: 0,
    });
    // A result with more rows on both sides aligns by ts to the window's slice.
    const wide = { ts: times(0, 20) };
    const wideCol = column(Array.from({ length: 20 }, (_, i) => i * 10));
    const inner = seriesData(win(5, 4), wide, wideCol);
    expect(inner.map((p) => p.value)).toEqual([50, 60, 70, 80]);
  });

  it("seriesData_nan_becomes_whitespace_never_zero", () => {
    const w = win(0, 4);
    const data = seriesData(w, { ts: w.ts }, column([NaN, NaN, 1.5, NaN]));
    expect(data[0]).toEqual({ time: (T0 - 5 * HOUR) / 1000 });
    expect("value" in (data[0] ?? {})).toBe(false);
    expect(data[1] && "value" in data[1]).toBe(false);
    expect(data[2]?.value).toBe(1.5);
    expect(data.some((p) => p.value === 0)).toBe(false);
  });

  it("seriesData_throws_on_length_or_ts_mismatch", () => {
    const w = win(0, 5);
    // Fewer rows than bars.
    expect(() =>
      seriesData(w, { ts: times(0, 4) }, column([1, 2, 3, 4])),
    ).toThrow(IndicatorMisalignedError);
    // The same count, a shifted bar in the middle.
    const shifted = times(0, 5);
    shifted[2] = (shifted[2] ?? 0) + 1;
    expect(() =>
      seriesData(w, { ts: shifted }, column([1, 2, 3, 4, 5])),
    ).toThrow(IndicatorMisalignedError);
    // A column whose length is not the result's.
    expect(() => seriesData(w, { ts: w.ts }, column([1, 2]))).toThrow(
      IndicatorMisalignedError,
    );
  });

  it("an empty window has no points", () => {
    expect(
      seriesData(win(0, 0), { ts: times(0, 3) }, column([1, 2, 3])),
    ).toEqual([]);
  });
});

const REFERENCE = [
  "sma",
  "ema",
  "bbands",
  "vwap",
  "rsi",
  "macd",
  "atr",
  "obv",
  "relvol",
  "adx",
  "supertrend",
  "ichimoku",
  "stochrsi",
  "stoch",
  "roc",
  "cci",
  "willr",
  "keltner",
  "hv",
  "mfi",
  "ad",
  "cmf",
];
const SUBS = [
  "rsi",
  "macd",
  "atr",
  "obv",
  "relvol",
  "adx",
  "stochrsi",
  "stoch",
  "roc",
  "cci",
  "willr",
  "hv",
  "mfi",
  "ad",
  "cmf",
];

describe("PLACEMENT", () => {
  it("placement_covers_all_registry_ids", () => {
    expect(REFERENCE).toHaveLength(22);
    expect(Object.keys(PLACEMENT).sort()).toEqual([...REFERENCE].sort());
    for (const id of [
      "sma",
      "ema",
      "bbands",
      "vwap",
      "supertrend",
      "ichimoku",
      "keltner",
    ])
      expect(PLACEMENT[id]?.kind).toBe("overlay");
    for (const id of SUBS) expect(PLACEMENT[id]?.kind).toBe("sub");
    const names = (id: string) => PLACEMENT[id]?.outputs.map((o) => o.name);
    expect(names("bbands")).toEqual(["mid", "upper", "lower"]);
    expect(names("keltner")).toEqual(["mid", "upper", "lower"]);
    expect(PLACEMENT.macd?.outputs.map((o) => o.style)).toEqual([
      "line",
      "line",
      "histogram",
    ]);
    expect(names("adx")).toEqual(["adx", "plus_di", "minus_di"]);
    expect(names("stoch")).toEqual(["k", "d"]);
    expect(names("stochrsi")).toEqual(["k", "d"]);
    expect(names("ichimoku")).toEqual([
      "tenkan",
      "kijun",
      "senkou_a",
      "senkou_b",
      "chikou",
    ]);
    // Flags and direction are not drawn here.
    expect(names("obv")).toEqual(["value"]);
    expect(names("ad")).toEqual(["value"]);
    // Supertrend's one value column is drawn as an up part and a down part.
    expect(names("supertrend")).toEqual(["value", "value"]);
    expect(PLACEMENT.supertrend?.outputs.map((o) => o.side)).toEqual([
      "up",
      "down",
    ]);
  });

  it("reference_lines_cover_the_bounded_oscillators", () => {
    const values = (id: string) => REFERENCE_LINES[id]?.map((l) => l.value);
    expect(values("rsi")).toEqual([30, 70]);
    expect(values("relvol")).toEqual([1]);
    for (const id of ["stoch", "stochrsi", "mfi"])
      expect(values(id)).toEqual([20, 80]);
    expect(values("willr")).toEqual([-20, -80]);
    expect(values("adx")).toEqual([25]);
    expect(values("cci")).toEqual([-100, 100]);
    expect(values("roc")).toEqual([0]);
    for (const id of Object.keys(REFERENCE_LINES))
      expect(PLACEMENT[id]?.kind).toBe("sub");
  });
});

describe("pane shares", () => {
  it("without sub-panes the price and volume split is the volume ratio", () => {
    expect(paneStretch(0.3, 0)).toEqual([0.7, 0.3]);
    expect(belowPriceShare(0.3, 0)).toBeCloseTo(0.3, 12);
    expect(volumeRatioFromBelow(0.3, 0)).toBe(0.3);
  });

  it("each sub-pane takes 0.18 and the price pane the rest", () => {
    const s = paneStretch(0.22, 2);
    expect(s).toHaveLength(4);
    expect(s[1]).toBe(0.22);
    expect(s[2]).toBeCloseTo(0.18, 12);
    expect(s[3]).toBeCloseTo(0.18, 12);
    expect(s[0]).toBeCloseTo(1 - 0.22 - 0.36, 12);
    expect(volumeRatioFromBelow(belowPriceShare(0.22, 2), 2)).toBeCloseTo(
      0.22,
      12,
    );
  });

  it("the price pane keeps at least 0.3 and the rest shrink together", () => {
    const s = paneStretch(0.4, 4);
    expect(s[0]).toBeCloseTo(0.3, 12);
    expect(s.reduce((a, b) => a + b, 0)).toBeCloseTo(1, 12);
    expect(s[1]).toBeGreaterThan(s[2] ?? 1);
  });
});

describe("displaceByIndex", () => {
  const v = Float64Array.from([1, 2, 3, 4, 5]);

  it("displaceByIndex_forward_drops_points_past_the_last_bar", () => {
    const out = displaceByIndex(v, 2);
    expect(out).toHaveLength(5);
    expect(Array.from(out.slice(2))).toEqual([1, 2, 3]);
    expect(Number.isNaN(out[0])).toBe(true);
    expect(Number.isNaN(out[1])).toBe(true);
    // 4 and 5 would land on bars 5 and 6: no bars are invented for them.
    expect(Array.from(out)).not.toContain(4);
    expect(Array.from(out)).not.toContain(5);
    expect(Array.from(displaceByIndex(v, 0))).toEqual([1, 2, 3, 4, 5]);
    expect(Array.from(displaceByIndex(v, 9)).every(Number.isNaN)).toBe(true);
  });

  it("displaceByIndex_back_drops_before_first_bar", () => {
    const out = displaceByIndex(v, -2);
    expect(Array.from(out.slice(0, 3))).toEqual([3, 4, 5]);
    expect(Number.isNaN(out[3])).toBe(true);
    expect(Number.isNaN(out[4])).toBe(true);
    expect(Array.from(displaceByIndex(v, -9)).every(Number.isNaN)).toBe(true);
  });
});

describe("displacementFor", () => {
  it("is the kijun period forward for the spans, back for the chikou, none else", () => {
    const p = { tenkan: 9, kijun: 10, senkou_b: 52 };
    expect(displacementFor("ichimoku", "senkou_a", p)).toBe(10);
    expect(displacementFor("ichimoku", "senkou_b", p)).toBe(10);
    expect(displacementFor("ichimoku", "chikou", p)).toBe(-10);
    expect(displacementFor("ichimoku", "tenkan", p)).toBe(0);
    expect(displacementFor("ichimoku", "kijun", p)).toBe(0);
    expect(displacementFor("sma", "value", { n: 5 })).toBe(0);
    expect(displacementFor("ichimoku", "senkou_a", {}, 26)).toBe(26);
  });
});
