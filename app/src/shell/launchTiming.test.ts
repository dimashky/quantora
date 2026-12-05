import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const tauri = vi.hoisted(() => ({
  isTauri: vi.fn(() => false),
  invoke: vi.fn(() => Promise.resolve()),
}));
vi.mock("@tauri-apps/api/core", () => ({
  isTauri: tauri.isTauri,
  invoke: tauri.invoke,
}));

import { markLaunch, resetLaunchTiming } from "./launchTiming";

const measures = () =>
  performance.getEntriesByType("measure").map((m) => m.name);

describe("markLaunch", () => {
  beforeEach(() => {
    resetLaunchTiming();
    performance.clearMarks();
    performance.clearMeasures();
    vi.spyOn(console, "info").mockImplementation(() => undefined);
  });
  afterEach(() => {
    vi.restoreAllMocks();
    tauri.isTauri.mockReturnValue(false);
    tauri.invoke.mockClear();
  });

  it("records each milestone once, as a measure from page start", () => {
    markLaunch("shell-visible");
    markLaunch("shell-visible");
    expect(measures()).toEqual(["quantora:launch:shell-visible"]);
    expect(console.info).toHaveBeenCalledTimes(1);
    expect(tauri.invoke).not.toHaveBeenCalled();
  });

  it("measures the chart from the Asset screen opening", () => {
    markLaunch("asset-open");
    markLaunch("chart-ready");
    expect(measures()).toEqual([
      "quantora:launch:asset-open",
      "quantora:launch:chart-ready",
      "quantora:asset-to-chart",
    ]);
  });

  it("reports to the shell under Tauri with the name and a number only", () => {
    tauri.isTauri.mockReturnValue(true);
    markLaunch("engine-ready");
    expect(tauri.invoke).toHaveBeenCalledWith("launch_timing", {
      mark: "engine-ready",
      pageMs: expect.any(Number) as number,
    });
  });
});
