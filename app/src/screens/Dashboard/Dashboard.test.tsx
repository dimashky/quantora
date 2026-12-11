// @vitest-environment jsdom
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import {
  act,
  cleanup,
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
import { EngineApiError } from "../../engine/errors";
import { useEngineStatus } from "../../state/engineStatus";
import { useUi } from "../../state/ui";
import { Dashboard } from "./index";

type Call = [method: string, path: string, opts: Record<string, unknown>];

const apiCall = vi.hoisted(() =>
  vi.fn<(method: string, path: string, opts?: unknown) => Promise<unknown>>(),
);
vi.mock("../../engine/client", () => ({ api: apiCall }));

const fetchTrendBars = vi.hoisted(() => vi.fn());
vi.mock("../../engine/bars", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../engine/bars")>()),
  fetchBars: fetchTrendBars,
}));

const NOW = Date.UTC(2026, 11, 4, 12, 0, 0);
const HOUR = 3_600_000;
const DAY = 24 * HOUR;

beforeAll(() => {
  window.matchMedia = (query: string) =>
    ({ matches: false, media: query }) as MediaQueryList;
});

type Item = ReturnType<typeof item>;

function item(
  id: number,
  symbol: string,
  asset_class = "equity",
  extra: Record<string, unknown> = {},
) {
  return {
    instrument_id: id,
    symbol,
    name: `${symbol} name`,
    asset_class,
    last_close: 100,
    change_pct: 1.5,
    last_bar_ts: NOW - HOUR,
    last_synced_at: NOW - 3 * HOUR,
    timeframe: "1D",
    ...extra,
  };
}

function instrument(i: Item) {
  return {
    id: i.instrument_id,
    symbol: i.symbol,
    name: i.name,
    asset_class: i.asset_class,
    base_asset: null,
    quote_asset: null,
    currency: "USD",
    exchange: null,
    price_precision: 2,
    provider: "alpaca",
    provider_symbol: i.symbol,
    status: "active",
    tz: null,
    added_at: NOW,
  };
}

interface Engine {
  lists: { id: number; name: string; sort: number; items: Item[] }[];
  instruments: Item[];
  coverage: Record<string, unknown>[];
  syncError?: EngineApiError;
  coverageError?: EngineApiError;
  tasksError?: EngineApiError;
  instrumentsError?: EngineApiError;
  noTasks?: boolean;
}

function cov(
  id: number,
  tf: string,
  syncedAgo: number | null,
  source = "alpaca",
) {
  return {
    instrument_id: id,
    timeframe: tf,
    source,
    is_primary: true,
    start_ts: NOW - 30 * DAY,
    end_ts: NOW,
    bar_count: 10,
    volume_scope: "consolidated",
    turnover_kind: "none",
    derived_from: null,
    last_synced_at: syncedAgo === null ? null : NOW - syncedAgo,
    last_error: null,
    notes: null,
  };
}

function install(e: Engine) {
  apiCall.mockImplementation((method, path) => {
    switch (`${method} ${path}`) {
      case "get /watchlists":
        return Promise.resolve(e.lists);
      case "get /instruments":
        if (e.instrumentsError) return Promise.reject(e.instrumentsError);
        return Promise.resolve(e.instruments.map(instrument));
      case "get /coverage":
        if (e.coverageError) return Promise.reject(e.coverageError);
        return Promise.resolve({ items: e.coverage, total: e.coverage.length });
      case "get /tasks":
        if (e.tasksError) return Promise.reject(e.tasksError);
        if (e.noTasks) return Promise.resolve({ items: [], total: 0 });
        return Promise.resolve({
          items: [
            {
              id: "t1",
              type: "sync_bars",
              state: "completed",
              progress: 1,
              created_at: NOW - HOUR,
              started_at: NOW - HOUR,
              finished_at: NOW - HOUR + 1000,
              params: { instrument_id: 10, timeframe: "1D" },
              priority: "background",
              notes: [],
              error: null,
            },
          ],
          total: 1,
        });
      case "get /system/status":
        return Promise.resolve({
          pressure: { state: "normal", level: 1, thresholds: {} },
        });
      case "get /settings":
        return Promise.resolve({ network_mode: "sync" });
      case "post /sync":
        return e.syncError
          ? Promise.reject(e.syncError)
          : Promise.resolve({ task_ids: ["x"], skipped: [] });
      default:
        return Promise.reject(new Error(`unexpected ${method} ${path}`));
    }
  });
}

function renderScreen() {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <QueryClientProvider client={qc}>
      <TooltipProvider>
        <Dashboard />
      </TooltipProvider>
    </QueryClientProvider>,
  );
}

beforeEach(() => {
  useUi.getState().reset();
  useEngineStatus.getState().reset();
  act(() => {
    useEngineStatus.getState().applyShellState({ kind: "ready", port: 7 });
  });
  apiCall.mockReset();
  fetchTrendBars.mockReset().mockResolvedValue({
    ts: new Float64Array(0),
    close: new Float64Array(0),
  });
  vi.spyOn(Date, "now").mockReturnValue(NOW);
});

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

const calls = (m: string, p: string) =>
  (apiCall.mock.calls as unknown as Call[]).filter(
    ([a, b]) => a === m && b === p,
  );

describe("Dashboard", () => {
  it("stale datasets listed in amber with Sync now", async () => {
    const aapl = item(10, "AAPL");
    install({
      lists: [{ id: 1, name: "Core", sort: 0, items: [aapl] }],
      instruments: [aapl],
      coverage: [cov(10, "1h", 5 * HOUR), cov(10, "1D", HOUR)],
    });
    const user = userEvent.setup();
    renderScreen();
    const fresh = await screen.findByRole("region", { name: "Data freshness" });
    const rows = await within(fresh).findAllByRole("listitem");
    expect(rows).toHaveLength(1);
    expect(rows[0]?.textContent).toContain("AAPL");
    expect(rows[0]?.textContent).toContain("1h");
    expect(rows[0]?.textContent).toContain("stale");
    expect(rows[0]?.querySelector('[data-stale="true"]')).not.toBeNull();
    await user.click(
      within(rows.at(0) ?? document.body).getByRole("button", {
        name: /Sync now/,
      }),
    );
    await waitFor(() => {
      expect(calls("post", "/sync")[0]?.[2]).toEqual({
        body: { instrument_ids: [10], timeframes: ["1h"] },
      });
    });
  });

  it("Data freshness shows the engine's message and hint when coverage fails", async () => {
    const aapl = item(10, "AAPL");
    install({
      lists: [{ id: 1, name: "Core", sort: 0, items: [aapl] }],
      instruments: [aapl],
      coverage: [],
      coverageError: new EngineApiError(
        500,
        "engine.internal",
        "Coverage could not be read.",
        "Restart the engine.",
      ),
    });
    renderScreen();
    const fresh = await screen.findByRole("region", { name: "Data freshness" });
    expect(
      await within(fresh).findByText("Coverage could not be read."),
    ).toBeTruthy();
    expect(within(fresh).getByText("Restart the engine.")).toBeTruthy();
    expect(within(fresh).queryByText("Loading")).toBeNull();
  });

  it("Recent tasks shows the engine's message and hint when tasks fail", async () => {
    const aapl = item(10, "AAPL");
    install({
      lists: [{ id: 1, name: "Core", sort: 0, items: [aapl] }],
      instruments: [aapl],
      coverage: [],
      tasksError: new EngineApiError(
        500,
        "engine.internal",
        "Tasks could not be read.",
        "Try again in a moment.",
      ),
    });
    renderScreen();
    const tasks = await screen.findByRole("region", { name: "Recent tasks" });
    expect(
      await within(tasks).findByText("Tasks could not be read."),
    ).toBeTruthy();
    expect(within(tasks).getByText("Try again in a moment.")).toBeTruthy();
    expect(within(tasks).queryByText("Loading")).toBeNull();
  });

  it("an imported-only dataset is not listed as stale", async () => {
    const aapl = item(10, "AAPL");
    install({
      lists: [{ id: 1, name: "Core", sort: 0, items: [aapl] }],
      instruments: [aapl],
      coverage: [cov(10, "1h", null, "import:aapl.csv")],
    });
    renderScreen();
    const fresh = await screen.findByRole("region", { name: "Data freshness" });
    expect(
      await within(fresh).findByText("No datasets need a sync."),
    ).toBeTruthy();
    expect(
      within(fresh).queryByRole("button", { name: /Sync now/ }),
    ).toBeNull();
  });

  it("a dataset derived from an import is not listed as stale", async () => {
    const aapl = item(10, "AAPL");
    install({
      lists: [{ id: 1, name: "Core", sort: 0, items: [aapl] }],
      instruments: [aapl],
      coverage: [cov(10, "1h", null, "derived:import:aapl_30m.csv-30m")],
    });
    renderScreen();
    const fresh = await screen.findByRole("region", { name: "Data freshness" });
    expect(
      await within(fresh).findByText("No datasets need a sync."),
    ).toBeTruthy();
    expect(
      within(fresh).queryByRole("button", { name: /Sync now/ }),
    ).toBeNull();
  });

  it("offers to leave Offline mode when Sync now is blocked", async () => {
    const aapl = item(10, "AAPL");
    install({
      lists: [{ id: 1, name: "Core", sort: 0, items: [aapl] }],
      instruments: [aapl],
      coverage: [cov(10, "1h", null)],
      syncError: new EngineApiError(
        409,
        "network.blocked",
        "Offline mode is on.",
        "Switch to Sync mode.",
      ),
    });
    const user = userEvent.setup();
    renderScreen();
    await user.click(await screen.findByRole("button", { name: /Sync now/ }));
    expect(
      await screen.findByRole("button", { name: /Switch to Sync mode/ }),
    ).toBeTruthy();
  });

  it("markets section shows only followed ETFs", async () => {
    const items = [
      item(10, "AAPL"),
      item(20, "SPY", "etf", { last_close: 500, change_pct: -0.5 }),
      item(21, "XLK", "etf", { change_pct: 2 }),
      item(22, "ARKK", "etf"),
    ];
    install({
      lists: [{ id: 1, name: "Core", sort: 0, items }],
      instruments: items,
      coverage: [],
    });
    renderScreen();
    const markets = await screen.findByRole("region", {
      name: "Markets you follow",
    });
    expect(
      within(markets).getByText("ETFs you follow (SPY, QQQ, sector SPDRs)"),
    ).toBeTruthy();
    const rows = await within(markets).findAllByRole("listitem");
    expect(rows.map((r) => r.textContent)).toEqual([
      expect.stringContaining("SPY"),
      expect.stringContaining("XLK"),
    ]);
    expect(rows[0]?.textContent).toContain("−0.50%");
    expect(within(markets).queryByText(/ARKK/)).toBeNull();
    expect(within(markets).queryByText(/AAPL/)).toBeNull();
  });

  it("markets section names the next action when none are followed", async () => {
    const aapl = item(10, "AAPL");
    install({
      lists: [{ id: 1, name: "Core", sort: 0, items: [aapl] }],
      instruments: [aapl],
      coverage: [],
    });
    renderScreen();
    expect(
      await screen.findByText("Add SPY or a sector ETF to see markets here"),
    ).toBeTruthy();
  });

  it("markets section shows the engine's words when instruments cannot be read", async () => {
    const aapl = item(10, "AAPL");
    install({
      lists: [{ id: 1, name: "Core", sort: 0, items: [aapl] }],
      instruments: [aapl],
      coverage: [],
      instrumentsError: new EngineApiError(
        500,
        "engine.internal",
        "Instruments could not be read.",
        "Try again in a moment.",
      ),
    });
    renderScreen();
    const markets = await screen.findByRole("region", {
      name: "Markets you follow",
    });
    expect(
      await within(markets).findByText("Instruments could not be read."),
    ).toBeTruthy();
    expect(
      within(markets).queryByText(
        "Add SPY or a sector ETF to see markets here",
      ),
    ).toBeNull();
  });

  it("Recent tasks with none names the next action", async () => {
    const aapl = item(10, "AAPL");
    install({
      lists: [{ id: 1, name: "Core", sort: 0, items: [aapl] }],
      instruments: [aapl],
      coverage: [],
      noTasks: true,
    });
    renderScreen();
    const tasks = await screen.findByRole("region", { name: "Recent tasks" });
    expect(
      await within(tasks).findByText("Sync or import data to see tasks here."),
    ).toBeTruthy();
  });

  it("empty dashboard names next action", async () => {
    install({ lists: [], instruments: [], coverage: [] });
    const user = userEvent.setup();
    renderScreen();
    expect(
      await screen.findByText("No watchlists yet — Add a symbol"),
    ).toBeTruthy();
    await user.click(screen.getByRole("button", { name: "Add a symbol" }));
    expect(useUi.getState().screen).toBe("watchlists");
  });

  it("shows the first list, recent tasks and pressure", async () => {
    const aapl = item(10, "AAPL");
    install({
      lists: [{ id: 1, name: "Core", sort: 0, items: [aapl] }],
      instruments: [aapl],
      coverage: [],
    });
    const user = userEvent.setup();
    renderScreen();
    const list = await screen.findByRole("region", { name: "Core" });
    await user.click(await within(list).findByRole("button", { name: /AAPL/ }));
    expect(useUi.getState().assetInstrumentId).toBe(10);
    expect(useUi.getState().screen).toBe("asset");
    const tasks = await screen.findByRole("region", { name: "Recent tasks" });
    expect(await within(tasks).findByText("Sync")).toBeTruthy();
    expect(await screen.findByText(/Memory pressure is normal/)).toBeTruthy();
  });
  it("plots one bounded daily series, uses actual range coverage, and opens its daily chart", async () => {
    const spy = item(11, "SPY", "etf");
    const aapl = item(10, "AAPL");
    const btc = item(12, "BTCUSDT", "crypto", { timeframe: "4h" });
    install({
      lists: [{ id: 1, name: "Core", sort: 0, items: [aapl, spy, btc] }],
      instruments: [spy, aapl, btc],
      coverage: [],
    });
    fetchTrendBars.mockResolvedValue({
      ts: Float64Array.from({ length: 8 }, (_, i) => NOW - (7 - i) * DAY),
      close: Float64Array.of(80, 99, 100, 102, 103, 109, 105, 110),
    });

    const user = userEvent.setup();
    renderScreen();
    const trend = within(
      await screen.findByRole("region", { name: "Trend explorer" }),
    );
    expect(await trend.findByText("over 7 sessions")).toBeTruthy();
    expect(trend.getByText("+37.50%")).toBeTruthy();
    expect(fetchTrendBars).toHaveBeenCalledWith(
      expect.objectContaining({
        instrumentId: 11,
        tf: "1D",
        limit: 61,
        adjust: "split",
      }),
      expect.objectContaining({ assetClass: "etf" }),
    );
    await user.click(trend.getByRole("button", { name: "5 sessions" }));
    expect(trend.getByText("+10.00%")).toBeTruthy();
    expect(fetchTrendBars).toHaveBeenCalledTimes(1);

    const picker = trend.getByRole("combobox", { name: "Chart symbol" });
    await user.selectOptions(picker, "12");
    expect(
      trend.getByText(/Sync or import daily bars for BTCUSDT/),
    ).toBeTruthy();
    expect(fetchTrendBars).toHaveBeenCalledTimes(1);

    await user.selectOptions(picker, "10");
    await waitFor(() => {
      expect(fetchTrendBars).toHaveBeenCalledTimes(2);
    });
    await user.click(trend.getByRole("button", { name: "Open chart" }));
    expect(useUi.getState()).toMatchObject({
      screen: "asset",
      assetInstrumentId: 10,
      assetTf: "1D",
    });
  });

  it("compares unique daily moves on the same session date and switches markets", async () => {
    const aapl = item(10, "AAPL", "equity", { change_pct: 2 });
    const spy = item(11, "SPY", "etf", { change_pct: -4 });
    const flat = item(12, "FLAT", "equity", { change_pct: 0.001 });
    const earlier = item(13, "EARLY", "equity", {
      change_pct: 20,
      last_bar_ts: NOW - DAY,
    });
    const weekly = item(14, "WEEK", "equity", {
      change_pct: 30,
      timeframe: "1W",
    });
    const missing = item(15, "MISS", "equity", { change_pct: null });
    const crypto = item(16, "BTCUSDT", "crypto", { change_pct: 7 });
    const all = [aapl, spy, flat, earlier, weekly, missing, crypto];
    install({
      lists: [
        { id: 1, name: "Core", sort: 0, items: all },
        { id: 2, name: "Other", sort: 1, items: [aapl] },
      ],
      instruments: all,
      coverage: [],
    });
    const user = userEvent.setup();
    renderScreen();
    const pulse = await screen.findByRole("region", {
      name: "Watchlist pulse",
    });
    expect(within(pulse).getByText(/4 Dec 2026/)).toBeTruthy();
    expect(within(pulse).getByText(/of 6 symbols/).textContent).toContain(
      "3 of 6 symbols",
    );
    expect(
      within(pulse)
        .getAllByRole("listitem")
        .map((row) => row.textContent),
    ).toEqual(["SPY−4.00%", "AAPL+2.00%"]);
    await user.click(within(pulse).getByRole("button", { name: "Crypto" }));
    expect(within(pulse).getByText(/of 1 symbol/).textContent).toContain(
      "1 of 1 symbol",
    );
    await user.click(within(pulse).getByRole("button", { name: /BTCUSDT/ }));
    expect(useUi.getState().assetInstrumentId).toBe(16);
    expect(useUi.getState().screen).toBe("asset");
  });

  it("opens the selected watchlist in Watchlists", async () => {
    const aapl = item(10, "AAPL");
    const msft = item(11, "MSFT");
    install({
      lists: [
        { id: 1, name: "Core", sort: 0, items: [aapl] },
        { id: 2, name: "Other", sort: 1, items: [msft] },
      ],
      instruments: [aapl, msft],
      coverage: [],
    });
    const user = userEvent.setup();
    renderScreen();
    await user.selectOptions(
      await screen.findByRole("combobox", { name: "Watchlist" }),
      "2",
    );
    const list = screen.getByRole("region", { name: "Other" });
    expect(within(list).getByRole("button", { name: /MSFT/ })).toBeTruthy();
    await user.click(within(list).getByRole("button", { name: "Open list" }));
    expect(useUi.getState().watchlistId).toBe(2);
    expect(useUi.getState().screen).toBe("watchlists");
  });

  it("a list's symbol column is as wide as its longest symbol", async () => {
    const items = [item(10, "AAPL"), item(11, "BTCUSDC", "crypto")];
    install({
      lists: [{ id: 1, name: "Core", sort: 0, items }],
      instruments: items,
      coverage: [],
    });
    renderScreen();
    const list = await screen.findByRole("region", { name: "Core" });
    const rows = await within(list).findByRole("list");
    // Seven characters and one of air, so a long crypto pair never crowds its name.
    expect(rows.style.getPropertyValue("--q-dash-symbol-w")).toBe("8ch");
  });
});
