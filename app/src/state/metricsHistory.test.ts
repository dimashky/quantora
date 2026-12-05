import { beforeEach, describe, expect, it } from "vitest";

import { MAX_SAMPLES, metricsHistory, WINDOW_MS } from "./metricsHistory";
import { useSystem } from "./system";

function metrics(t: number, swap = 1, engine: number | null = 5) {
  return {
    t,
    swap_used: swap,
    compressed_bytes: 2,
    engine_footprint: engine,
  };
}

beforeEach(() => {
  useSystem.getState().reset();
});

describe("metrics history", () => {
  it("keeps only the last 10 minutes of samples", () => {
    const set = useSystem.getState().setMetrics;
    for (let i = 0; i <= 900; i++) set(metrics(i * 2000));
    const samples = metricsHistory.samples();
    const last = samples.at(-1)?.t ?? 0;
    expect(last).toBe(1_800_000);
    expect(samples[0]?.t).toBeGreaterThanOrEqual(last - WINDOW_MS);
    expect(samples.length).toBe(301);
  });

  it("is bounded even when samples arrive faster than expected", () => {
    const set = useSystem.getState().setMetrics;
    for (let i = 0; i < 5000; i++) set(metrics(i * 10));
    expect(metricsHistory.samples().length).toBe(MAX_SAMPLES);
  });

  it("ignores repeated or out-of-order samples and malformed payloads", () => {
    const set = useSystem.getState().setMetrics;
    set(metrics(5000));
    set(metrics(5000));
    set(metrics(4000));
    set({ t: 6000 });
    expect(metricsHistory.samples().map((s) => s.t)).toEqual([5000]);
  });

  it("clears when the engine state resets", () => {
    useSystem.getState().setMetrics(metrics(1000, 3, null));
    expect(metricsHistory.samples()).toEqual([
      { t: 1000, swap: 3, compressed: 2, engine: null },
    ]);
    useSystem.getState().reset();
    expect(metricsHistory.samples()).toEqual([]);
  });
});
