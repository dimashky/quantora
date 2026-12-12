// @vitest-environment jsdom
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import {
  act,
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import {
  afterEach,
  beforeAll,
  beforeEach,
  describe,
  expect,
  it,
  vi,
} from "vitest";

import { TooltipProvider } from "../../design/primitives";
import type { BarsArgs, BarsPage } from "../../engine/bars";
import { EngineApiError } from "../../engine/errors";
import { applyEvent } from "../../engine/events";
import type {
  FetchIndicatorsArgs,
  IndicatorDef,
  SeriesOutcome,
} from "../../engine/indicators";
import type { ChartProps } from "./Chart";
import { useDataTab } from "../../state/dataTab";
import { useEngineStatus } from "../../state/engineStatus";
import { useUi } from "../../state/ui";
import { AssetWorkspace } from "./index";
import { LAYOUT_KEY, useLayoutStore } from "./layout";
import { prefetchBars, type Watchlist } from "../Watchlists/data";

const apiCall = vi.hoisted(() =>
  vi.fn<(method: string, path: string, opts?: unknown) => Promise<unknown>>(),
);
const fetchBars = vi.hoisted(() =>
  vi.fn<(args: BarsArgs) => Promise<BarsPage>>(),
);

const fetchIndicators = vi.hoisted(() =>
  vi.fn<(args: FetchIndicatorsArgs) => Promise<SeriesOutcome>>(),
);

vi.mock("../../engine/client", () => ({ api: apiCall }));
vi.mock("../../engine/indicators", async (importActual) => ({
  ...(await importActual<typeof import("../../engine/indicators")>()),
  fetchIndicators,
}));
vi.mock("../../engine/bars", async (importActual) => ({
  ...(await importActual<typeof import("../../engine/bars")>()),
  fetchBars,
}));
// Canvas drawing is not available in jsdom; the chart is exercised in the e2e smoke. The
// stand-in shows what it was given and keeps its props, so a test can scroll it to an edge.
const chartProps = vi.hoisted(() => ({
  current: null as ChartProps | null,
}));
vi.mock("./Chart", () => ({
  Chart: (props: ChartProps) => {
    chartProps.current = props;
    const { win } = props;
    return (
      <div
        data-testid="chart"
        data-bars={win.ts.length}
        data-instrument={win.instrumentId}
        data-tf={win.tf}
        data-first={win.ts[0]}
        data-last-close={win.c[win.c.length - 1]}
      />
    );
  },
}));

class ResizeObserverStub {
  observe() {
    /* no layout in jsdom */
  }
  unobserve() {
    /* no layout in jsdom */
  }
  disconnect() {
    /* no layout in jsdom */
  }
}

beforeAll(() => {
  globalThis.ResizeObserver = ResizeObserverStub;
  // jsdom has no matchMedia; the drawer asks it about reduced motion when it closes.
  window.matchMedia = (query: string) =>
    ({ matches: false, media: query }) as MediaQueryList;
  // Nor pointer capture, which the splitters take while dragging.
  HTMLElement.prototype.setPointerCapture = () => undefined;
  HTMLElement.prototype.releasePointerCapture = () => undefined;
  // The virtualised issue list measures its viewport; jsdom has no layout.
  Object.defineProperty(HTMLElement.prototype, "clientHeight", {
    configurable: true,
    get: () => 400,
  });
  Object.defineProperty(HTMLElement.prototype, "clientWidth", {
    configurable: true,
    get: () => 320,
  });
});

const HOUR = 3_600_000;
const T0 = Date.UTC(2026, 10, 1);

function page(
  n: number,
  meta: Partial<BarsPage["meta"]> = {},
  start = T0,
  base = 100,
): BarsPage {
  const f = (k: number) =>
    Float64Array.from({ length: n }, (_, i) => base + i + k);
  return {
    ts: Float64Array.from({ length: n }, (_, i) => start + i * HOUR),
    tsDisplay: Float64Array.from({ length: n }, (_, i) => start + i * HOUR),
    open: f(0),
    high: f(2),
    low: f(-2),
    close: f(1),
    volume: f(50),
    flags: new Uint8Array(n),
    session: new Uint8Array(n),
    meta: {
      source: "binance",
      volumeScope: "single_venue",
      evidenceKind: "observed",
      adjust: "split",
      hasMoreBefore: false,
      hasMoreAfter: false,
      ...meta,
    },
  };
}

const BTC = {
  id: 2,
  symbol: "BTCUSDT",
  name: null,
  asset_class: "crypto",
  base_asset: "BTC",
  quote_asset: "USDT",
  currency: "USDT",
  exchange: "binance",
  price_precision: 2,
  provider: "binance",
  provider_symbol: "BTCUSDT",
  status: "active",
  tz: "UTC",
  added_at: T0,
};
const ACME = {
  ...BTC,
  id: 5,
  symbol: "ACME",
  name: "Acme Corp",
  asset_class: "equity",
  base_asset: null,
  quote_asset: null,
  currency: "USD",
  provider: "alpaca",
  provider_symbol: "ACME",
  tz: "America/New_York",
};

function cov(
  instrument_id: number,
  timeframe: string,
  source: string,
  extra: Record<string, unknown> = {},
) {
  return {
    instrument_id,
    timeframe,
    source,
    is_primary: true,
    start_ts: T0,
    end_ts: T0 + 99 * HOUR,
    bar_count: 100,
    volume_scope: "single_venue",
    turnover_kind: "quote",
    derived_from: null,
    last_synced_at: T0 + 100 * HOUR,
    last_error: null,
    notes: null,
    ...extra,
  };
}

interface Answers {
  instruments: unknown[];
  watchlists?: Watchlist[];
  coverage: Record<number, unknown[]>;
  issues?: unknown;
  settings?: Record<string, unknown>;
  /** Answers for `PUT .../coverage/primary` and `POST /sync` (a rejection, or a value). */
  setPrimary?: (body: { source: string; tf: string }) => unknown;
  sync?: (body: unknown) => Promise<unknown>;
  /** The indicator registry; two entries by default. */
  indicators?: IndicatorDef[];
  /** The answer to `POST /analysis/levels` (a promise, or a value). */
  levels?: unknown;
  /** The answer to `POST /analysis/patterns` (a promise, or a value). */
  patterns?: unknown;
  /** The answers to `POST /analysis/correlation` and `POST /analysis/regimes`. */
  correlation?: unknown;
  regimes?: unknown;
}

function watchlist(
  id: number,
  name: string,
  ...instruments: {
    id: number;
    symbol: string;
    asset_class: string;
    name: string | null;
  }[]
): Watchlist {
  return {
    id,
    name,
    sort: id,
    items: instruments.map((instrument) => ({
      instrument_id: instrument.id,
      symbol: instrument.symbol,
      asset_class: instrument.asset_class,
      name: instrument.name,
      change_pct: null,
      last_bar_ts: null,
      last_close: null,
      last_synced_at: null,
      timeframe: null,
    })),
  };
}

const EMPTY_LEVELS = {
  levels: [],
  pivots: { highs: 0, lows: 0 },
  evidence: { notes: [] },
};

const EMPTY_PATTERNS = {
  detections: [],
  history: [],
  rules: {},
  definitions_version: "2d.2",
  evidence: { notes: [] },
};

const EMPTY_CORRELATION = {
  n: 0,
  aligned_bars: 0,
  matrix: [[1]],
  spearman: [[1]],
  per_instrument: [],
  pair: {
    base_id: 2,
    benchmark_id: 3,
    window: 60,
    beta: null,
    alpha_per_bar: null,
    r2: null,
    corr: null,
    residual_stdev: null,
    recent: { corr: null, n: 0, lo: null, hi: null },
    prior: { corr: null, n: 0, lo: null, hi: null },
    full: { corr: null, n: 0, lo: null, hi: null },
    change: null,
    rolling: [],
  },
  notes: [],
  definitions_version: "2e",
  evidence: [],
};

const EMPTY_REGIMES = {
  current: {
    trend: {
      label: null,
      close: null,
      sma50: null,
      close_vs_sma50_pct: null,
      sma50_slope_pct_10: null,
    },
    volatility: { label: null, atr_pct: null, percentile: null },
    momentum: { label: null, roc_pct: null, percentile: null },
    drawdown: {
      label: null,
      drawdown_pct: null,
      high: null,
      bars_since_correction: null,
    },
  },
  segments: { trend: [], volatility: [], momentum: [], drawdown: [] },
  summary: [],
  min_history: 60,
  notes: [],
  definitions_version: "2e",
  evidence: {},
};

const REGISTRY: IndicatorDef[] = [
  {
    id: "sma",
    family: "trend",
    cluster: "trend_following",
    label: "SMA",
    inputs: ["close"],
    intraday_only: false,
    needs_volume: false,
    outputs: [{ name: "value" } as IndicatorDef["outputs"][number]],
    params: [{ name: "n", kind: "int", default: 20, min: 2, max: 500 }],
    recursive: false,
  },
  {
    id: "vwap",
    family: "volume",
    cluster: "volume_flow",
    label: "VWAP",
    inputs: ["close", "volume"],
    intraday_only: true,
    needs_volume: true,
    outputs: [{ name: "value" } as IndicatorDef["outputs"][number]],
    params: [],
    recursive: false,
  },
];

function engineAnswers(a: Answers) {
  apiCall.mockImplementation((_method, path, opts) => {
    const o = (opts ?? {}) as { path?: { instrument_id?: number } };
    const id = o.path?.instrument_id ?? -1;
    switch (path) {
      case "/instruments":
        return Promise.resolve(a.instruments);
      case "/watchlists":
        return Promise.resolve(a.watchlists ?? []);
      case "/coverage": {
        const items = Object.values(a.coverage).flat();
        return Promise.resolve({ items, total: items.length });
      }
      case "/instruments/{instrument_id}/coverage":
        return Promise.resolve(a.coverage[id] ?? []);
      case "/instruments/{instrument_id}/coverage/primary": {
        const body = (opts as { body: { source: string; tf: string } }).body;
        return Promise.resolve(a.setPrimary?.(body) ?? []);
      }
      case "/analysis/indicators":
        return Promise.resolve(a.indicators ?? REGISTRY);
      case "/analysis/series":
        return Promise.resolve(undefined);
      case "/analysis/levels":
        return Promise.resolve(a.levels ?? EMPTY_LEVELS);
      case "/analysis/patterns":
        return Promise.resolve(a.patterns ?? EMPTY_PATTERNS);
      case "/analysis/correlation":
        return Promise.resolve(a.correlation ?? EMPTY_CORRELATION);
      case "/analysis/regimes":
        return Promise.resolve(a.regimes ?? EMPTY_REGIMES);
      case "/instruments/{instrument_id}/drawings":
      case "/forecasts":
        return Promise.resolve([]);
      case "/settings/network-mode":
        return Promise.resolve({ network_mode: "sync" });
      case "/sync":
        return a.sync
          ? a.sync((opts as { body: unknown }).body)
          : Promise.resolve({ task_ids: ["t1"], skipped: [] });
      case "/instruments/{instrument_id}/corporate-actions":
        return Promise.resolve([]);
      case "/issues":
        return Promise.resolve(a.issues ?? { items: [], total: 0 });
      case "/settings":
        return Promise.resolve({
          network_mode: "offline",
          default_tf: "1h",
          sessions: "regular",
          ...a.settings,
        });
      default:
        return Promise.reject(new Error(`unexpected ${path}`));
    }
  });
}

function renderWorkspace() {
  const qc = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  lastClient = qc;
  return render(
    <QueryClientProvider client={qc}>
      <TooltipProvider>
        <AssetWorkspace />
      </TooltipProvider>
    </QueryClientProvider>,
  );
}

let lastClient: QueryClient | null = null;

/** A promise per call, resolved by the test in any order. */
function deferredBars() {
  const calls: { args: BarsArgs; resolve: (p: BarsPage) => void }[] = [];
  fetchBars.mockImplementation(
    (args) =>
      new Promise<BarsPage>((resolve) => {
        calls.push({ args, resolve });
      }),
  );
  return calls;
}

const ETH = {
  ...BTC,
  id: 3,
  symbol: "ETHUSDT",
  base_asset: "ETH",
  provider_symbol: "ETHUSDT",
};

beforeEach(() => {
  chartProps.current = null;
  localStorage.clear();
  useLayoutStore.setState({ byInstrument: {} });
  localStorage.clear();
  useUi.getState().reset();
  useDataTab.setState({ tab: "providers", preset: undefined });
  useEngineStatus.getState().reset();
  act(() => {
    useEngineStatus.getState().applyShellState({ kind: "ready", port: 7 });
  });
  apiCall.mockReset();
  fetchBars.mockReset();
  // The series route's answer: a row for every hour of the range asked for.
  fetchIndicators.mockReset();
  fetchIndicators.mockImplementation(async (args) => {
    await apiCall("post", "/analysis/series", { body: args });
    const n = Math.round((args.end - args.start) / HOUR) + 1;
    const ts = Float64Array.from(
      { length: n },
      (_, i) => args.start + i * HOUR,
    );
    return {
      kind: "ready",
      result: {
        ts,
        tsDisplay: ts,
        flags: new Uint8Array(n),
        columns: [],
        evidence: {
          kind: "calculated",
          engine_version: "test",
          source: "binance",
          adjust: "split",
          sessions: "all",
          volume_scope: "single_venue",
          range_start: args.start,
          range_end: args.end,
          first_valid: {},
          indicators: [],
          input_fingerprint: "none",
          flagged_counts: {},
          null_counts: {},
          notes: [],
          provisional: { active: false, message: null },
        } as never,
        provisional: false,
      },
    };
  });
});

afterEach(() => {
  cleanup();
});

describe("AssetWorkspace", () => {
  it.each([
    ["a crypto instrument", BTC, "binance", "exchange"],
    ["an equity, shown in UTC", ACME, "alpaca", "utc"],
  ])(
    "a Watchlists prefetch warms the very page the chart reads first: %s",
    async (_name, instrument, source, displayTz) => {
      engineAnswers({
        instruments: [ACME, BTC],
        coverage: {
          [instrument.id]: [
            cov(instrument.id, "1D", source),
            cov(instrument.id, "1h", source),
          ],
        },
        settings: { display_tz: displayTz },
      });
      fetchBars.mockResolvedValue(page(100));
      const qc = new QueryClient({
        defaultOptions: { queries: { retry: false } },
      });
      await prefetchBars(qc, instrument.id);
      expect(fetchBars).toHaveBeenCalledTimes(1);

      // Opening the row from Watchlists: that instrument, a timeframe chosen afresh.
      useUi.getState().setAssetInstrument(instrument.id);
      render(
        <QueryClientProvider client={qc}>
          <TooltipProvider>
            <AssetWorkspace />
          </TooltipProvider>
        </QueryClientProvider>,
      );
      expect((await screen.findByTestId("chart")).dataset.bars).toBe("100");
      // The chart read the prefetched page: no second request for bars.
      expect(fetchBars).toHaveBeenCalledTimes(1);
      expect(fetchBars.mock.calls[0]?.[0]).toMatchObject({
        instrumentId: instrument.id,
        tf: "1h",
        source,
        limit: 5000,
        adjust: "split",
      });
    },
  );

  it("opens the first instrument that has bars, on its 1h dataset", async () => {
    engineAnswers({
      instruments: [ACME, BTC],
      coverage: { 2: [cov(2, "1D", "binance"), cov(2, "1h", "binance")] },
    });
    fetchBars.mockResolvedValue(page(100));
    renderWorkspace();

    expect((await screen.findByTestId("chart")).dataset.bars).toBe("100");
    const args = fetchBars.mock.calls[0]?.[0];
    expect(args).toMatchObject({
      instrumentId: 2,
      tf: "1h",
      source: "binance",
      limit: 5000,
    });
    expect(
      screen.getByRole("button", { name: /Instrument: BTCUSDT/ }),
    ).toBeTruthy();
    expect(screen.getByRole("button", { name: "Timeframe: 1h" })).toBeTruthy();
  });

  it("empty state copy when no bars", async () => {
    engineAnswers({ instruments: [BTC], coverage: {} });
    renderWorkspace();

    expect(
      await screen.findByText(
        "No bars yet — Sync 1h for BTCUSDT or Import a file",
      ),
    ).toBeTruthy();
    expect(
      screen.getByRole("button", { name: "Sync 1h for BTCUSDT" }),
    ).toBeTruthy();
    expect(screen.getByRole("button", { name: "Import a file" })).toBeTruthy();
    expect(fetchBars).not.toHaveBeenCalled();
    expect(screen.queryByTestId("chart")).toBeNull();
  });

  it("a bar asked for on a dataset with no bars is dropped, so a later sync does not jump", async () => {
    engineAnswers({ instruments: [BTC], coverage: {} });
    act(() => {
      useUi.getState().focusAsset(Date.UTC(2026, 0, 5));
    });
    renderWorkspace();
    expect(
      await screen.findByText(
        "No bars yet — Sync 1h for BTCUSDT or Import a file",
      ),
    ).toBeTruthy();
    await waitFor(() => {
      expect(useUi.getState().assetFocus).toBeNull();
    });
  });

  it("empty state when the dataset returns zero bars", async () => {
    engineAnswers({
      instruments: [BTC],
      coverage: { 2: [cov(2, "1h", "binance", { bar_count: 0 })] },
    });
    fetchBars.mockResolvedValue(page(0));
    renderWorkspace();

    expect(
      await screen.findByText(
        "No bars yet — Sync 1h for BTCUSDT or Import a file",
      ),
    ).toBeTruthy();
  });

  it("shows the engine's message and hint verbatim when bars fail", async () => {
    engineAnswers({
      instruments: [BTC],
      coverage: { 2: [cov(2, "1h", "binance")] },
    });
    fetchBars.mockRejectedValue(
      new EngineApiError(
        422,
        "bars.bad_window",
        "The window is not valid.",
        "Use only one.",
      ),
    );
    renderWorkspace();

    expect(await screen.findByText("The window is not valid.")).toBeTruthy();
    expect(screen.getByText("Use only one.")).toBeTruthy();
  });

  it("rth_only disables toggle with hint", async () => {
    const hint = "Extended hours are available on 30m and shorter timeframes.";
    engineAnswers({
      instruments: [ACME],
      coverage: { 5: [cov(5, "1h", "derived:alpaca-30m")] },
      settings: { sessions: "all" },
    });
    fetchBars.mockImplementation((args) =>
      args.sessions === "all"
        ? Promise.reject(
            new EngineApiError(
              422,
              "bars.rth_only",
              "Hourly and 4-hour bars for stocks and ETFs cover regular trading hours only.",
              hint,
            ),
          )
        : Promise.resolve(page(100, { source: "derived:alpaca-30m" })),
    );
    renderWorkspace();

    expect((await screen.findByTestId("chart")).dataset.bars).toBe("100");
    // The focusable wrapper is the one control a screen reader meets: named, unavailable,
    // described by the hint. The disabled button inside it is hidden from the tree.
    const toggle = screen.getByRole("button", { name: "Extended hours" });
    expect(toggle.tabIndex).toBe(0);
    expect(toggle.getAttribute("aria-disabled")).toBe("true");
    expect(toggle.getAttribute("aria-pressed")).toBe("false");
    const describedBy = toggle.getAttribute("aria-describedby") ?? "";
    expect(document.getElementById(describedBy)?.textContent).toBe(hint);
    expect(toggle.querySelector<HTMLButtonElement>("button")?.disabled).toBe(
      true,
    );
    // The regular-hours read followed the refusal.
    expect(fetchBars.mock.calls.map(([a]) => a.sessions)).toEqual([
      "all",
      "regular",
    ]);
  });

  it("locked extended toggle keeps aria-describedby on the hint while its tooltip is open", async () => {
    const user = userEvent.setup();
    const hint = "Extended hours are available on 30m and shorter timeframes.";
    engineAnswers({
      instruments: [ACME],
      coverage: { 5: [cov(5, "1h", "derived:alpaca-30m")] },
      settings: { sessions: "all" },
    });
    fetchBars.mockImplementation((args) =>
      args.sessions === "all"
        ? Promise.reject(
            new EngineApiError(422, "bars.rth_only", "Regular hours.", hint),
          )
        : Promise.resolve(page(100, { source: "derived:alpaca-30m" })),
    );
    renderWorkspace();
    await screen.findByTestId("chart");
    const toggle = screen.getByRole("button", { name: "Extended hours" });
    const describedBy = toggle.getAttribute("aria-describedby");
    expect(document.getElementById(describedBy ?? "")?.textContent).toBe(hint);

    // Focus opens the tooltip; Radix would point aria-describedby at its own content.
    await user.hover(toggle);
    act(() => {
      toggle.focus();
    });
    expect((await screen.findByRole("tooltip")).textContent).toBe(hint);
    expect(toggle.getAttribute("aria-describedby")).toBe(describedBy);
    expect(document.getElementById(describedBy ?? "")?.textContent).toBe(hint);
  });

  it("keeps focus on the hours toggle when the engine locks it", async () => {
    const user = userEvent.setup();
    const hint = "Extended hours are available on 30m and shorter timeframes.";
    engineAnswers({
      instruments: [ACME],
      coverage: { 5: [cov(5, "1h", "derived:alpaca-30m")] },
      settings: { sessions: "regular" },
    });
    fetchBars.mockImplementation((args) =>
      args.sessions === "all"
        ? Promise.reject(
            new EngineApiError(422, "bars.rth_only", "Regular hours.", hint),
          )
        : Promise.resolve(page(100, { source: "derived:alpaca-30m" })),
    );
    renderWorkspace();
    await screen.findByTestId("chart");
    const inner = screen.getByRole("button", { name: "Extended hours" });
    act(() => {
      inner.focus();
    });
    await user.keyboard(" ");

    // The engine refused: the disabled button cannot hold focus, so its wrapper takes it.
    await waitFor(() => {
      expect(
        screen
          .getByRole("button", { name: "Extended hours" })
          .getAttribute("aria-disabled"),
      ).toBe("true");
    });
    const wrapper = screen.getByRole("button", { name: "Extended hours" });
    await waitFor(() => {
      expect(document.activeElement).toBe(wrapper);
    });
  });

  it("drops the previous dataset's lock while the next timeframe loads", async () => {
    const user = userEvent.setup();
    const hint = "Extended hours are available on 30m and shorter timeframes.";
    engineAnswers({
      instruments: [ACME],
      coverage: {
        5: [cov(5, "1h", "derived:alpaca-30m"), cov(5, "30m", "alpaca")],
      },
      settings: { sessions: "all" },
    });
    let finish30m: (p: BarsPage) => void = () => undefined;
    fetchBars.mockImplementation((args) => {
      if (args.tf === "30m") {
        return new Promise<BarsPage>((resolve) => {
          finish30m = resolve;
        });
      }
      return args.sessions === "all"
        ? Promise.reject(
            new EngineApiError(
              422,
              "bars.rth_only",
              "Regular hours only.",
              hint,
            ),
          )
        : Promise.resolve(page(100, { source: "derived:alpaca-30m" }));
    });
    renderWorkspace();

    await screen.findByTestId("chart");
    const locked = screen.getByRole("button", { name: "Extended hours" });
    expect(locked.getAttribute("aria-disabled")).toBe("true");

    await user.click(screen.getByRole("button", { name: "Timeframe: 1h" }));
    await user.click(await screen.findByRole("menuitemradio", { name: "30m" }));

    // The 1h page is still on screen as a placeholder, but its lock and its
    // regular-hours sessions belong to the 1h read, not to 30m.
    await waitFor(() => {
      expect(fetchBars.mock.calls.some(([a]) => a.tf === "30m")).toBe(true);
    });
    const toggle = screen.getByRole("button", { name: "Extended hours" });
    expect(toggle.getAttribute("aria-disabled")).toBeNull();
    expect((toggle as HTMLButtonElement).disabled).toBe(false);
    expect(toggle.getAttribute("aria-pressed")).toBe("true");
    expect(screen.queryByText(hint)).toBeNull();

    act(() => {
      finish30m(page(40, { source: "alpaca" }));
    });
    await waitFor(() => {
      expect(screen.getByTestId("chart").dataset.bars).toBe("40");
    });
    expect(
      screen
        .getByRole("button", { name: "Extended hours" })
        .getAttribute("aria-pressed"),
    ).toBe("true");
  });

  it("drawer lists sources and issues", async () => {
    const user = userEvent.setup();
    engineAnswers({
      instruments: [BTC],
      coverage: {
        2: [
          cov(2, "1h", "binance"),
          cov(2, "1h", "import:btc.csv", {
            is_primary: false,
            volume_scope: "unknown",
          }),
          cov(2, "1D", "binance"),
        ],
      },
      issues: {
        total: 79,
        items: Array.from({ length: 50 }, (_, i) => ({
          id: 1000 - i,
          instrument_id: 2,
          timeframe: "1h",
          source: "binance",
          kind: i === 0 ? "gap" : "outlier",
          ts_start: T0 + (60 - i) * HOUR,
          ts_end: T0 + (60 - i) * HOUR,
          detail: i === 0 ? "3 bars missing" : "Return beyond 6 MAD",
          detected_at: T0,
        })),
      },
    });
    fetchBars.mockResolvedValue(page(100));
    renderWorkspace();
    await screen.findByTestId("chart");

    // The drawer is open by default.
    const drawer = screen.getByRole("complementary", { name: "Insights" });

    // Sources for this timeframe only, the primary marked.
    await user.click(
      within(drawer).getByRole("button", { name: /Source: binance/ }),
    );
    const menu = await screen.findByRole("menu");
    const items = within(menu).getAllByRole("menuitemradio");
    expect(items.map((i) => i.textContent)).toEqual([
      "binancePrimary",
      "import:btc.csv",
    ]);
    await user.keyboard("{Escape}");

    // Issues: the most recent first, with the total.
    const list = within(drawer).getByRole("list", { name: "Issues" });
    expect(within(list).getAllByRole("listitem").length).toBeGreaterThan(0);
    expect(within(list).getByText("3 bars missing")).toBeTruthy();
    expect(
      within(drawer).getByText("Showing the 50 most recent of 79."),
    ).toBeTruthy();

    // Coverage and provenance.
    expect(within(drawer).getByText("Observed")).toBeTruthy();
    expect(within(drawer).getByText("Single venue")).toBeTruthy();
    expect(within(drawer).getByText("100 bars")).toBeTruthy();
  });

  it("stale response for previous symbol is dropped", async () => {
    const user = userEvent.setup();
    engineAnswers({
      instruments: [BTC, ETH],
      watchlists: [watchlist(1, "Crypto", BTC, ETH)],
      coverage: { 2: [cov(2, "1h", "binance")], 3: [cov(3, "1h", "binance")] },
    });
    const calls = deferredBars();
    renderWorkspace();
    await waitFor(() => {
      expect(calls).toHaveLength(1);
    });
    expect(calls[0]?.args.instrumentId).toBe(2);

    await user.click(screen.getByRole("button", { name: /Instrument: BTC/ }));
    await user.click(await screen.findByRole("menuitem", { name: /ETHUSDT/ }));
    await waitFor(() => {
      expect(calls.some((c) => c.args.instrumentId === 3)).toBe(true);
    });
    const eth = calls.find((c) => c.args.instrumentId === 3);
    const btc = calls[0];
    act(() => {
      eth?.resolve(page(40));
    });
    await waitFor(() => {
      expect(screen.getByTestId("chart").dataset.instrument).toBe("3");
    });
    // The BTC answer arrives late: it is not the current request, so it is dropped.
    await act(async () => {
      btc?.resolve(page(100));
      await Promise.resolve();
    });
    const chart = screen.getByTestId("chart");
    expect(chart.dataset.instrument).toBe("3");
    expect(chart.dataset.bars).toBe("40");
  });

  it("stale older page for the previous symbol is dropped", async () => {
    const user = userEvent.setup();
    engineAnswers({
      instruments: [BTC, ETH],
      watchlists: [watchlist(1, "Crypto", BTC, ETH)],
      coverage: { 2: [cov(2, "1h", "binance")], 3: [cov(3, "1h", "binance")] },
    });
    const calls = deferredBars();
    renderWorkspace();
    await waitFor(() => {
      expect(calls).toHaveLength(1);
    });
    act(() => {
      calls[0]?.resolve(page(100, { hasMoreBefore: true }));
    });
    await screen.findByTestId("chart");
    act(() => {
      chartProps.current?.onEdge("older");
    });
    expect(calls).toHaveLength(2);
    const older = calls[1];
    expect(older?.args).toMatchObject({
      instrumentId: 2,
      before: T0,
      limit: 5000,
    });

    await user.click(screen.getByRole("button", { name: /Instrument: BTC/ }));
    await user.click(await screen.findByRole("menuitem", { name: /ETHUSDT/ }));
    await waitFor(() => {
      expect(calls.some((c) => c.args.instrumentId === 3)).toBe(true);
    });
    act(() => {
      calls.find((c) => c.args.instrumentId === 3)?.resolve(page(40));
    });
    await waitFor(() => {
      expect(screen.getByTestId("chart").dataset.instrument).toBe("3");
    });
    await act(async () => {
      older?.resolve(page(100, {}, T0 - 100 * HOUR, 900));
      await Promise.resolve();
    });
    expect(screen.getByTestId("chart").dataset.bars).toBe("40");
    // The BTC request was cancelled when ETH opened.
    expect(older?.args.signal?.aborted).toBe(true);
  });

  it("scrolling to the left edge loads one older page and keeps it", async () => {
    engineAnswers({
      instruments: [BTC],
      coverage: { 2: [cov(2, "1h", "binance")] },
    });
    const calls = deferredBars();
    renderWorkspace();
    await waitFor(() => {
      expect(calls).toHaveLength(1);
    });
    act(() => {
      calls[0]?.resolve(page(100, { hasMoreBefore: true }));
    });
    await screen.findByTestId("chart");
    act(() => {
      chartProps.current?.onEdge("older");
      chartProps.current?.onEdge("older");
      // Nothing was trimmed: there is nothing newer to fetch.
      chartProps.current?.onEdge("newer");
    });
    expect(calls).toHaveLength(2);
    expect(calls[1]?.args).toMatchObject({ before: T0, limit: 5000 });
    act(() => {
      calls[1]?.resolve(page(100, {}, T0 - 100 * HOUR, 900));
    });
    await waitFor(() => {
      expect(screen.getByTestId("chart").dataset.bars).toBe("200");
    });
    expect(screen.getByTestId("chart").dataset.first).toBe(
      String(T0 - 100 * HOUR),
    );
    // That page was the dataset's start: no more requests.
    act(() => {
      chartProps.current?.onEdge("older");
    });
    expect(calls).toHaveLength(2);
  });

  it("no blank frame between timeframes", async () => {
    const user = userEvent.setup();
    engineAnswers({
      instruments: [BTC],
      coverage: { 2: [cov(2, "1h", "binance"), cov(2, "1D", "binance")] },
    });
    const calls = deferredBars();
    const { container } = renderWorkspace();
    await waitFor(() => {
      expect(calls).toHaveLength(1);
    });
    // The very first load: the chart skeleton, labelled for assistive tech.
    expect(screen.getByRole("status", { name: "Loading bars" })).toBeTruthy();
    expect(screen.getByTestId("chart-skeleton")).toBeTruthy();
    act(() => {
      calls[0]?.resolve(page(100));
    });
    await screen.findByTestId("chart");
    expect(screen.queryByTestId("chart-skeleton")).toBeNull();

    await user.click(screen.getByRole("button", { name: "Timeframe: 1h" }));
    await user.click(await screen.findByRole("menuitemradio", { name: "1D" }));
    await waitFor(() => {
      expect(calls.some((c) => c.args.tf === "1D")).toBe(true);
    });
    // The 1h chart is still on screen, marked stale while the new bars fetch.
    const chart = screen.getByTestId("chart");
    expect(chart.dataset.tf).toBe("1h");
    expect(chart.dataset.bars).toBe("100");
    expect(
      container.querySelector(".q-asset-stage[data-stale]"),
    ).not.toBeNull();
    expect(screen.getByRole("status", { name: "Fetching bars" })).toBeTruthy();
    expect(screen.queryByTestId("chart-skeleton")).toBeNull();

    act(() => {
      calls.find((c) => c.args.tf === "1D")?.resolve(page(30));
    });
    await waitFor(() => {
      expect(screen.getByTestId("chart").dataset.tf).toBe("1D");
      expect(screen.getByTestId("chart").dataset.bars).toBe("30");
      expect(container.querySelector(".q-asset-stage[data-stale]")).toBeNull();
      expect(
        screen.queryByRole("status", { name: "Fetching bars" }),
      ).toBeNull();
    });
  });

  it("data.updated outside window does not refetch", async () => {
    engineAnswers({
      instruments: [BTC],
      coverage: { 2: [cov(2, "1h", "binance")] },
    });
    const calls = deferredBars();
    renderWorkspace();
    await waitFor(() => {
      expect(calls).toHaveLength(1);
    });
    act(() => {
      calls[0]?.resolve(page(100, { hasMoreBefore: true }));
    });
    await screen.findByTestId("chart");
    const qc = lastClient;
    if (!qc) throw new Error("no client");
    const updated = (start_ts: number, end_ts: number, extra = {}) => {
      act(() => {
        applyEvent(qc, {
          type: "data.updated",
          data: {
            instrument_id: 2,
            tf: "1h",
            source: "binance",
            start_ts,
            end_ts,
            ...extra,
          },
        });
      });
    };
    // Older than the window, and another dataset: nothing to do.
    updated(T0 - 50 * HOUR, T0 - HOUR);
    updated(T0, T0 + 10 * HOUR, { tf: "1D" });
    await act(async () => {
      await Promise.resolve();
    });
    expect(calls).toHaveLength(1);

    // Inside the window: only that range is read again, and swapped in.
    updated(T0 + 98 * HOUR, T0 + 101 * HOUR);
    await waitFor(() => {
      expect(calls).toHaveLength(2);
    });
    expect(calls[1]?.args).toMatchObject({
      instrumentId: 2,
      tf: "1h",
      source: "binance",
      start: T0 + 98 * HOUR,
      end: T0 + 101 * HOUR,
    });
    act(() => {
      calls[1]?.resolve(page(4, {}, T0 + 98 * HOUR, 7000));
    });
    await waitFor(() => {
      expect(screen.getByTestId("chart").dataset.bars).toBe("102");
    });
    expect(screen.getByTestId("chart").dataset.lastClose).toBe("7004");
  });
  it("an older page read before a trim of the front is dropped, not merged", async () => {
    engineAnswers({
      instruments: [BTC],
      coverage: { 2: [cov(2, "1h", "binance")] },
    });
    const calls = deferredBars();
    renderWorkspace();
    await waitFor(() => {
      expect(calls).toHaveLength(1);
    });
    act(() => {
      calls[0]?.resolve(
        page(20_000, { hasMoreBefore: true, hasMoreAfter: true }),
      );
    });
    await screen.findByTestId("chart");
    act(() => {
      chartProps.current?.onEdge("older");
      chartProps.current?.onEdge("newer");
    });
    expect(calls).toHaveLength(3);
    const older = calls.find((c) => c.args.before !== undefined);
    const newer = calls.find((c) => c.args.after !== undefined);
    // The newer page lands first and trims 300 bars from the front.
    act(() => {
      newer?.resolve(page(300, {}, T0 + 20_000 * HOUR, 9000));
    });
    await waitFor(() => {
      expect(screen.getByTestId("chart").dataset.first).toBe(
        String(T0 + 300 * HOUR),
      );
    });
    await act(async () => {
      older?.resolve(page(100, { hasMoreBefore: true }, T0 - 100 * HOUR, 500));
      await Promise.resolve();
    });
    const chart = screen.getByTestId("chart");
    expect(chart.dataset.bars).toBe("20000");
    expect(chart.dataset.first).toBe(String(T0 + 300 * HOUR));
    // The next scroll to the left edge reads from where the window starts now.
    act(() => {
      chartProps.current?.onEdge("older");
    });
    expect(calls.at(-1)?.args).toMatchObject({ before: T0 + 300 * HOUR });
  });
});

describe("AssetWorkspace source, layout and empty-state actions", () => {
  it("opens forecasts off even for a chart with a saved enabled toggle", async () => {
    const target = { instrumentId: BTC.id, tf: "1h" } as const;
    localStorage.setItem(
      LAYOUT_KEY,
      JSON.stringify({
        version: 1,
        state: {
          byInstrument: {
            [BTC.id]: {
              forecastOn: ["1h:binance"],
              forecastPick: [{ key: "1h:binance", id: "saved" }],
            },
          },
        },
      }),
    );
    await useLayoutStore.persist.rehydrate();
    engineAnswers({
      instruments: [BTC],
      coverage: { [BTC.id]: [cov(BTC.id, "1h", "binance")] },
    });
    fetchBars.mockResolvedValue(page(100));
    useUi.getState().openAsset(target);
    const workspace = renderWorkspace();
    await screen.findByTestId("chart");
    const forecast = () => screen.getByRole("button", { name: "Forecast" });

    expect(forecast().getAttribute("aria-pressed")).toBe("false");
    expect(apiCall.mock.calls.some(([, path]) => path === "/forecasts")).toBe(
      false,
    );
    await userEvent.click(forecast());
    expect(forecast().getAttribute("aria-pressed")).toBe("true");
    await waitFor(() => {
      expect(apiCall.mock.calls.some(([, path]) => path === "/forecasts")).toBe(
        true,
      );
    });

    act(() => {
      useUi.getState().openAsset(target);
    });
    expect(forecast().getAttribute("aria-pressed")).toBe("false");
    await userEvent.click(forecast());
    workspace.unmount();
    renderWorkspace();
    await screen.findByTestId("chart");
    expect(forecast().getAttribute("aria-pressed")).toBe("false");
    expect(
      useLayoutStore.getState().byInstrument[BTC.id]?.forecastPick,
    ).toEqual([{ key: "1h:binance", id: "saved" }]);
  });

  const twoSources = () => [
    cov(2, "1h", "binance"),
    cov(2, "1h", "import:btc.csv", {
      is_primary: false,
      volume_scope: "unknown",
    }),
  ];

  it("choosing a source calls PUT coverage/primary and refetches", async () => {
    const user = userEvent.setup();
    const rows = twoSources();
    engineAnswers({
      instruments: [BTC],
      coverage: { 2: rows },
      setPrimary: (body) => {
        for (const r of rows) r.is_primary = r.source === body.source;
        return rows;
      },
    });
    fetchBars.mockImplementation((args) =>
      Promise.resolve(page(100, { source: args.source ?? "binance" })),
    );
    renderWorkspace();
    await screen.findByTestId("chart");
    const coverageReads = () =>
      apiCall.mock.calls.filter(
        ([, path]) => path === "/instruments/{instrument_id}/coverage",
      ).length;
    const before = coverageReads();

    const drawer = screen.getByRole("complementary", { name: "Insights" });
    await user.click(
      within(drawer).getByRole("button", { name: /Source: binance/ }),
    );
    await user.click(
      await screen.findByRole("menuitemradio", { name: "import:btc.csv" }),
    );

    await waitFor(() => {
      expect(apiCall).toHaveBeenCalledWith(
        "put",
        "/instruments/{instrument_id}/coverage/primary",
        {
          path: { instrument_id: 2 },
          body: { source: "import:btc.csv", tf: "1h" },
        },
      );
    });
    // The chart reads the new primary, and coverage is read again (it now says Primary).
    await waitFor(() => {
      expect(fetchBars.mock.calls.at(-1)?.[0].source).toBe("import:btc.csv");
    });
    await waitFor(() => {
      expect(coverageReads()).toBeGreaterThan(before);
    });
    expect(
      await within(drawer).findByRole("button", {
        name: /Source: import:btc.csv/,
      }),
    ).toBeTruthy();
    await waitFor(() => {
      expect(
        within(
          within(drawer).getByRole("button", {
            name: /Source: import:btc.csv/,
          }),
        ).getByText("Primary"),
      ).toBeTruthy();
    });
  });

  it("a refused primary change keeps the chart and shows the engine's words", async () => {
    const user = userEvent.setup();
    engineAnswers({
      instruments: [BTC],
      coverage: { 2: twoSources() },
      setPrimary: () => {
        throw new Error("unused");
      },
    });
    const real = apiCall.getMockImplementation();
    apiCall.mockImplementation((method, path, opts) =>
      method === "put" && path.endsWith("/coverage/primary")
        ? Promise.reject(
            new EngineApiError(
              409,
              "coverage.busy",
              "A sync is running for this dataset.",
              "Wait for it to finish.",
            ),
          )
        : (real?.(method, path, opts) ?? Promise.reject(new Error(path))),
    );
    fetchBars.mockResolvedValue(page(100));
    renderWorkspace();
    await screen.findByTestId("chart");
    const drawer = screen.getByRole("complementary", { name: "Insights" });
    await user.click(
      within(drawer).getByRole("button", { name: /Source: binance/ }),
    );
    await user.click(
      await screen.findByRole("menuitemradio", { name: "import:btc.csv" }),
    );
    expect(
      await within(drawer).findByText("A sync is running for this dataset."),
    ).toBeTruthy();
    expect(within(drawer).getByText("Wait for it to finish.")).toBeTruthy();
    expect(
      within(drawer).getByRole("button", { name: /Source: binance/ }),
    ).toBeTruthy();
    expect(fetchBars.mock.calls.every(([a]) => a.source === "binance")).toBe(
      true,
    );
  });

  it("splitter moves by keyboard", async () => {
    const user = userEvent.setup();
    engineAnswers({
      instruments: [BTC, ETH],
      watchlists: [watchlist(1, "Crypto", BTC, ETH)],
      coverage: { 2: [cov(2, "1h", "binance")], 3: [cov(3, "1h", "binance")] },
    });
    fetchBars.mockResolvedValue(page(100));
    renderWorkspace();
    await screen.findByTestId("chart");

    const splitter = screen.getByRole("separator", {
      name: "Resize insights panel",
    });
    expect(splitter.getAttribute("aria-orientation")).toBe("vertical");
    expect(splitter.getAttribute("aria-valuenow")).toBe("360");
    expect(splitter.getAttribute("aria-valuemin")).toBe("280");
    expect(splitter.getAttribute("aria-valuemax")).toBe("520");
    expect(splitter.tabIndex).toBe(0);

    splitter.focus();
    await user.keyboard("{ArrowLeft}");
    expect(splitter.getAttribute("aria-valuenow")).toBe("376");
    await user.keyboard("{ArrowRight}{ArrowRight}");
    expect(splitter.getAttribute("aria-valuenow")).toBe("344");
    await user.keyboard("{Home}");
    expect(splitter.getAttribute("aria-valuenow")).toBe("280");
    await user.keyboard("{ArrowRight}");
    expect(splitter.getAttribute("aria-valuenow")).toBe("280");
    await user.keyboard("{End}");
    expect(splitter.getAttribute("aria-valuenow")).toBe("520");
    await user.keyboard("{ArrowLeft}");
    expect(splitter.getAttribute("aria-valuenow")).toBe("520");
    await user.keyboard("{ArrowRight}");
    expect(splitter.getAttribute("aria-valuenow")).toBe("504");

    // Stored for this instrument only.
    const stored = JSON.parse(localStorage.getItem(LAYOUT_KEY) ?? "{}") as {
      state: { byInstrument: Record<string, { drawerWidth: number }> };
    };
    expect(stored.state.byInstrument["2"]?.drawerWidth).toBe(504);
    expect(stored.state.byInstrument["3"]).toBeUndefined();

    await user.click(screen.getByRole("button", { name: /Instrument: BTC/ }));
    await user.click(await screen.findByRole("menuitem", { name: /ETHUSDT/ }));
    await waitFor(() => {
      expect(
        screen
          .getByRole("separator", { name: "Resize insights panel" })
          .getAttribute("aria-valuenow"),
      ).toBe("360");
    });
  });

  it("the drawer splitter follows a pointer drag", async () => {
    engineAnswers({
      instruments: [BTC],
      coverage: { 2: [cov(2, "1h", "binance")] },
    });
    fetchBars.mockResolvedValue(page(100));
    const { container } = renderWorkspace();
    await screen.findByTestId("chart");
    const body = container.querySelector<HTMLElement>(".q-asset-body");
    if (!body) throw new Error("no body");
    body.getBoundingClientRect = () =>
      ({
        left: 0,
        right: 1000,
        top: 0,
        bottom: 600,
        width: 1000,
        height: 600,
      }) as DOMRect;
    const splitter = screen.getByRole("separator", {
      name: "Resize insights panel",
    });
    fireEvent.pointerDown(splitter, {
      clientX: 640,
      clientY: 100,
      pointerId: 1,
    });
    fireEvent.pointerMove(splitter, {
      clientX: 580,
      clientY: 100,
      pointerId: 1,
    });
    expect(splitter.getAttribute("aria-valuenow")).toBe("420");
    fireEvent.pointerMove(splitter, {
      clientX: 100,
      clientY: 100,
      pointerId: 1,
    });
    expect(splitter.getAttribute("aria-valuenow")).toBe("520");
    fireEvent.pointerUp(splitter, { clientX: 100, clientY: 100, pointerId: 1 });
    fireEvent.pointerMove(splitter, {
      clientX: 900,
      clientY: 100,
      pointerId: 1,
    });
    expect(splitter.getAttribute("aria-valuenow")).toBe("520");
  });

  it("closing the drawer is remembered for that instrument", async () => {
    const user = userEvent.setup();
    engineAnswers({
      instruments: [BTC],
      coverage: { 2: [cov(2, "1h", "binance")] },
    });
    fetchBars.mockResolvedValue(page(100));
    renderWorkspace();
    await screen.findByTestId("chart");
    await user.click(screen.getByRole("button", { name: "Close insights" }));
    cleanup();
    renderWorkspace();
    await screen.findByTestId("chart");
    expect(
      screen
        .getByRole("button", { name: /^Insights/ })
        .getAttribute("aria-expanded"),
    ).toBe("false");
  });

  it("empty-state sync posts /sync; offline shows OfflineBlocked", async () => {
    const user = userEvent.setup();
    const sync = vi
      .fn<(body: unknown) => Promise<unknown>>()
      .mockRejectedValueOnce(
        new EngineApiError(
          409,
          "network.blocked",
          "Offline mode is on, so nothing was fetched.",
          "Switch to Sync mode to fetch bars.",
        ),
      )
      .mockResolvedValue({ task_ids: ["t1"], skipped: [] });
    engineAnswers({ instruments: [BTC], coverage: {}, sync });
    renderWorkspace();

    await user.click(
      await screen.findByRole("button", { name: "Sync 1h for BTCUSDT" }),
    );
    expect(apiCall).toHaveBeenCalledWith("post", "/sync", {
      body: { instrument_ids: [2], timeframes: ["1h"] },
    });
    // Offline: what blocked it, and the way out.
    const alert = await screen.findByRole("alert");
    expect(alert.textContent).toContain(
      "Offline mode is on, so nothing was fetched.",
    );
    expect(alert.textContent).toContain("Switch to Sync mode to fetch bars.");
    await user.click(
      screen.getByRole("button", { name: "Switch to Sync mode" }),
    );
    await waitFor(() => {
      expect(sync).toHaveBeenCalledTimes(2);
    });
    expect(await screen.findByRole("status")).toBeTruthy();
    expect(screen.getByRole("status").textContent).toContain("Sync");
  });

  it("empty-state sync uses the timeframe on screen, not the settings default", async () => {
    const user = userEvent.setup();
    const sync = vi
      .fn<(body: unknown) => Promise<unknown>>()
      .mockResolvedValue({ task_ids: ["t1"], skipped: [] });
    engineAnswers({
      instruments: [BTC],
      coverage: { 2: [cov(2, "1D", "binance", { bar_count: 0 })] },
      settings: { default_tf: "1h" },
      sync,
    });
    fetchBars.mockResolvedValue(page(0));
    renderWorkspace();
    await user.click(
      await screen.findByRole("button", { name: "Sync 1D for BTCUSDT" }),
    );
    expect(sync).toHaveBeenCalledWith({
      instrument_ids: [2],
      timeframes: ["1D"],
    });
  });

  it("empty-state import opens Data, Import with the instrument", async () => {
    const user = userEvent.setup();
    engineAnswers({ instruments: [BTC], coverage: {} });
    renderWorkspace();
    await user.click(
      await screen.findByRole("button", { name: "Import a file" }),
    );
    expect(useUi.getState().screen).toBe("data");
    expect(useDataTab.getState().tab).toBe("import");
    expect(useDataTab.getState().preset).toEqual({ instrumentId: 2 });
  });

  it("an empty dataset loads its first page when the engine says it has bars", async () => {
    engineAnswers({
      instruments: [BTC],
      coverage: { 2: [cov(2, "1h", "binance", { bar_count: 0 })] },
    });
    fetchBars.mockResolvedValueOnce(page(0)).mockResolvedValue(page(10));
    renderWorkspace();
    await screen.findByText(
      "No bars yet — Sync 1h for BTCUSDT or Import a file",
    );
    const qc = lastClient;
    if (!qc) throw new Error("no client");
    act(() => {
      applyEvent(qc, {
        type: "data.updated",
        data: {
          instrument_id: 2,
          tf: "1h",
          source: "binance",
          start_ts: T0,
          end_ts: T0 + 9 * HOUR,
        },
      });
    });
    expect((await screen.findByTestId("chart")).dataset.bars).toBe("10");
  });

  it("a dataset that appears after a sync loads its first page", async () => {
    const answers: Answers = { instruments: [BTC], coverage: {} };
    engineAnswers(answers);
    fetchBars.mockResolvedValue(page(10));
    renderWorkspace();
    await screen.findByText(
      "No bars yet — Sync 1h for BTCUSDT or Import a file",
    );
    answers.coverage[2] = [cov(2, "1h", "binance", { bar_count: 10 })];
    const qc = lastClient;
    if (!qc) throw new Error("no client");
    act(() => {
      applyEvent(qc, {
        type: "data.updated",
        data: {
          instrument_id: 2,
          tf: "1h",
          source: "binance",
          start_ts: T0,
          end_ts: T0 + 9 * HOUR,
        },
      });
    });
    expect((await screen.findByTestId("chart")).dataset.bars).toBe("10");
  });

  it("another empty dataset after a sync gets a fresh, enabled Sync button", async () => {
    const user = userEvent.setup();
    engineAnswers({
      instruments: [BTC, ETH],
      watchlists: [watchlist(1, "Crypto", BTC, ETH)],
      coverage: {},
    });
    renderWorkspace();
    await user.click(
      await screen.findByRole("button", { name: "Sync 1h for BTCUSDT" }),
    );
    expect(await screen.findByRole("status")).toBeTruthy();
    // Queued is not final: the button is usable again for another try.
    expect(
      screen
        .getByRole("button", { name: "Sync 1h for BTCUSDT" })
        .hasAttribute("disabled"),
    ).toBe(false);

    await user.click(screen.getByRole("button", { name: /Instrument: BTC/ }));
    await user.click(await screen.findByRole("menuitem", { name: /ETHUSDT/ }));
    const eth = await screen.findByRole("button", {
      name: "Sync 1h for ETHUSDT",
    });
    expect(eth.hasAttribute("disabled")).toBe(false);
    expect(screen.queryByRole("status")).toBeNull();
  });

  it("an offline refusal on one dataset does not show on another", async () => {
    const user = userEvent.setup();
    engineAnswers({
      instruments: [BTC, ETH],
      watchlists: [watchlist(1, "Crypto", BTC, ETH)],
      coverage: {},
      sync: () =>
        Promise.reject(
          new EngineApiError(
            409,
            "network.blocked",
            "Offline mode is on, so nothing was fetched.",
            "Switch to Sync mode to fetch bars.",
          ),
        ),
    });
    renderWorkspace();
    await user.click(
      await screen.findByRole("button", { name: "Sync 1h for BTCUSDT" }),
    );
    await screen.findByRole("button", { name: "Switch to Sync mode" });

    await user.click(screen.getByRole("button", { name: /Instrument: BTC/ }));
    await user.click(await screen.findByRole("menuitem", { name: /ETHUSDT/ }));
    await screen.findByRole("button", { name: "Sync 1h for ETHUSDT" });
    expect(
      screen.queryByRole("button", { name: "Switch to Sync mode" }),
    ).toBeNull();
    expect(screen.queryByRole("alert")).toBeNull();
  });

  it("the timeframe menu lists every timeframe and marks the ones not synced", async () => {
    const user = userEvent.setup();
    engineAnswers({
      instruments: [BTC],
      coverage: { 2: [cov(2, "1h", "binance"), cov(2, "1D", "binance")] },
    });
    fetchBars.mockResolvedValue(page(100));
    renderWorkspace();
    await screen.findByTestId("chart");
    await user.click(screen.getByRole("button", { name: "Timeframe: 1h" }));
    const menu = await screen.findByRole("menu");
    const items = within(menu).getAllByRole("menuitemradio");
    expect(items.map((i) => i.textContent)).toEqual([
      "1mNot synced",
      "5mNot synced",
      "15mNot synced",
      "30mNot synced",
      "1h",
      "4hNot synced",
      "1D",
      "1WNot synced",
      "1MNot synced",
    ]);
  });

  it("picking a timeframe with no data offers to sync it", async () => {
    const user = userEvent.setup();
    engineAnswers({
      instruments: [BTC],
      coverage: { 2: [cov(2, "1h", "binance")] },
    });
    fetchBars.mockResolvedValue(page(100));
    renderWorkspace();
    await screen.findByTestId("chart");
    await user.click(screen.getByRole("button", { name: "Timeframe: 1h" }));
    await user.click(await screen.findByRole("menuitemradio", { name: /^4h/ }));
    expect(
      await screen.findByRole("button", { name: "Timeframe: 4h" }),
    ).toBeTruthy();
    await user.click(
      await screen.findByRole("button", { name: "Sync 4h for BTCUSDT" }),
    );
    expect(apiCall).toHaveBeenCalledWith("post", "/sync", {
      body: { instrument_ids: [2], timeframes: ["4h"] },
    });
  });

  it("an unsynced timeframe picked for one symbol does not follow to the next", async () => {
    const user = userEvent.setup();
    engineAnswers({
      instruments: [BTC, ETH],
      watchlists: [watchlist(1, "Crypto", BTC, ETH)],
      coverage: {
        2: [cov(2, "1h", "binance")],
        3: [cov(3, "1h", "binance")],
      },
    });
    fetchBars.mockResolvedValue(page(100));
    renderWorkspace();
    await screen.findByTestId("chart");
    await user.click(screen.getByRole("button", { name: "Timeframe: 1h" }));
    await user.click(await screen.findByRole("menuitemradio", { name: /^4h/ }));
    await screen.findByRole("button", { name: "Sync 4h for BTCUSDT" });
    await user.click(screen.getByRole("button", { name: /Instrument: BTC/ }));
    await user.click(await screen.findByRole("menuitem", { name: /ETHUSDT/ }));
    expect(
      await screen.findByRole("button", { name: "Timeframe: 1h" }),
    ).toBeTruthy();
  });

  it("in Sync mode the open chart is followed and says so", async () => {
    engineAnswers({
      instruments: [BTC],
      coverage: { 2: [cov(2, "1h", "binance")] },
      settings: { network_mode: "sync" },
    });
    fetchBars.mockResolvedValue(page(100));
    renderWorkspace();
    await screen.findByTestId("chart");
    expect(await screen.findByText("Auto-sync")).toBeTruthy();
    await waitFor(() => {
      expect(apiCall).toHaveBeenCalledWith("post", "/sync", {
        body: { instrument_ids: [2], timeframes: ["1h"], follow: true },
      });
    });
  });

  it("offline, the open chart is not followed", async () => {
    engineAnswers({
      instruments: [BTC],
      coverage: { 2: [cov(2, "1h", "binance")] },
    });
    fetchBars.mockResolvedValue(page(100));
    renderWorkspace();
    await screen.findByTestId("chart");
    expect(screen.queryByText("Auto-sync")).toBeNull();
    expect(
      apiCall.mock.calls.some(([m, p]) => m === "post" && p === "/sync"),
    ).toBe(false);
  });

  it("Reload chart reads the chart again from local data and rebuilds it", async () => {
    const user = userEvent.setup();
    engineAnswers({
      instruments: [BTC],
      coverage: { 2: [cov(2, "1h", "binance")] },
    });
    const calls = deferredBars();
    renderWorkspace();
    await waitFor(() => {
      expect(calls).toHaveLength(1);
    });
    act(() => {
      calls[0]?.resolve(page(100, { hasMoreBefore: true }));
    });
    await screen.findByTestId("chart");
    // Scroll back once: the window grows to 150 bars.
    act(() => {
      chartProps.current?.onEdge("older");
    });
    act(() => {
      calls[1]?.resolve(page(50, { hasMoreBefore: true }, T0 - 50 * HOUR));
    });
    await waitFor(() => {
      expect(screen.getByTestId("chart").dataset.bars).toBe("150");
    });
    const coverageReads = () =>
      apiCall.mock.calls.filter(
        ([, path]) => path === "/instruments/{instrument_id}/coverage",
      ).length;
    const before = coverageReads();

    await user.click(screen.getByRole("button", { name: "Reload chart" }));
    await waitFor(() => {
      expect(calls).toHaveLength(3);
    });
    expect(calls[2]?.args).toMatchObject({
      instrumentId: 2,
      tf: "1h",
      source: "binance",
    });
    expect(calls[2]?.args.before).toBeUndefined();
    // The old chart stays up until the fresh read lands.
    expect(screen.getByTestId("chart").dataset.bars).toBe("150");
    act(() => {
      calls[2]?.resolve(page(120, { hasMoreBefore: true }, T0, 500));
    });
    await waitFor(() => {
      expect(screen.getByTestId("chart").dataset.bars).toBe("120");
    });
    expect(coverageReads()).toBeGreaterThan(before);
  });

  it("a provider dataset still on its first sync is not called an import", async () => {
    engineAnswers({
      instruments: [BTC],
      coverage: { 2: [cov(2, "1h", "binance", { last_synced_at: null })] },
    });
    fetchBars.mockResolvedValue(page(100));
    renderWorkspace();
    await screen.findByTestId("chart");
    const drawer = screen.getByRole("complementary", { name: "Insights" });
    expect(within(drawer).getByText("Not synced yet")).toBeTruthy();
    expect(within(drawer).queryByText(/Imported from a file/)).toBeNull();
  });

  it("searches and sorts watchlist symbols within their lists", async () => {
    const user = userEvent.setup();
    engineAnswers({
      instruments: [ETH, ACME, BTC, { ...ACME, id: 6, symbol: "UNLISTED" }],
      watchlists: [
        watchlist(1, "Crypto", ETH, BTC),
        watchlist(2, "Focus", BTC, ACME),
        watchlist(3, "Empty"),
      ],
      coverage: {
        [BTC.id]: [cov(BTC.id, "1h", "binance")],
        [ETH.id]: [cov(ETH.id, "1h", "binance")],
        [ACME.id]: [cov(ACME.id, "1h", "alpaca")],
      },
    });
    useUi.getState().setAssetInstrument(BTC.id);
    fetchBars.mockResolvedValue(page(100));
    renderWorkspace();
    await screen.findByTestId("chart");

    const trigger = screen.getByRole("button", { name: "Instrument: BTCUSDT" });
    await user.click(trigger);
    const search = screen.getByRole("searchbox", {
      name: "Search watchlist symbols",
    });
    const crypto = await screen.findByRole("group", { name: "Crypto" });
    const focus = screen.getByRole("group", { name: "Focus" });
    const symbols = () =>
      screen
        .getAllByRole("menuitem")
        .map((item) => item.firstElementChild?.textContent);
    expect(document.activeElement).toBe(search);
    expect(symbols()).toEqual(["BTCUSDT", "ETHUSDT", "ACME", "BTCUSDT"]);
    expect(screen.queryByRole("group", { name: "Empty" })).toBeNull();
    for (const group of [crypto, focus]) {
      expect(
        within(group)
          .getByRole("menuitem", { name: /^BTCUSDT/ })
          .getAttribute("aria-current"),
      ).toBe("true");
    }

    await user.tab();
    expect(document.activeElement).toBe(
      screen.getByRole("button", { name: "Sort symbols Z to A" }),
    );
    await user.keyboard("{Enter}");
    expect(symbols()).toEqual(["ETHUSDT", "BTCUSDT", "BTCUSDT", "ACME"]);
    await user.tab({ shift: true });
    await user.keyboard("{ArrowDown}{ArrowDown}{ArrowDown}");
    expect(document.activeElement).toBe(
      within(focus).getByRole("menuitem", { name: /^BTCUSDT/ }),
    );
    await user.tab();
    expect(document.activeElement).toBe(search);
    await user.type(search, "Acme Corp");
    expect(symbols()).toEqual(["ACME"]);
    expect(screen.queryByRole("group", { name: "Crypto" })).toBeNull();
    await user.clear(search);
    await user.type(search, "unlisted");
    expect(screen.queryAllByRole("menuitem")).toEqual([]);
    expect(
      screen.getByText("No watchlist symbols match your search"),
    ).toBeTruthy();
    await user.clear(search);
    await user.type(search, "eth/usdt");
    expect(symbols()).toEqual(["ETHUSDT"]);
    await user.keyboard("{ArrowDown}{Enter}");
    expect(
      await screen.findByRole("button", { name: "Instrument: ETHUSDT" }),
    ).toBeTruthy();
  });

  it("shows an empty picker when the library has no watchlist members", async () => {
    const user = userEvent.setup();
    engineAnswers({ instruments: [BTC], coverage: {} });
    renderWorkspace();

    await user.click(
      await screen.findByRole("button", { name: "Instrument: BTCUSDT" }),
    );
    expect(
      await screen.findByText("Add a symbol to a watchlist to select it here"),
    ).toBeTruthy();
    expect(screen.queryAllByRole("menuitem")).toEqual([]);
  });

  it("selection survives leaving and returning to Asset", async () => {
    const user = userEvent.setup();
    engineAnswers({
      instruments: [BTC, ETH],
      watchlists: [watchlist(1, "Crypto", BTC, ETH)],
      coverage: {
        2: [cov(2, "1h", "binance")],
        3: [cov(3, "1h", "binance"), cov(3, "1D", "binance")],
      },
    });
    fetchBars.mockResolvedValue(page(100));
    renderWorkspace();
    await screen.findByTestId("chart");
    const symbolPicker = screen.getByRole("button", {
      name: "Instrument: BTCUSDT",
    });
    expect(symbolPicker.textContent).toBe("BTCUSDT");
    await user.click(symbolPicker);
    const bitcoinOption = await screen.findByRole("menuitem", {
      name: /BTCUSDT/,
    });
    expect(within(bitcoinOption).getByText("BTC in USDT")).toBeTruthy();
    await user.click(await screen.findByRole("menuitem", { name: /ETHUSDT/ }));
    await user.click(
      await screen.findByRole("button", { name: "Timeframe: 1h" }),
    );
    await user.click(await screen.findByRole("menuitemradio", { name: "1D" }));
    await screen.findByRole("button", { name: "Timeframe: 1D" });

    // Leave the screen (it unmounts) and come back.
    cleanup();
    renderWorkspace();
    expect(
      await screen.findByRole("button", { name: /Instrument: ETHUSDT/ }),
    ).toBeTruthy();
    expect(
      await screen.findByRole("button", { name: "Timeframe: 1D" }),
    ).toBeTruthy();
    expect(useUi.getState().assetInstrumentId).toBe(3);
    expect(useUi.getState().assetTf).toBe("1D");
  });
});

describe("AssetWorkspace opened from Data at a dataset and time", () => {
  it("a non-primary source is viewed without PUT coverage/primary", async () => {
    engineAnswers({
      instruments: [BTC],
      coverage: {
        2: [
          cov(2, "1h", "binance"),
          cov(2, "1h", "import:btc.csv", { is_primary: false }),
        ],
      },
    });
    fetchBars.mockResolvedValue(page(100));
    useUi
      .getState()
      .openAsset({ instrumentId: 2, tf: "1h", source: "import:btc.csv" });
    renderWorkspace();
    await screen.findByTestId("chart");
    expect(fetchBars.mock.calls[0]?.[0]).toMatchObject({
      instrumentId: 2,
      tf: "1h",
      source: "import:btc.csv",
    });
    expect(
      (apiCall.mock.calls as [string, string][]).some(
        ([m, p]) => m === "put" || p.endsWith("/coverage/primary"),
      ),
    ).toBe(false);
  });

  it("an old ts outside the latest 5000 bars lands centred with both edges loadable", async () => {
    engineAnswers({
      instruments: [BTC],
      coverage: { 2: [cov(2, "1h", "binance", { bar_count: 20_000 })] },
    });
    const calls = deferredBars();
    const OLD = T0 - 10_000 * HOUR;
    useUi
      .getState()
      .openAsset({ instrumentId: 2, tf: "1h", source: "binance", ts: OLD });
    renderWorkspace();
    await waitFor(() => {
      expect(calls).toHaveLength(1);
    });
    // The latest page first (the request it is keyed under), then a read around the bar.
    act(() => {
      calls[0]?.resolve(page(5000, { hasMoreBefore: true }));
    });
    await waitFor(() => {
      expect(calls).toHaveLength(2);
    });
    const around = calls[1];
    expect(around?.args).toMatchObject({
      instrumentId: 2,
      tf: "1h",
      source: "binance",
      start: OLD - 2500 * HOUR,
      limit: 5000,
    });
    expect(around?.args.end).toBeGreaterThan(OLD);
    expect(around?.args.before).toBeUndefined();
    act(() => {
      around?.resolve(
        page(
          5000,
          { hasMoreBefore: true, hasMoreAfter: true },
          OLD - 2500 * HOUR,
          900,
        ),
      );
    });
    await waitFor(() => {
      expect(screen.getByTestId("chart").dataset.first).toBe(
        String(OLD - 2500 * HOUR),
      );
    });
    // The chart is asked to centre on the bar, once the window holds it.
    await waitFor(() => {
      expect(chartProps.current?.focus?.ts).toBe(OLD);
    });
    const win = chartProps.current?.win;
    expect(win?.hasMoreBefore).toBe(true);
    expect(win?.hasMoreAfter).toBe(true);
    // R12: display times strictly increasing across the new window.
    const shown = win?.tsDisplay ?? new Float64Array();
    for (let i = 1; i < shown.length; i++)
      expect(shown[i] ?? 0).toBeGreaterThan(shown[i - 1] ?? 0);
    expect(useUi.getState().assetFocus).toBeNull();

    // Both edges still load lazily.
    act(() => {
      chartProps.current?.onEdge("older");
      chartProps.current?.onEdge("newer");
    });
    expect(calls).toHaveLength(4);
    expect(calls[2]?.args).toMatchObject({ before: OLD - 2500 * HOUR });
    expect(calls[3]?.args).toMatchObject({ after: OLD + 2499 * HOUR });
    act(() => {
      calls[3]?.resolve(
        page(100, { hasMoreAfter: true }, OLD + 2500 * HOUR, 5000),
      );
    });
    await waitFor(() => {
      expect(screen.getByTestId("chart").dataset.bars).toBe("5100");
    });
  });

  it("the read around a ts is dropped when another dataset opens first", async () => {
    const user = userEvent.setup();
    engineAnswers({
      instruments: [BTC],
      coverage: { 2: [cov(2, "1h", "binance"), cov(2, "1D", "binance")] },
    });
    const calls = deferredBars();
    const OLD = T0 - 10_000 * HOUR;
    useUi
      .getState()
      .openAsset({ instrumentId: 2, tf: "1h", source: "binance", ts: OLD });
    renderWorkspace();
    await waitFor(() => {
      expect(calls).toHaveLength(1);
    });
    act(() => {
      calls[0]?.resolve(page(5000, { hasMoreBefore: true }));
    });
    await waitFor(() => {
      expect(calls).toHaveLength(2);
    });
    const around = calls[1];
    await user.click(screen.getByRole("button", { name: "Timeframe: 1h" }));
    await user.click(await screen.findByRole("menuitemradio", { name: "1D" }));
    await waitFor(() => {
      expect(calls.some((c) => c.args.tf === "1D")).toBe(true);
    });
    act(() => {
      calls.find((c) => c.args.tf === "1D")?.resolve(page(40));
    });
    await waitFor(() => {
      expect(screen.getByTestId("chart").dataset.tf).toBe("1D");
    });
    expect(around?.args.signal?.aborted).toBe(true);
    await act(async () => {
      around?.resolve(page(5000, { hasMoreBefore: true }, OLD - 2500 * HOUR));
      await Promise.resolve();
    });
    expect(screen.getByTestId("chart").dataset.bars).toBe("40");
    expect(chartProps.current?.focus ?? null).toBeNull();
  });

  it("an issue inside the window is focused without another read", async () => {
    engineAnswers({
      instruments: [BTC],
      coverage: { 2: [cov(2, "1h", "binance")] },
    });
    fetchBars.mockResolvedValue(page(100));
    useUi.getState().openAsset({
      instrumentId: 2,
      tf: "1h",
      source: "binance",
      ts: T0 + 40 * HOUR,
    });
    renderWorkspace();
    await waitFor(() => {
      expect(chartProps.current?.focus?.ts).toBe(T0 + 40 * HOUR);
    });
    expect(fetchBars).toHaveBeenCalledTimes(1);
  });

  it("centres on the nearest bar when the read around the ts starts after it", async () => {
    // An equity gap reported at Monday 09:30 viewed in regular hours: the weekend lies
    // beyond the read's start, so its first bar is later than the ts.
    engineAnswers({
      instruments: [BTC],
      coverage: { 2: [cov(2, "1h", "binance", { bar_count: 20_000 })] },
    });
    const calls = deferredBars();
    const OLD = T0 - 10_000 * HOUR;
    useUi
      .getState()
      .openAsset({ instrumentId: 2, tf: "1h", source: "binance", ts: OLD });
    renderWorkspace();
    await waitFor(() => {
      expect(calls).toHaveLength(1);
    });
    act(() => {
      calls[0]?.resolve(page(5000, { hasMoreBefore: true }));
    });
    await waitFor(() => {
      expect(calls).toHaveLength(2);
    });
    act(() => {
      calls[1]?.resolve(
        page(
          5000,
          { hasMoreBefore: true, hasMoreAfter: true },
          OLD + 65 * HOUR,
        ),
      );
    });
    await waitFor(() => {
      expect(chartProps.current?.focus?.ts).toBe(OLD);
    });
    expect(screen.getByTestId("chart").dataset.first).toBe(
      String(OLD + 65 * HOUR),
    );
    expect(useUi.getState().assetFocus).toBeNull();
    // Settled: no further reads around it.
    expect(calls).toHaveLength(2);
  });
  describe("indicators", () => {
    function withSma() {
      useLayoutStore.getState().update(2, {
        indicators: [{ id: "sma", params: { n: 20 } }],
      });
    }

    it("workspace_passes_selection_and_result_to_chart", async () => {
      engineAnswers({
        instruments: [BTC],
        coverage: { 2: [cov(2, "1h", "binance")] },
      });
      fetchBars.mockResolvedValue(page(100));
      withSma();
      renderWorkspace();

      await waitFor(() => {
        expect(chartProps.current?.indicators?.result).toBeTruthy();
      });
      const ind = chartProps.current?.indicators;
      expect(ind?.items.map((i) => i.key)).toEqual(["sma(n=20)"]);
      expect(ind?.items[0]?.label).toBe("SMA (20)");
      expect(ind?.defs.map((d) => d.id)).toEqual(["sma", "vwap"]);
      expect(ind?.result?.ts.length).toBe(100);
      // The window's own range, under the sessions the bars were read with.
      expect(fetchIndicators.mock.calls[0]?.[0]).toMatchObject({
        instrumentId: 2,
        tf: "1h",
        source: "binance",
        sessions: "all",
        start: T0,
        end: T0 + 99 * HOUR,
        specs: [{ id: "sma", params: { n: 20 } }],
      });
      expect(apiCall).toHaveBeenCalledWith(
        "post",
        "/analysis/series",
        expect.anything(),
      );
      expect(chartProps.current?.onIndicatorsMisaligned).toBeTypeOf("function");
    });

    it("does_not_request_time_of_day_relative_volume_on_crypto_1m", async () => {
      const relvol: IndicatorDef = {
        ...REGISTRY[0],
        id: "relvol_tod",
        family: "volume",
        cluster: "volume_flow",
        label: "Relative volume (time of day)",
        needs_volume: true,
      } as IndicatorDef;
      engineAnswers({
        instruments: [BTC],
        coverage: { 2: [cov(2, "1m", "binance")] },
        indicators: [...REGISTRY, relvol],
      });
      fetchBars.mockResolvedValue(page(100));
      useUi
        .getState()
        .openAsset({ instrumentId: 2, tf: "1m", source: "binance" });
      useLayoutStore.getState().update(2, {
        indicators: [
          { id: "sma", params: { n: 20 } },
          { id: "relvol_tod", params: { n: 20 } },
        ],
      });
      renderWorkspace();
      await waitFor(() => {
        expect(chartProps.current?.indicators?.result).toBeTruthy();
      });
      expect(fetchIndicators.mock.calls[0]?.[0]).toMatchObject({
        specs: [{ id: "sma", params: { n: 20 } }],
      });
      // Kept in the saved selection, so it is back at 5m.
      expect(
        useLayoutStore.getState().byInstrument[2]?.indicators,
      ).toHaveLength(2);
    });

    it("adds an indicator from the toolbar and saves it for the instrument", async () => {
      engineAnswers({
        instruments: [BTC],
        coverage: { 2: [cov(2, "1h", "binance")] },
      });
      fetchBars.mockResolvedValue(page(100));
      const user = userEvent.setup();
      renderWorkspace();
      await screen.findByTestId("chart");
      expect(fetchIndicators).not.toHaveBeenCalled();

      await user.click(
        await screen.findByRole("button", { name: "Indicators" }),
      );
      await user.click(screen.getByRole("menuitem", { name: /^SMA/ }));

      await waitFor(() => {
        expect(chartProps.current?.indicators?.result).toBeTruthy();
      });
      expect(useLayoutStore.getState().byInstrument[2]?.indicators).toEqual([
        { id: "sma", params: { n: 20 } },
      ]);
      expect(
        screen.getByRole("button", { name: "Indicators: 1" }),
      ).toBeTruthy();
    });

    describe("structure", () => {
      const LEVEL = {
        price: 118.2,
        band_low: 118,
        band_high: 118.4,
        touches: 4,
        first_ts: T0,
        last_ts: T0 + HOUR,
        side: "support",
        tests: 3,
        held: 2,
        broke: 1,
      };
      const levelCalls = () =>
        apiCall.mock.calls.filter(([, path]) => path === "/analysis/levels");

      it("structure_is_off_until_toggled_then_asks_for_levels_and_saves_it_per_dataset", async () => {
        engineAnswers({
          instruments: [BTC],
          coverage: { 2: [cov(2, "1h", "binance")] },
          levels: { ...EMPTY_LEVELS, levels: [LEVEL] },
        });
        fetchBars.mockResolvedValue(page(100));
        // A swing instance on the chart: its k is the pivot distance asked for.
        useLayoutStore.getState().update(2, {
          indicators: [{ id: "swing", params: { k: 3 } }],
        });
        const user = userEvent.setup();
        renderWorkspace();
        await screen.findByTestId("chart");
        const toggle = await screen.findByRole("button", { name: "Structure" });
        expect(toggle.getAttribute("aria-pressed")).toBe("false");
        expect(levelCalls()).toHaveLength(0);
        expect(chartProps.current?.levels ?? null).toBeNull();

        await user.click(toggle);
        await waitFor(() => {
          expect(chartProps.current?.levels?.items).toEqual([LEVEL]);
        });
        expect(levelCalls()).toHaveLength(1);
        expect(levelCalls()[0]?.[2]).toMatchObject({
          body: {
            instrument_id: 2,
            tf: "1h",
            source: "binance",
            start: T0,
            end: T0 + 99 * HOUR,
            k: 3,
          },
        });
        expect(chartProps.current?.levels?.key).toBe(
          chartProps.current?.win.key,
        );
        expect(useLayoutStore.getState().byInstrument[2]?.structure).toEqual([
          "1h:binance",
        ]);
        expect(
          screen
            .getByRole("button", { name: "Structure" })
            .getAttribute("aria-pressed"),
        ).toBe("true");

        // Off again: the lines go, and nothing more is asked.
        await user.click(screen.getByRole("button", { name: "Structure" }));
        await waitFor(() => {
          expect(chartProps.current?.levels ?? null).toBeNull();
        });
        expect(levelCalls()).toHaveLength(1);
        expect(useLayoutStore.getState().byInstrument[2]?.structure).toEqual(
          [],
        );
      });

      it("structure_uses_k_5_without_a_swing_instance", async () => {
        engineAnswers({
          instruments: [BTC],
          coverage: { 2: [cov(2, "1h", "binance")] },
        });
        fetchBars.mockResolvedValue(page(100));
        useLayoutStore.getState().update(2, { structure: ["1h:binance"] });
        renderWorkspace();
        await waitFor(() => {
          expect(levelCalls()).toHaveLength(1);
        });
        expect(levelCalls()[0]?.[2]).toMatchObject({ body: { k: 5 } });
      });
    });

    describe("patterns", () => {
      const DETECTION = {
        id: "double_top:1",
        kind: "double_top",
        start_ts: T0,
        end_ts: T0 + 30 * HOUR,
        confirmed_ts: null,
        status: "unconfirmed",
        direction: "down",
        points: [],
        neckline: null,
        outcome: null,
        favourable_atr: null,
        adverse_atr: null,
        detail: {},
      };
      const patternCalls = () =>
        apiCall.mock.calls.filter(([, path]) => path === "/analysis/patterns");

      it("patterns_are_off_until_toggled_then_ask_for_patterns_and_save_it_per_dataset", async () => {
        engineAnswers({
          instruments: [BTC],
          coverage: { 2: [cov(2, "1h", "binance")] },
          patterns: { ...EMPTY_PATTERNS, detections: [DETECTION] },
        });
        fetchBars.mockResolvedValue(page(100));
        useLayoutStore.getState().update(2, {
          indicators: [{ id: "swing", params: { k: 3 } }],
        });
        const user = userEvent.setup();
        renderWorkspace();
        await screen.findByTestId("chart");
        const toggle = await screen.findByRole("button", { name: "Patterns" });
        expect(toggle.getAttribute("aria-pressed")).toBe("false");
        expect(patternCalls()).toHaveLength(0);
        expect(chartProps.current?.patterns ?? null).toBeNull();

        await user.click(toggle);
        await waitFor(() => {
          expect(chartProps.current?.patterns?.items).toEqual([DETECTION]);
        });
        expect(patternCalls()).toHaveLength(1);
        expect(patternCalls()[0]?.[2]).toMatchObject({
          body: {
            instrument_id: 2,
            tf: "1h",
            source: "binance",
            start: T0,
            end: T0 + 99 * HOUR,
            k: 3,
            horizon: 20,
          },
        });
        expect(chartProps.current?.patterns?.key).toBe(
          chartProps.current?.win.key,
        );
        expect(useLayoutStore.getState().byInstrument[2]?.patterns).toEqual([
          "1h:binance",
        ]);
        // Structure is its own toggle: levels were never asked for.
        expect(
          apiCall.mock.calls.filter(([, path]) => path === "/analysis/levels"),
        ).toHaveLength(0);

        // Off again: the drawings go, and nothing more is asked.
        await user.click(screen.getByRole("button", { name: "Patterns" }));
        await waitFor(() => {
          expect(chartProps.current?.patterns ?? null).toBeNull();
        });
        expect(patternCalls()).toHaveLength(1);
        expect(useLayoutStore.getState().byInstrument[2]?.patterns).toEqual([]);
      });

      it("patterns_section_shows_in_the_structure_tab_when_on", async () => {
        engineAnswers({
          instruments: [BTC],
          coverage: { 2: [cov(2, "1h", "binance")] },
          patterns: { ...EMPTY_PATTERNS, detections: [DETECTION] },
        });
        fetchBars.mockResolvedValue(page(100));
        useLayoutStore.getState().update(2, { patterns: ["1h:binance"] });
        const user = userEvent.setup();
        renderWorkspace();
        await user.click(await screen.findByRole("tab", { name: "Structure" }));
        const panel = screen.getByRole("tabpanel", { name: "Structure" });
        expect(
          await within(panel).findByRole("table", {
            name: "Chart patterns found",
          }),
        ).toBeTruthy();
      });
    });

    describe("pattern kind switches", () => {
      const DETECTION = {
        id: "double_top:1",
        kind: "double_top",
        start_ts: T0,
        end_ts: T0 + 30 * HOUR,
        confirmed_ts: null,
        status: "unconfirmed",
        direction: "down",
        points: [],
        neckline: null,
        outcome: null,
        favourable_atr: null,
        adverse_atr: null,
        detail: {},
        broke_other_way: false,
      };
      const patternCalls = () =>
        apiCall.mock.calls.filter(([, path]) => path === "/analysis/patterns");
      const lastKinds = () =>
        (patternCalls().at(-1)?.[2] as { body: { kinds: string[] } }).body
          .kinds;

      async function open() {
        engineAnswers({
          instruments: [BTC],
          coverage: { 2: [cov(2, "1h", "binance")] },
          patterns: { ...EMPTY_PATTERNS, detections: [DETECTION] },
        });
        fetchBars.mockResolvedValue(page(100));
        // A layout saved before the switches existed: no `patternKinds` at all.
        useLayoutStore.getState().update(2, { patterns: ["1h:binance"] });
        const user = userEvent.setup();
        renderWorkspace();
        await user.click(await screen.findByRole("tab", { name: "Structure" }));
        return {
          user,
          panel: screen.getByRole("tabpanel", { name: "Structure" }),
        };
      }

      it("every kind is on by default and the first request asks for all 13", async () => {
        const { panel } = await open();
        await waitFor(() => {
          expect(patternCalls()).toHaveLength(1);
        });
        expect(lastKinds()).toHaveLength(13);
        expect(
          within(panel)
            .getAllByRole("checkbox")
            .every((b) => (b as HTMLInputElement).checked),
        ).toBe(true);
        expect(
          useLayoutStore.getState().byInstrument[2]?.patternKinds,
        ).toBeNull();
      });

      it("switching a kind off asks again without it, saves it, and stops drawing it", async () => {
        const { user, panel } = await open();
        await waitFor(() => {
          expect(chartProps.current?.patterns?.items).toEqual([DETECTION]);
        });
        await user.click(within(panel).getByRole("checkbox", { name: "Flag" }));
        await waitFor(() => {
          expect(patternCalls()).toHaveLength(2);
        });
        expect(lastKinds()).toHaveLength(12);
        expect(lastKinds()).not.toContain("flag");
        expect(
          useLayoutStore.getState().byInstrument[2]?.patternKinds,
        ).not.toContain("flag");
        // The answer still carries the double top; switch that kind off and it is gone from
        // the chart and the list, whatever the answer holds.
        await user.click(
          within(panel).getByRole("checkbox", { name: "Double top" }),
        );
        await waitFor(() => {
          expect(patternCalls()).toHaveLength(3);
        });
        expect(lastKinds()).not.toContain("double_top");
        await waitFor(() => {
          expect(chartProps.current?.patterns?.items ?? []).toEqual([]);
        });
        expect(
          within(panel).queryByRole("table", { name: "Chart patterns found" }),
        ).toBeNull();
        // Back on: asked again, drawn again.
        await user.click(
          within(panel).getByRole("checkbox", { name: "Double top" }),
        );
        await waitFor(() => {
          expect(chartProps.current?.patterns?.items).toEqual([DETECTION]);
        });
        expect(lastKinds()).toContain("double_top");
      });

      it("a group's None button switches its kinds off together; with every group off nothing is asked", async () => {
        const { user, panel } = await open();
        await waitFor(() => {
          expect(patternCalls()).toHaveLength(1);
        });
        for (const name of [
          "Reversal patterns",
          "Triangles and wedges",
          "Flags and pennants",
        ])
          await user.click(
            within(panel).getByRole("button", {
              name: `Switch off all: ${name}`,
            }),
          );
        await waitFor(() => {
          expect(lastKinds()).toEqual(["range", "channel"]);
        });
        const before = patternCalls().length;
        await user.click(
          within(panel).getByRole("button", {
            name: "Switch off all: Ranges and channels",
          }),
        );
        expect(await within(panel).findByText(/No pattern kinds/)).toBeTruthy();
        expect(patternCalls()).toHaveLength(before);
        expect(useLayoutStore.getState().byInstrument[2]?.patternKinds).toEqual(
          [],
        );
        await waitFor(() => {
          expect(chartProps.current?.patterns ?? null).toBeNull();
        });
        // One kind back on: asked for that kind alone.
        await user.click(
          within(panel).getByRole("checkbox", { name: "Pennant" }),
        );
        await waitFor(() => {
          expect(lastKinds()).toEqual(["pennant"]);
        });
      });

      it("the switches are saved per instrument and come back on a reload", async () => {
        const { user, panel } = await open();
        await user.click(
          within(panel).getByRole("checkbox", { name: "Range" }),
        );
        await waitFor(() => {
          expect(lastKinds()).not.toContain("range");
        });
        const raw = localStorage.getItem(LAYOUT_KEY) ?? "";
        useLayoutStore.setState({ byInstrument: {} });
        localStorage.setItem(LAYOUT_KEY, raw);
        await useLayoutStore.persist.rehydrate();
        const saved = useLayoutStore.getState().byInstrument[2]?.patternKinds;
        expect(saved).toHaveLength(12);
        expect(saved).not.toContain("range");
        expect(useLayoutStore.getState().byInstrument[3]).toBeUndefined();
      });
    });

    describe("relationships and regimes", () => {
      const callsTo = (p: string) =>
        apiCall.mock.calls.filter(([, path]) => path === p);

      it("comparison selection persists per instrument and asks only once a comparison is chosen", async () => {
        engineAnswers({
          instruments: [BTC, ETH],
          coverage: {
            2: [cov(2, "1h", "binance")],
            3: [cov(3, "1h", "binance")],
          },
        });
        fetchBars.mockResolvedValue(page(100));
        const user = userEvent.setup();
        renderWorkspace();
        await screen.findByTestId("chart");
        // Not opened: nothing asked for.
        expect(callsTo("/analysis/correlation")).toHaveLength(0);
        expect(callsTo("/analysis/regimes")).toHaveLength(0);

        await user.click(screen.getByRole("tab", { name: "Relationships" }));
        // Opened with no comparison: the picker explains, nothing is asked for.
        expect(
          screen.getByText(/Choose up to 5 other instruments/),
        ).toBeTruthy();
        expect(callsTo("/analysis/correlation")).toHaveLength(0);
        expect(callsTo("/analysis/regimes")).toHaveLength(0);

        await user.selectOptions(
          screen.getByRole("combobox", {
            name: "Add an instrument to compare",
          }),
          "3",
        );
        await waitFor(() => {
          expect(callsTo("/analysis/correlation")).toHaveLength(1);
        });
        expect(callsTo("/analysis/correlation")[0]?.[2]).toMatchObject({
          body: {
            instrument_ids: [2, 3],
            tf: "1h",
            sources: { "2": "binance" },
            start: T0,
            end: T0 + 99 * HOUR,
          },
        });
        // Saved with this instrument's layout, and no other's.
        expect(useLayoutStore.getState().byInstrument[2]?.compare).toEqual([3]);
        expect(useLayoutStore.getState().byInstrument[3]).toBeUndefined();
        expect(callsTo("/analysis/regimes")).toHaveLength(0);

        await user.click(screen.getByRole("tab", { name: "Regimes" }));
        await waitFor(() => {
          expect(callsTo("/analysis/regimes")).toHaveLength(1);
        });
        expect(callsTo("/analysis/regimes")[0]?.[2]).toMatchObject({
          body: { instrument_id: 2, tf: "1h", source: "binance" },
        });
      });

      it("a saved comparison is read back on the next visit", async () => {
        engineAnswers({
          instruments: [BTC, ETH],
          coverage: {
            2: [cov(2, "1h", "binance")],
            3: [cov(3, "1h", "binance")],
          },
        });
        fetchBars.mockResolvedValue(page(100));
        useLayoutStore.getState().update(2, { compare: [3] });
        const user = userEvent.setup();
        renderWorkspace();
        await screen.findByTestId("chart");
        await user.click(screen.getByRole("tab", { name: "Relationships" }));
        const list = await screen.findByRole("list", {
          name: "Instruments compared with BTCUSDT",
        });
        expect(within(list).getByText("ETHUSDT")).toBeTruthy();
        await waitFor(() => {
          expect(callsTo("/analysis/correlation")).toHaveLength(1);
        });
      });
    });

    describe("evidence drawer", () => {
      const EVIDENCE = {
        kind: "calculated",
        engine_version: "0.9.3",
        schema_version: 1,
        instrument_id: 2,
        timeframe: "1h",
        source: "binance",
        adjust: "split",
        sessions: "all",
        volume_scope: "single_venue",
        range_start: T0,
        range_end: T0 + 99 * HOUR,
        series_start: T0,
        first_valid: { "sma_20.value": T0 + 19 * HOUR },
        indicators: [],
        input_fingerprint: "fp-3f9a1c",
        flagged_counts: { gap: 2, outlier: 1 },
        null_counts: { "sma_20.value": { warmup: 19 } },
        // The engine also puts the provisional sentence in its notes.
        notes: [
          "Volume is from one venue only.",
          "The newest bar is still open.",
        ],
        provisional: { active: true, message: "The newest bar is still open." },
      };

      async function open() {
        engineAnswers({
          instruments: [BTC],
          coverage: { 2: [cov(2, "1h", "binance")] },
        });
        fetchBars.mockResolvedValue(page(100));
        fetchIndicators.mockImplementation((args) => {
          const n = Math.round((args.end - args.start) / HOUR) + 1;
          const ts = Float64Array.from(
            { length: n },
            (_, i) => args.start + i * HOUR,
          );
          return Promise.resolve({
            kind: "ready" as const,
            result: {
              ts,
              tsDisplay: ts,
              flags: new Uint8Array(n),
              columns: [],
              evidence: EVIDENCE as never,
              provisional: true,
            },
          });
        });
        renderWorkspace();
        await screen.findByTestId("chart");
        return screen.getByRole("complementary", { name: "Insights" });
      }

      it("shows_source_range_adjust_sessions_engine_version_and_fingerprint", async () => {
        withSma();
        const drawer = await open();
        const section = await within(drawer).findByRole("region", {
          name: "Indicators",
        });
        await waitFor(() => {
          expect(section.textContent).toContain("0.9.3");
        });
        expect(section.textContent).toContain("Calculated");
        expect(section.textContent).toContain("binance");
        expect(section.textContent).toContain("Split-adjusted");
        expect(section.textContent).toContain("All hours");
        expect(section.textContent).toContain("fp-3f9a1c");
        expect(section.textContent).toMatch(/1 Nov 2026, \d\d:00 UTC to /);
      });

      it("shows_first_valid_bar_per_indicator_in_display_zone", async () => {
        withSma();
        const drawer = await open();
        const section = await within(drawer).findByRole("region", {
          name: "Indicators",
        });
        await waitFor(() => {
          expect(section.textContent).toContain("SMA (20)");
        });
        // T0 is 1 Nov 00:00 UTC; the 20th bar opens at 19:00 UTC.
        expect(section.textContent).toContain("Settings: n 20");
        expect(section.textContent).toContain(
          "First valid bar: 1 Nov 2026, 19:00 UTC",
        );
      });

      it("shows_flagged_counts_and_notes_and_provisional_reason", async () => {
        withSma();
        const drawer = await open();
        const section = await within(drawer).findByRole("region", {
          name: "Indicators",
        });
        await waitFor(() => {
          expect(section.textContent).toContain("Gap 2");
        });
        expect(section.textContent).toContain("Outlier 1");
        expect(section.textContent).toContain("warm-up 19");
        expect(section.textContent).toContain("Volume is from one venue only.");
        expect(section.textContent).toContain("The newest bar is still open.");
      });

      it("provisional_sentence_shows_once", async () => {
        withSma();
        const drawer = await open();
        const section = await within(drawer).findByRole("region", {
          name: "Indicators",
        });
        await waitFor(() => {
          expect(section.textContent).toContain("Gap 2");
        });
        const text = section.textContent;
        expect(text.split("The newest bar is still open.")).toHaveLength(2);
      });

      it("empty_state_when_no_indicators_selected", async () => {
        const drawer = await open();
        const section = within(drawer).getByRole("region", {
          name: "Indicators",
        });
        expect(section.textContent).toContain("No indicators on the chart.");
      });
    });

    it("says so when the engine refuses the indicators", async () => {
      engineAnswers({
        instruments: [BTC],
        coverage: { 2: [cov(2, "1h", "binance")] },
      });
      fetchBars.mockResolvedValue(page(100));
      fetchIndicators.mockRejectedValue(
        new EngineApiError(
          422,
          "analysis.window_too_large",
          "That is too many bars to calculate at once.",
          "Zoom in, or pick a longer timeframe.",
        ),
      );
      withSma();
      renderWorkspace();
      const alert = await screen.findByRole("alert");
      expect(alert.textContent).toContain("too many bars");
      expect(alert.textContent).toContain("Zoom in");
      expect(chartProps.current?.indicators?.result).toBeNull();
    });
  });
});
