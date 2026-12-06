import { describe, expect, it, vi } from "vitest";

import { CloudPrimitive, cloudSegments } from "./cloudPrimitive";

const nan = Number.NaN;

describe("cloudSegments", () => {
  it("cloud_primitive_draws_one_segment_per_adjacent_valid_pair_and_tints_by_higher_span", () => {
    const a = Float64Array.from([nan, 5, 6, 7, 4, nan, 3, 4]);
    const b = Float64Array.from([nan, 4, 5, 9, 9, 2, 5, 4]);
    // Pairs (1,2) (2,3) (3,4) have both spans valid on both ends; (4,5) and (5,6) do not;
    // (6,7) is valid.
    expect(cloudSegments(a, b)).toEqual([
      { i: 1, up: true },
      { i: 2, up: false },
      { i: 3, up: false },
      { i: 6, up: false },
    ]);
  });

  it("draws_filled_polygons_in_rise_and_fall_tints", () => {
    const a = Float64Array.from([nan, 5, 6, 7]);
    const b = Float64Array.from([nan, 4, 5, 9]);
    const cloud = new CloudPrimitive();
    cloud.setData(Float64Array.from([0, 1000, 2000, 3000]), a, b);
    cloud.setColors("#4ade80", "#ff6b6b");
    const requestUpdate = vi.fn();
    cloud.attached({
      chart: { timeScale: () => ({ timeToCoordinate: (t: number) => t * 10 }) },
      series: { priceToCoordinate: (p: number) => p },
      requestUpdate,
    } as never);
    const fills: string[] = [];
    const ctx = {
      beginPath: vi.fn(),
      moveTo: vi.fn(),
      lineTo: vi.fn(),
      closePath: vi.fn(),
      set fillStyle(v: string) {
        fills.push(v);
      },
      fill: vi.fn(),
    };
    const target = {
      useBitmapCoordinateSpace: (cb: (s: unknown) => void) => {
        cb({
          context: ctx,
          horizontalPixelRatio: 1,
          verticalPixelRatio: 1,
          bitmapSize: { width: 1000, height: 400 },
        });
      },
    };
    const views = cloud.paneViews();
    expect(views).toHaveLength(1);
    views[0]?.renderer()?.draw(target as never);
    expect(ctx.fill).toHaveBeenCalledTimes(2);
    expect(fills).toEqual([
      "rgba(74, 222, 128, 0.18)",
      "rgba(255, 107, 107, 0.18)",
    ]);
    cloud.detached();
    views[0]?.renderer()?.draw(target as never);
    expect(ctx.fill).toHaveBeenCalledTimes(2);
  });
});
