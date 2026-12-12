import type {
  IPrimitivePaneRenderer,
  SeriesAttachedParameter,
} from "lightweight-charts";
import { describe, expect, it, vi } from "vitest";

import { tokens } from "../../design/tokens";
import type { ManualDrawing } from "./useManualDrawings";

import {
  fibPrice,
  ManualDrawingPrimitive,
  measure,
  validAnchors,
} from "./manualDrawingPrimitive";

describe("manual drawing calculations", () => {
  it("interpolates a Fibonacci level in either drawing direction", () => {
    expect(fibPrice(100, 200, 0)).toBe(200);
    expect(fibPrice(100, 200, 0.382)).toBeCloseTo(161.8);
    expect(fibPrice(200, 100, 0.382)).toBeCloseTo(138.2);
    expect(fibPrice(200, 100, 1)).toBe(200);
  });

  it("keeps elapsed calendar time separate from bar count across a market gap", () => {
    const day = 86_400_000;
    const ts = Float64Array.of(day, 2 * day, 5 * day);
    expect(
      measure({ ts: 5 * day, price: 200 }, { ts: day, price: 150 }, { ts }),
    ).toEqual({
      delta: -50,
      percent: -25,
      elapsed: 4 * day,
      bars: 2,
    });
  });

  it("starts keyboard placement at a loaded candle when the plot center is empty", () => {
    const layer = new ManualDrawingPrimitive();
    layer.attached({
      chart: {
        paneSize: () => ({ width: 400, height: 300 }),
        timeScale: () => ({
          timeToCoordinate: (time: number) => 340 + time * 10,
          coordinateToLogical: (x: number) => Math.round((x - 340) / 10),
          logicalToCoordinate: (index: number) => 340 + index * 10,
        }),
      },
      requestUpdate: vi.fn(),
    } as unknown as SeriesAttachedParameter);
    layer.setView(
      {
        ts: Float64Array.of(1000, 2000),
        tsDisplay: Float64Array.of(1000, 2000),
      },
      [],
      null,
      tokens.dark,
    );
    expect(layer.step({ x: 200, y: 150 }, 0, 0, false)).toEqual({
      x: 350,
      y: 150,
    });
    expect(layer.step({ x: 350, y: 150 }, 1, 0, false)).toEqual({
      x: 360,
      y: 150,
    });
  });

  it("renders the saved color and updates it when the theme changes", () => {
    const layer = new ManualDrawingPrimitive();
    layer.attached({
      series: { priceToCoordinate: (price: number) => price },
      requestUpdate: vi.fn(),
    } as unknown as SeriesAttachedParameter);
    const strokes: string[] = [];
    const context = {
      strokeStyle: "",
      beginPath: vi.fn(),
      setLineDash: vi.fn(),
      moveTo: vi.fn(),
      lineTo: vi.fn(),
      stroke: () => {
        strokes.push(context.strokeStyle);
      },
    };
    const pane = { context, mediaSize: { width: 400, height: 300 } };
    const target = {
      useMediaCoordinateSpace: (paint: (space: typeof pane) => void) => {
        paint(pane);
      },
    } as unknown as Parameters<IPrimitivePaneRenderer["draw"]>[0];
    const axis = {
      ts: Float64Array.of(1000),
      tsDisplay: Float64Array.of(1000),
    };
    const items: ManualDrawing[] = [
      {
        id: "level",
        shape: "level",
        color: "purple",
        label: "",
        anchors: [{ price: 42 }],
      },
    ];
    layer.setView(axis, items, null, tokens.dark);
    layer.paneViews()[0]?.renderer().draw(target);
    layer.setView(axis, items, null, tokens.daylight);
    layer.paneViews()[0]?.renderer().draw(target);
    expect(strokes).toEqual([tokens.dark.series6, tokens.daylight.series6]);
  });

  it("targets a filled rectangle on right-click and gives a visible line priority", () => {
    const layer = new ManualDrawingPrimitive();
    layer.attached({
      chart: {
        timeScale: () => ({ timeToCoordinate: (time: number) => time * 45 }),
      },
      series: { priceToCoordinate: (price: number) => price },
      requestUpdate: vi.fn(),
    } as unknown as SeriesAttachedParameter);
    const axis = {
      ts: Float64Array.of(1000, 4000),
      tsDisplay: Float64Array.of(1000, 4000),
    };
    const items: ManualDrawing[] = [
      {
        id: "line",
        shape: "level",
        color: "cyan",
        label: "",
        anchors: [{ price: 60 }],
      },
      {
        id: "rectangle",
        shape: "rectangle",
        color: "purple",
        label: "",
        anchors: [
          { ts: 1000, price: 20 },
          { ts: 4000, price: 100 },
        ],
      },
    ];
    layer.setView(axis, items, null, tokens.dark);
    expect(layer.pick({ x: 100, y: 80 }, 400, 300, true)?.id).toBe("rectangle");
    expect(layer.pick({ x: 100, y: 60 }, 400, 300, true)?.id).toBe("line");
    expect(layer.pick({ x: 100, y: 80 }, 400, 300)).toBeNull();
  });

  it("renders a label by its drawing and moves the right-click target when the scale moves", () => {
    const layer = new ManualDrawingPrimitive();
    let offset = 0;
    layer.attached({
      series: { priceToCoordinate: (price: number) => price + offset },
      requestUpdate: vi.fn(),
    } as unknown as SeriesAttachedParameter);
    const context = {
      beginPath: vi.fn(),
      setLineDash: vi.fn(),
      moveTo: vi.fn(),
      lineTo: vi.fn(),
      stroke: vi.fn(),
      fillRect: vi.fn(),
      fillText: vi.fn<(label: string, x: number, y: number) => void>(),
      measureText: (label: string) => ({ width: label.length * 6 }),
    };
    const pane = { context, mediaSize: { width: 170, height: 100 } };
    const target = {
      useMediaCoordinateSpace: (paint: (space: typeof pane) => void) => {
        paint(pane);
      },
    } as unknown as Parameters<IPrimitivePaneRenderer["draw"]>[0];
    const axis = {
      ts: Float64Array.of(1000),
      tsDisplay: Float64Array.of(1000),
    };
    layer.setView(
      axis,
      [
        {
          id: "level",
          shape: "level",
          color: "cyan",
          label: "Retest",
          anchors: [{ price: 65 }],
        },
      ],
      null,
      tokens.dark,
    );
    layer.paneViews()[0]?.renderer().draw(target);
    const first = context.fillText.mock.lastCall;
    expect(first?.[0]).toBe("Retest");
    const point = { x: first?.[1] ?? 0, y: (first?.[2] ?? 0) - 4 };
    expect(layer.pick(point, 170, 100, true)?.id).toBe("level");

    offset = -25;
    layer.paneViews()[0]?.renderer().draw(target);
    expect(layer.pick(point, 170, 100, true)).toBeNull();
    expect(
      layer.pick({ ...point, y: point.y + offset }, 170, 100, true)?.id,
    ).toBe("level");
  });

  it("accepts a vertical trend and rejects zero-width rectangles", () => {
    const a = { ts: 1000, price: 20 };
    const b = { ts: 1000, price: 22 };
    expect(validAnchors("trend", a, b)).toBe(true);
    expect(validAnchors("rectangle", a, b)).toBe(false);
  });
});
