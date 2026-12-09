// @vitest-environment jsdom
import {
  cleanup,
  fireEvent,
  render,
  screen,
  within,
} from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { EvidenceDrawer, type EvidenceDrawerProps } from "./EvidenceDrawer";
import type { StatsResponse, UseStatsArgs } from "./useStats";
import type { LevelsResponse } from "./useLevels";
import type { MtfResponse, UseMtf, UseMtfArgs } from "./useMtf";
import type { Instrument } from "./data";
import type {
  RelationshipsResponse,
  UseRelationships,
  UseRelationshipsArgs,
} from "./useRelationships";
import type { RegimesResponse, UseRegimes, UseRegimesArgs } from "./useRegimes";

const useStats = vi.hoisted(() => vi.fn());
vi.mock("./useStats", () => ({ useStats }));
const useMtf = vi.hoisted(() =>
  vi.fn<(args: UseMtfArgs) => UseMtf>(() => ({ state: "idle" })),
);
vi.mock("./useMtf", () => ({ useMtf }));
const useRelationships = vi.hoisted(() =>
  vi.fn<(args: UseRelationshipsArgs) => UseRelationships>(() => ({
    state: "idle",
  })),
);
vi.mock("./useRelationships", () => ({ useRelationships }));
const useRegimes = vi.hoisted(() =>
  vi.fn<(args: UseRegimesArgs) => UseRegimes>(() => ({ state: "idle" })),
);
vi.mock("./useRegimes", () => ({ useRegimes }));

const instrument = (id: number, symbol: string) =>
  ({
    id,
    symbol,
    asset_class: "crypto",
    name: null,
    base_asset: null,
    quote_asset: null,
    provider_symbol: symbol,
  }) as unknown as Instrument;
const BTC = instrument(2, "BTCUSDT");
const ETH = instrument(5, "ETHUSDT");
const SOL = instrument(7, "SOLUSDT");

const REGIMES = {
  current: {
    trend: {
      label: "up",
      close: 1,
      sma50: 1,
      close_vs_sma50_pct: 1,
      sma50_slope_pct_10: 1,
    },
    volatility: { label: "high", atr_pct: 1, percentile: 90 },
    momentum: { label: "none", roc_pct: 0, percentile: 50 },
    drawdown: {
      label: "none",
      drawdown_pct: 1,
      high: 2,
      bars_since_correction: null,
    },
  },
  segments: { trend: [], volatility: [], momentum: [], drawdown: [] },
  summary: [],
  min_history: 60,
  notes: [],
} as unknown as RegimesResponse;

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
  useRelationships.mockReset();
  useRelationships.mockReturnValue({ state: "idle" });
  useRegimes.mockReset();
  useRegimes.mockReturnValue({ state: "idle" });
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
      "Relationships",
      "Regimes",
      "Assistant",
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
    const [evidence, , structure, timeframes, relationships, regimes] =
      tabs as [
        HTMLElement,
        HTMLElement,
        HTMLElement,
        HTMLElement,
        HTMLElement,
        HTMLElement,
      ];
    // Not shown: timeframes are not asked for.
    expect(useMtf.mock.calls.every((c) => !c[0].enabled)).toBe(true);

    evidence.focus();
    fireEvent.keyDown(evidence, { key: "End" });
    const assistant = screen.getByRole("tab", { name: "Assistant" });
    expect(assistant.getAttribute("aria-selected")).toBe("true");
    fireEvent.keyDown(assistant, { key: "ArrowLeft" });
    expect(regimes.getAttribute("aria-selected")).toBe("true");
    fireEvent.keyDown(regimes, { key: "ArrowLeft" });
    expect(relationships.getAttribute("aria-selected")).toBe("true");
    fireEvent.keyDown(relationships, { key: "ArrowLeft" });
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
    fireEvent.keyDown(relationships, { key: "ArrowRight" });
    fireEvent.keyDown(regimes, { key: "ArrowRight" });
    fireEvent.keyDown(assistant, { key: "ArrowRight" }); // wraps round to the first tab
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

describe("EvidenceDrawer Relationships and Regimes tabs", () => {
  beforeEach(() => {
    useStats.mockReturnValue({ state: "idle" });
    useMtf.mockReturnValue({ state: "idle" });
  });

  const withRelationships = (selected: number[]) => ({
    relationships: {
      candidates: [BTC, ETH, SOL],
      selected,
      onSelected: () => undefined,
    },
    instrument: BTC,
  });

  it("tabs do not request until opened", () => {
    useStats.mockReturnValue({ state: "idle" });
    render(<EvidenceDrawer {...props(withRelationships([5]))} />);
    const enabled = (m: { mock: { calls: { enabled: boolean }[][] } }) =>
      m.mock.calls.map((c) => c[0]?.enabled);
    // Not shown: neither is asked for.
    expect(enabled(useRelationships).every((e) => !e)).toBe(true);
    expect(enabled(useRegimes).every((e) => !e)).toBe(true);
    expect(useRelationships).toHaveBeenCalled();

    fireEvent.click(screen.getByRole("tab", { name: "Relationships" }));
    expect(useRelationships.mock.lastCall?.[0].enabled).toBe(true);
    expect(useRelationships.mock.lastCall?.[0].compareIds).toEqual([5]);
    expect(useRegimes.mock.lastCall?.[0].enabled).toBe(false);

    fireEvent.click(screen.getByRole("tab", { name: "Regimes" }));
    expect(useRegimes.mock.lastCall?.[0].enabled).toBe(true);
    expect(useRelationships.mock.lastCall?.[0].enabled).toBe(false);

    fireEvent.click(screen.getByRole("tab", { name: "Evidence" }));
    expect(useRegimes.mock.lastCall?.[0].enabled).toBe(false);
  });

  it("does not request while the drawer is closed or the chart is not ready", () => {
    useStats.mockReturnValue({ state: "idle" });
    const { rerender } = render(
      <EvidenceDrawer {...props(withRelationships([5]))} />,
    );
    fireEvent.click(screen.getByRole("tab", { name: "Regimes" }));
    expect(useRegimes.mock.lastCall?.[0].enabled).toBe(true);
    rerender(
      <EvidenceDrawer {...props({ ...withRelationships([5]), open: false })} />,
    );
    expect(useRegimes.mock.lastCall?.[0].enabled).toBe(false);
    rerender(
      <EvidenceDrawer
        {...props({
          ...withRelationships([5]),
          stats: {
            dataset: null,
            sessions: "all",
            ready: false,
            zoneLabel: "UTC",
          },
        })}
      />,
    );
    expect(useRegimes.mock.lastCall?.[0].enabled).toBe(false);
  });

  it("explains the picker in the Relationships tab until a comparison is chosen", () => {
    render(<EvidenceDrawer {...props(withRelationships([]))} />);
    fireEvent.click(screen.getByRole("tab", { name: "Relationships" }));
    const panel = screen.getByRole("tabpanel", { name: "Relationships" });
    expect(panel.tabIndex).toBe(0);
    expect(
      within(panel).getByText(/Choose up to 5 other instruments/),
    ).toBeTruthy();
    expect(useRelationships.mock.lastCall?.[0].compareIds).toEqual([]);
  });

  it("ignores a saved comparison that is no longer an instrument", () => {
    render(<EvidenceDrawer {...props(withRelationships([99, 5, 2]))} />);
    fireEvent.click(screen.getByRole("tab", { name: "Relationships" }));
    expect(useRelationships.mock.lastCall?.[0].compareIds).toEqual([5]);
  });

  it("shows the Regimes answer in its panel", () => {
    useRegimes.mockReturnValue({ state: "ready", data: REGIMES });
    render(<EvidenceDrawer {...props(withRelationships([]))} />);
    fireEvent.click(screen.getByRole("tab", { name: "Regimes" }));
    const panel = screen.getByRole("tabpanel", { name: "Regimes" });
    expect(within(panel).getByText(/^Trend: up\./)).toBeTruthy();
  });

  it("has no duplicate headings in the shown panel", () => {
    useRelationships.mockReturnValue({
      state: "ready",
      data: {
        n: 100,
        aligned_bars: 101,
        matrix: [
          [1, 0.5],
          [0.5, 1],
        ],
        spearman: [
          [1, 0.4],
          [0.4, 1],
        ],
        per_instrument: [
          { instrument_id: 2, symbol: "BTCUSDT", bars: 101, dropped: 0 },
          { instrument_id: 5, symbol: "ETHUSDT", bars: 101, dropped: 0 },
        ],
        pair: {
          base_id: 2,
          benchmark_id: 5,
          window: 60,
          beta: 1,
          alpha_per_bar: 0,
          r2: 0.25,
          corr: 0.5,
          residual_stdev: 0.01,
          recent: { corr: 0.5, n: 60, lo: 0.3, hi: 0.7 },
          prior: { corr: 0.4, n: 40, lo: null, hi: null },
          full: { corr: 0.5, n: 100, lo: 0.3, hi: 0.7 },
          change: 0.1,
          rolling: [],
        },
        notes: [],
      } as unknown as RelationshipsResponse,
    });
    useRegimes.mockReturnValue({ state: "ready", data: REGIMES });
    render(<EvidenceDrawer {...props(withRelationships([5]))} />);
    for (const name of ["Relationships", "Regimes"]) {
      fireEvent.click(screen.getByRole("tab", { name }));
      const panel = screen.getByRole("tabpanel", { name });
      const heads = within(panel)
        .getAllByRole("heading")
        .map((h) => h.textContent);
      expect(new Set(heads).size).toBe(heads.length);
      expect(heads).not.toContain(name);
    }
  });
});
