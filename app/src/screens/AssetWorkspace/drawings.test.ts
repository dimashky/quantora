import { tokens } from "../../design/tokens";
import { describe, expect, it } from "vitest";

import {
  DRAWING_COLORS,
  type Drawing,
  displayTime,
  drawingColor,
  drawingSpecs,
} from "./drawings";

const axis = {
  ts: new Float64Array([1000, 2000, 3000]),
  tsDisplay: new Float64Array([11_000, 12_000, 13_000]),
};

function d(
  shape: Drawing["shape"],
  pts: [number, number][],
  label = "L",
): Drawing {
  return {
    id: `${shape}-${String(pts.length)}`,
    instrument_id: 1,
    tf: "1D",
    shape,
    points: pts.map(([ts, price]) => ({ ts, price })),
    label,
    created_by: "ai",
    evidence_ids: [],
  };
}

describe("displayTime", () => {
  it("places a time on its bar, continues past the last bar, and refuses before the first", () => {
    expect(displayTime(2000, axis)).toBe(12);
    expect(displayTime(2500, axis)).toBe(13); // the next bar at or after it
    expect(displayTime(3500, axis)).toBe(13.5); // 500 ms past the last bar
    expect(displayTime(500, axis)).toBeNull();
    expect(
      displayTime(1, {
        ts: new Float64Array(0),
        tsDisplay: new Float64Array(0),
      }),
    ).toBeNull();
  });
});

describe("drawingSpecs", () => {
  it("names every drawing as the assistant's and keeps what can be placed", () => {
    const specs = drawingSpecs(
      [
        d("hline", [[9999, 50]]),
        d("trend", [
          [1000, 1],
          [3000, 3],
        ]),
        d("trend", [
          [100, 1],
          [3000, 3],
        ]), // one end before the data: left out
        d("zone", [
          [1000, 1],
          [2000, 2],
        ]),
        d("marker", [[2000, 7]]),
      ],
      axis,
    );
    expect(specs.map((s) => s.shape)).toEqual([
      "hline",
      "trend",
      "zone",
      "marker",
    ]);
    expect(specs.every((s) => s.title.startsWith("AI · "))).toBe(true);
    expect(specs[0]?.points).toEqual([{ time: 0, price: 50 }]);
    expect(specs[1]?.points.map((p) => p.time)).toEqual([11, 13]);
  });
});

describe("drawing colours", () => {
  const theme = tokens.dark;
  it("maps each name to a theme colour, and an unknown or missing one to amber", () => {
    expect(drawingColor("green", theme)).toBe(theme.rise);
    expect(drawingColor("red", theme)).toBe(theme.fall);
    expect(drawingColor("purple", theme)).toBe(theme.series6);
    expect(drawingColor("gray", theme)).toBe(theme.mist);
    expect(drawingColor(undefined, theme)).toBe(theme.amber);
    expect(drawingColor("#ff0000", theme)).toBe(theme.amber);
  });
  it("differs between the palette names", () => {
    const all = Object.keys(DRAWING_COLORS).map((n) => drawingColor(n, theme));
    expect(new Set(all).size).toBe(all.length);
  });
});
