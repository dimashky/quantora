import { describe, expect, it } from "vitest";

import {
  MAX_PATTERN_LINES,
  type Detection,
  lineSeriesData,
  patternLabel,
  patternLines,
  KIND_NAMES,
  PATTERN_GROUPS,
  PATTERN_KINDS,
} from "./patternLines";

const HOUR = 3_600_000;
const T0 = Date.UTC(2026, 10, 1);
const tokens = { rise: "#rise", fall: "#fall", mist: "#mist" };

const pt = (bar: number, price: number, role: string) => ({
  ts: T0 + bar * HOUR,
  price,
  role,
});

function doubleTop(over: Partial<Detection> = {}): Detection {
  return {
    id: "double_top:10",
    kind: "double_top",
    start_ts: T0 + 10 * HOUR,
    end_ts: T0 + 40 * HOUR,
    confirmed_ts: T0 + 50 * HOUR,
    status: "confirmed",
    direction: "down",
    points: [
      pt(10, 110, "first_top"),
      pt(25, 100, "dip"),
      pt(40, 110.2, "second_top"),
    ],
    neckline: {
      ts0: T0 + 10 * HOUR,
      price0: 100,
      ts1: T0 + 40 * HOUR,
      price1: 100,
    },
    outcome: "followed",
    favourable_atr: 2,
    adverse_atr: 0.5,
    detail: {},
    broke_other_way: false,
    ...over,
  };
}

function channel(): Detection {
  return {
    id: "channel:80",
    kind: "channel",
    start_ts: T0 + 20 * HOUR,
    end_ts: T0 + 80 * HOUR,
    confirmed_ts: null,
    status: "unconfirmed",
    direction: "either",
    points: [
      pt(20, 120, "upper_start"),
      pt(80, 140, "upper_end"),
      pt(20, 100, "lower_start"),
      pt(80, 120, "lower_end"),
      pt(20, 110, "middle_start"),
      pt(80, 130, "middle_end"),
    ],
    neckline: null,
    outcome: null,
    favourable_atr: null,
    adverse_atr: null,
    detail: { n: 61, r2: 0.7, slope_atr_per_bar: 0.2 },
    broke_other_way: false,
  };
}

describe("pattern groups", () => {
  it("every kind is in exactly one group", () => {
    const grouped = PATTERN_GROUPS.flatMap((g) => g.kinds);
    expect([...grouped].sort()).toEqual([...PATTERN_KINDS].sort());
    expect(new Set(grouped).size).toBe(grouped.length);
    expect(PATTERN_KINDS).toHaveLength(Object.keys(KIND_NAMES).length);
    expect(PATTERN_GROUPS.map((g) => g.label)).toEqual([
      "Reversal patterns",
      "Triangles and wedges",
      "Flags and pennants",
      "Ranges and channels",
    ]);
  });
});

describe("patternLines", () => {
  it("patternLines polylines per detection", () => {
    const lines = patternLines([doubleTop()], tokens);
    // The outline through the three defining points, then the neckline segment.
    expect(lines.map((l) => l.part)).toEqual(["outline", "neckline"]);
    expect(lines[0]?.points).toEqual([
      { ts: T0 + 10 * HOUR, price: 110 },
      { ts: T0 + 25 * HOUR, price: 100 },
      { ts: T0 + 40 * HOUR, price: 110.2 },
    ]);
    expect(lines[1]?.points).toEqual([
      { ts: T0 + 10 * HOUR, price: 100 },
      { ts: T0 + 40 * HOUR, price: 100 },
    ]);
    // Down is the fall token; the label (on the outline only) says what it is.
    expect(lines.map((l) => l.color)).toEqual(["#fall", "#fall"]);
    expect(lines.map((l) => l.label)).toEqual(["double top", null]);
  });

  it("patternLines splits a range or channel into its parallel edges", () => {
    const lines = patternLines([channel()], tokens);
    expect(lines.map((l) => l.part)).toEqual(["upper", "lower", "middle"]);
    expect(lines.map((l) => l.points.map((p) => p.price))).toEqual([
      [120, 140],
      [100, 120],
      [110, 130],
    ]);
    // Either side is the neutral token; the label sits on one edge only.
    expect(lines.every((l) => l.color === "#mist")).toBe(true);
    expect(lines.map((l) => l.label)).toEqual([
      "channel, unconfirmed",
      null,
      null,
    ]);
  });

  it("patternLines draws a flag as its two edges plus the pole, labelled once", () => {
    const flag: Detection = {
      ...channel(),
      id: "flag:20",
      kind: "flag",
      status: "confirmed",
      direction: "up",
      points: [
        pt(20, 120, "upper_start"),
        pt(45, 112, "upper_end"),
        pt(20, 108, "lower_start"),
        pt(45, 100, "lower_end"),
        pt(8, 70, "pole_start"),
        pt(20, 112, "pole_end"),
      ],
      detail: { n: 25, pole_atr: 7 },
    };
    const lines = patternLines([flag], tokens);
    expect(lines.map((l) => l.part)).toEqual(["upper", "lower", "pole"]);
    expect(lines.map((l) => l.label)).toEqual(["flag", null, null]);
    expect(lines.every((l) => l.color === "#rise" && !l.dashed)).toBe(true);
    expect(lines[2]?.points.map((p) => p.price)).toEqual([70, 112]);
  });

  it("patternLabel names the triangles and wedges in plain words", () => {
    expect(
      patternLabel({ kind: "ascending_triangle", status: "confirmed" }),
    ).toBe("ascending triangle");
    expect(patternLabel({ kind: "rising_wedge", status: "unconfirmed" })).toBe(
      "rising wedge, unconfirmed",
    );
  });

  it("patternLines draws wedges in the quiet colour whatever side the rule watches", () => {
    for (const [kind, direction] of [
      ["rising_wedge", "down"],
      ["falling_wedge", "up"],
    ] as const) {
      const lines = patternLines(
        [{ ...channel(), id: `${kind}:1`, kind, direction }],
        tokens,
      );
      expect(lines.length).toBeGreaterThan(0);
      expect(lines.every((l) => l.color === "#mist")).toBe(true);
    }
    // a triangle still takes the colour of the side its rule watches
    const tri = patternLines(
      [
        {
          ...channel(),
          id: "ascending_triangle:1",
          kind: "ascending_triangle",
          direction: "up",
        },
      ],
      tokens,
    );
    expect(tri.every((l) => l.color === "#rise")).toBe(true);
  });

  it("patternLines colours up with the rise token", () => {
    const [outline] = patternLines(
      [doubleTop({ kind: "double_bottom", direction: "up" })],
      tokens,
    );
    expect(outline?.color).toBe("#rise");
    expect(outline?.label).toBe("double bottom");
  });

  it("patternLines dashed when unconfirmed", () => {
    const solid = patternLines([doubleTop()], tokens);
    expect(solid.map((l) => l.dashed)).toEqual([false, false]);
    for (const status of ["unconfirmed", "pending"] as const) {
      const lines = patternLines([doubleTop({ status })], tokens);
      expect(lines.map((l) => l.dashed)).toEqual([true, true]);
      // Colour and dash are not the only cue: the label says it in words.
      expect(lines[0]?.label).toBe(`double top, ${status}`);
    }
  });

  it("patternLines caps at 40", () => {
    expect(MAX_PATTERN_LINES).toBe(40);
    const many = Array.from({ length: 45 }, (_, i) =>
      doubleTop({ id: `double_top:${String(i)}` }),
    );
    const lines = patternLines(many, tokens);
    const ids = new Set(lines.map((l) => l.detectionId));
    expect(ids.size).toBe(40);
    // The first forty (the engine returns the most recent first) are kept.
    expect(ids.has("double_top:39")).toBe(true);
    expect(ids.has("double_top:40")).toBe(false);
  });

  it("patternLines skips a detection with fewer than two points", () => {
    const one = doubleTop({
      points: [pt(10, 110, "first_top")],
      neckline: null,
    });
    expect(patternLines([one], tokens)).toEqual([]);
  });

  it("patternLines names each kind in words", () => {
    const name = (kind: Detection["kind"]) => patternLabel(doubleTop({ kind }));
    expect(name("head_shoulders")).toBe("head and shoulders");
    expect(name("inverse_head_shoulders")).toBe("inverse head and shoulders");
    expect(name("range")).toBe("range");
  });
});

describe("lineSeriesData", () => {
  const ts = Float64Array.from({ length: 5 }, (_, i) => T0 + i * HOUR);
  // The chart's own time axis is the display zone's: the points follow it.
  const shown = Float64Array.from(ts, (t) => t + 5 * HOUR);

  it("maps each point to its bar's display time in seconds", () => {
    const data = lineSeriesData(
      [
        { ts: T0 + HOUR, price: 10 },
        { ts: T0 + 3 * HOUR, price: 12 },
      ],
      ts,
      shown,
    );
    expect(data).toEqual([
      { time: (T0 + 6 * HOUR) / 1000, value: 10 },
      { time: (T0 + 8 * HOUR) / 1000, value: 12 },
    ]);
  });

  it("drops points that are not bars of the window and keeps time ascending", () => {
    const data = lineSeriesData(
      [
        { ts: T0 + 3 * HOUR, price: 12 },
        { ts: T0 + 10 * HOUR, price: 99 },
        { ts: T0 + HOUR, price: 10 },
        { ts: T0 + HOUR, price: 11 },
      ],
      ts,
      shown,
    );
    expect(data.map((d) => d.value)).toEqual([11, 12]);
  });
});
