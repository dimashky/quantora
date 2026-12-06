// @vitest-environment jsdom
import {
  cleanup,
  fireEvent,
  render,
  screen,
  within,
} from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { EvidenceDrawer, type EvidenceDrawerProps } from "./EvidenceDrawer";
import type { StatsResponse, UseStatsArgs } from "./useStats";
import type { LevelsResponse } from "./useLevels";
import type { MtfResponse, UseMtf, UseMtfArgs } from "./useMtf";

const useStats = vi.hoisted(() => vi.fn());
vi.mock("./useStats", () => ({ useStats }));
const useMtf = vi.hoisted(() =>
  vi.fn<(args: UseMtfArgs) => UseMtf>(() => ({ state: "idle" })),
);
vi.mock("./useMtf", () => ({ useMtf }));

const LEVELS = {
  levels: [
    {
      price: 101.5,
      band_low: 101.2,
      band_high: 101.8,
      touches: 3,
      side: "support",
      tests: 2,
      held: 2,
      broke: 0,
      first_ts: 1_700_000_000_000,
      last_ts: 1_700_100_000_000,
    },
  ],
  pivots: { highs: 4, lows: 5 },
  evidence: { notes: [] },
} as unknown as LevelsResponse;

const MTF = {
  timeframes: [
    {
      tf: "1h",
      source: "binance",
      trend: "up",
      sma50_slope_pct_10: 0.5,
      close_vs_sma50_pct: 1,
      adx: 20,
      rsi: 55,
      rsi_zone: "neutral",
      atr_pct: 1,
      atr_percentile: 50,
      range_position: 0.5,
      rel_volume: 1,
      flagged_bars: 0,
      provisional: false,
      bars_used: 400,
      last_ts: 1,
    },
  ],
  agreement: ["Only 1h has enough data to state a trend: up"],
  omitted: [],
  evidence: { notes: [] },
} as unknown as MtfResponse;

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
  useMtf.mockReset();
});

describe("EvidenceDrawer Statistics tab", () => {
  it("is keyboard operable and asks for stats only while shown", () => {
    useStats.mockReturnValue({ state: "ready", data: STATS });
    render(<EvidenceDrawer {...props()} />);
    const tabs = screen.getAllByRole("tab");
    expect(tabs.map((t) => t.textContent)).toEqual([
      "Evidence",
      "Statistics",
      "Structure",
      "Timeframes",
    ]);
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

describe("EvidenceDrawer Structure and Timeframes tabs", () => {
  it("EvidenceDrawer Structure and Timeframes tabs are keyboard operable", () => {
    useStats.mockReturnValue({ state: "idle" });
    useMtf.mockReturnValue({ state: "ready", data: MTF });
    render(
      <EvidenceDrawer
        {...props({
          structure: {
            on: true,
            levels: { state: "ready", data: LEVELS },
          },
        })}
      />,
    );
    const tabs = screen.getAllByRole("tab");
    const [evidence, , structure, timeframes] = tabs as [
      HTMLElement,
      HTMLElement,
      HTMLElement,
      HTMLElement,
    ];
    // Not shown: timeframes are not asked for.
    expect(useMtf.mock.calls.every((c) => !c[0].enabled)).toBe(true);

    evidence.focus();
    fireEvent.keyDown(evidence, { key: "End" });
    expect(timeframes.getAttribute("aria-selected")).toBe("true");
    expect(document.activeElement).toBe(timeframes);
    expect(useMtf.mock.lastCall?.[0].enabled).toBe(true);
    const tfPanel = screen.getByRole("tabpanel", { name: "Timeframes" });
    expect(tfPanel.tabIndex).toBe(0);
    expect(
      within(tfPanel).getByRole("table", { name: "Timeframes" }),
    ).toBeTruthy();

    fireEvent.keyDown(timeframes, { key: "ArrowLeft" });
    expect(structure.getAttribute("aria-selected")).toBe("true");
    expect(document.activeElement).toBe(structure);
    const stPanel = screen.getByRole("tabpanel", { name: "Structure" });
    expect(stPanel.tabIndex).toBe(0);
    expect(within(stPanel).getByText("101.50")).toBeTruthy();
    // Timeframes are asked for only while their tab is shown.
    expect(useMtf.mock.lastCall?.[0].enabled).toBe(false);

    fireEvent.keyDown(structure, { key: "ArrowRight" });
    expect(timeframes.getAttribute("aria-selected")).toBe("true");
    fireEvent.keyDown(timeframes, { key: "ArrowRight" });
    expect(evidence.getAttribute("aria-selected")).toBe("true");
  });

  it("has no duplicate headings in the shown panel", () => {
    useStats.mockReturnValue({ state: "idle" });
    useMtf.mockReturnValue({ state: "ready", data: MTF });
    render(
      <EvidenceDrawer
        {...props({
          structure: { on: true, levels: { state: "ready", data: LEVELS } },
        })}
      />,
    );
    for (const name of ["Structure", "Timeframes"]) {
      fireEvent.click(screen.getByRole("tab", { name }));
      const panel = screen.getByRole("tabpanel", { name });
      const heads = within(panel)
        .getAllByRole("heading")
        .map((h) => h.textContent);
      expect(new Set(heads).size).toBe(heads.length);
      // The tab already names the panel: no heading repeats it.
      expect(heads).not.toContain(name);
    }
  });

  it("shows the Patterns section in the Structure tab when its toggle is on", () => {
    useStats.mockReturnValue({ state: "idle" });
    useMtf.mockReturnValue({ state: "idle" });
    render(
      <EvidenceDrawer
        {...props({
          structure: {
            on: false,
            levels: { state: "idle" },
            patterns: { on: true, result: { state: "loading" }, tf: "1h" },
          },
        })}
      />,
    );
    fireEvent.click(screen.getByRole("tab", { name: "Structure" }));
    const panel = screen.getByRole("tabpanel", { name: "Structure" });
    expect(within(panel).getByRole("status").textContent).toMatch(
      /chart patterns/i,
    );
    expect(within(panel).queryByText(/Structure is off/)).toBeNull();
  });

  it("tells the user Structure is off when its toggle is off", () => {
    useStats.mockReturnValue({ state: "idle" });
    useMtf.mockReturnValue({ state: "idle" });
    render(<EvidenceDrawer {...props()} />);
    fireEvent.click(screen.getByRole("tab", { name: "Structure" }));
    expect(screen.getByText(/Structure is off/)).toBeTruthy();
  });
});
