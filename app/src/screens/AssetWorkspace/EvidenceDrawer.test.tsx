// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { EvidenceDrawer, type EvidenceDrawerProps } from "./EvidenceDrawer";
import type { StatsResponse, UseStatsArgs } from "./useStats";

const useStats = vi.hoisted(() => vi.fn());
vi.mock("./useStats", () => ({ useStats }));

const STATS = {
  returns: {
    count: 10,
    mean: null,
    stdev: null,
    skew: null,
    excess_kurtosis: null,
    var95: null,
    es95: null,
    quantiles: {},
    histogram: null,
  },
  volume_by_time: null,
  breakouts: {
    count_up: 0,
    count_down: 0,
    reversed_up: 0,
    reversed_down: 0,
    median_rel_volume_held: null,
    median_rel_volume_reversed: null,
  },
  evidence: { notes: [] },
} as unknown as StatsResponse;

function props(over: Partial<EvidenceDrawerProps> = {}): EvidenceDrawerProps {
  return {
    id: "drawer",
    open: true,
    onClose: () => undefined,
    instrument: undefined,
    tf: "1h",
    sources: [],
    source: undefined,
    onSource: () => undefined,
    sourceBusy: false,
    sourceError: null,
    width: 360,
    onWidth: () => undefined,
    win: undefined,
    issues: { data: { items: [], total: 0 }, error: null },
    corporateActions: { data: [], error: null },
    onFocusIssue: () => undefined,
    stats: {
      dataset: { instrumentId: 2, tf: "1h", source: "binance" },
      sessions: "all",
      ready: true,
      zoneLabel: "UTC",
    },
    ...over,
  };
}

afterEach(() => {
  cleanup();
  useStats.mockReset();
});

describe("EvidenceDrawer Statistics tab", () => {
  it("is keyboard operable and asks for stats only while shown", () => {
    useStats.mockReturnValue({ state: "ready", data: STATS });
    render(<EvidenceDrawer {...props()} />);
    const tabs = screen.getAllByRole("tab");
    expect(tabs.map((t) => t.textContent)).toEqual(["Evidence", "Statistics"]);
    const [evidence, statistics] = tabs as [HTMLElement, HTMLElement];
    expect(evidence.getAttribute("aria-selected")).toBe("true");
    expect(evidence.tabIndex).toBe(0);
    expect(statistics.tabIndex).toBe(-1);
    // Not shown: not asked for.
    expect(
      useStats.mock.calls.every((c) => !(c[0] as UseStatsArgs).enabled),
    ).toBe(true);

    evidence.focus();
    fireEvent.keyDown(evidence, { key: "ArrowRight" });
    expect(statistics.getAttribute("aria-selected")).toBe("true");
    expect(document.activeElement).toBe(statistics);
    const panel = screen.getByRole("tabpanel", { name: "Statistics" });
    expect(panel.textContent).toMatch(/Breakouts/);
    expect((useStats.mock.lastCall?.[0] as UseStatsArgs).enabled).toBe(true);

    fireEvent.keyDown(statistics, { key: "Home" });
    expect(evidence.getAttribute("aria-selected")).toBe("true");
    expect(document.activeElement).toBe(evidence);
  });

  it("shows the Evidence content by default", () => {
    useStats.mockReturnValue({ state: "idle" });
    render(<EvidenceDrawer {...props()} />);
    expect(screen.getByRole("tabpanel", { name: "Evidence" })).toBeTruthy();
    expect(screen.getByText("Marks on the chart")).toBeTruthy();
  });
});
