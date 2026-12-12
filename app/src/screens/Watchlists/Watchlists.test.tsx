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
import { EngineApiError, EngineUnavailable } from "../../engine/errors";
import { useEngineStatus } from "../../state/engineStatus";
import { useUi } from "../../state/ui";
import { freshness } from "./data";
import { Watchlists } from "./index";

type Call = [method: string, path: string, opts: Record<string, unknown>];

const apiCall = vi.hoisted(() =>
  vi.fn<(method: string, path: string, opts?: unknown) => Promise<unknown>>(),
);
const fetchBars = vi.hoisted(() =>
  vi.fn<(args: BarsArgs) => Promise<BarsPage>>(),
);

vi.mock("../../engine/client", () => ({ api: apiCall }));
vi.mock("../../engine/bars", async (importActual) => ({
  ...(await importActual<typeof import("../../engine/bars")>()),
  fetchBars,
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
  window.matchMedia = (query: string) =>
    ({ matches: false, media: query }) as MediaQueryList;
  Element.prototype.scrollIntoView = () => undefined;
  Object.defineProperty(HTMLElement.prototype, "clientHeight", {
    configurable: true,
    get: () => 320,
  });
  Object.defineProperty(HTMLElement.prototype, "clientWidth", {
    configurable: true,
    get: () => 400,
  });
});

const NOW = Date.UTC(2026, 11, 4, 12, 0, 0);
const HOUR = 3_600_000;
const DAY = 24 * HOUR;

interface Item {
  instrument_id: number;
  symbol: string;
  name: string | null;
  asset_class: string;
  last_close: number | null;
  change_pct: number | null;
  last_bar_ts: number | null;
  last_synced_at: number | null;
  timeframe: string | null;
}
interface List {
  id: number;
  name: string;
  sort: number;
  items: Item[];
}

function item(id: number, symbol: string, extra: Partial<Item> = {}): Item {
  return {
    instrument_id: id,
    symbol,
    name: `${symbol} Inc.`,
    asset_class: "equity",
    last_close: 100,
    change_pct: 0,
    last_bar_ts: NOW - HOUR,
    last_synced_at: NOW - 3 * HOUR,
    timeframe: "1D",
    ...extra,
  };
}

function instrumentRow(i: Item) {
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
    tz: "America/New_York",
    added_at: NOW,
  };
}

interface Engine {
  lists: List[];
  syncError?: EngineApiError;
  hits?: unknown[];
  nextListId: number;
  nextInstrumentId: number;
}

let engine: Engine;

function calls(method: string, path: string): Call[] {
  return (apiCall.mock.calls as unknown as Call[]).filter(
    ([m, p]) => m === method && p === path,
  );
}

function installEngine(lists: List[], extra: Partial<Engine> = {}) {
  engine = {
    lists: structuredClone(lists),
    nextListId: 100,
    nextInstrumentId: 500,
    ...extra,
  };
  apiCall.mockImplementation((method, path, raw) => {
    const opts = (raw ?? {}) as {
      body?: unknown;
      path?: { watchlist_id?: number; instrument_id?: number };
      query?: Record<string, unknown>;
    };
    const wid = opts.path?.watchlist_id;
    const find = () => engine.lists.find((l) => l.id === wid);
    const key = `${method} ${path}`;
    switch (key) {
      case "get /watchlists":
        return Promise.resolve(structuredClone(engine.lists));
      case "post /watchlists": {
        const name = (opts.body as { name: string }).name;
        const created = {
          id: engine.nextListId++,
          name,
          sort: engine.lists.length,
          items: [],
        };
        engine.lists.push(created);
        return Promise.resolve({ id: created.id, name, sort: created.sort });
      }
      case "patch /watchlists/{watchlist_id}": {
        const l = find();
        if (l) l.name = (opts.body as { name: string }).name;
        return Promise.resolve({ id: wid, name: l?.name, sort: l?.sort });
      }
      case "delete /watchlists/{watchlist_id}":
        engine.lists = engine.lists.filter((l) => l.id !== wid);
        return Promise.resolve({ deleted: wid });
      case "put /watchlists/order": {
        const ids = opts.body as number[];
        engine.lists = ids.flatMap((id, n) => {
          const l = engine.lists.find((x) => x.id === id);
          return l ? [{ ...l, sort: n }] : [];
        });
        return Promise.resolve(new ArrayBuffer(0));
      }
      case "put /watchlists/{watchlist_id}/items": {
        const ids = opts.body as number[];
        const l = find();
        if (l) {
          const known = new Map(
            engine.lists
              .flatMap((x) => x.items)
              .map((i) => [i.instrument_id, i]),
          );
          l.items = ids.map(
            (id) => known.get(id) ?? item(id, `NEW${String(id)}`),
          );
        }
        return Promise.resolve(new ArrayBuffer(0));
      }
      case "get /instruments":
        return Promise.resolve(
          engine.lists.flatMap((l) => l.items).map(instrumentRow),
        );
      case "get /instruments/search":
        return Promise.resolve(engine.hits ?? []);
      case "post /instruments": {
        const id = engine.nextInstrumentId++;
        return Promise.resolve({ id });
      }
      case "post /sync/watchlist/{watchlist_id}":
        return engine.syncError
          ? Promise.reject(engine.syncError)
          : Promise.resolve({ task_ids: ["t1", "t2"], skipped: [] });
      case "get /settings":
        return Promise.resolve({
          network_mode: "sync",
          default_tf: "1h",
          sessions: "regular",
          display_tz: "exchange",
        });
      case "get /instruments/{instrument_id}/coverage":
        return Promise.resolve([
          {
            instrument_id: opts.path?.instrument_id,
            timeframe: "1h",
            source: "alpaca",
            is_primary: true,
            start_ts: NOW - 30 * DAY,
            end_ts: NOW,
            bar_count: 100,
            volume_scope: "consolidated",
            turnover_kind: "none",
            derived_from: null,
            last_synced_at: NOW,
            last_error: null,
            notes: null,
          },
        ]);
      default:
        return Promise.reject(new Error(`unexpected ${key}`));
    }
  });
}

function emptyPage(): BarsPage {
  return {
    ts: new Float64Array(),
    tsDisplay: new Float64Array(),
    open: new Float64Array(),
    high: new Float64Array(),
    low: new Float64Array(),
    close: new Float64Array(),
    volume: new Float64Array(),
    flags: new Uint8Array(),
    session: new Uint8Array(),
    meta: {
      source: "alpaca",
      volumeScope: "consolidated",
      evidenceKind: "observed",
      adjust: "split",
      hasMoreBefore: false,
      hasMoreAfter: false,
    },
  };
}

function renderScreen() {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const view = render(
    <QueryClientProvider client={qc}>
      <TooltipProvider>
        <Watchlists />
      </TooltipProvider>
    </QueryClientProvider>,
  );
  return { qc, ...view };
}

beforeEach(() => {
  useUi.getState().reset();
  useEngineStatus.getState().reset();
  act(() => {
    useEngineStatus.getState().applyShellState({ kind: "ready", port: 7 });
  });
  apiCall.mockReset();
  fetchBars.mockReset();
  fetchBars.mockResolvedValue(emptyPage());
  vi.spyOn(Date, "now").mockReturnValue(NOW);
});

afterEach(() => {
  cleanup();
  vi.useRealTimers();
  vi.restoreAllMocks();
});

const LISTS: List[] = [
  { id: 1, name: "Core", sort: 0, items: [item(10, "AAPL"), item(11, "MSFT")] },
  { id: 2, name: "Coins", sort: 1, items: [] },
  { id: 3, name: "Ideas", sort: 2, items: [] },
];

describe("freshness", () => {
  it("says how long ago, and is stale after twice the timeframe or never synced", () => {
    const f = (synced: number | null, timeframe: string | null) =>
      freshness({ last_synced_at: synced, timeframe }, NOW);
    expect(f(NOW - 3 * HOUR, "1D")).toEqual({
      text: "Updated 3 h ago",
      stale: false,
    });
    expect(f(NOW - 30_000, "1h")).toEqual({
      text: "Updated just now",
      stale: false,
    });
    expect(f(NOW - 12 * 60_000, "1h").text).toBe("Updated 12 min ago");
    expect(f(NOW - 3 * DAY, "1h")).toEqual({
      text: "Updated 3 d ago",
      stale: true,
    });
    expect(f(NOW - 2 * HOUR, "1h").stale).toBe(false); // exactly 2x is not older
    expect(f(NOW - 2 * HOUR - 1, "1h").stale).toBe(true);
    expect(f(null, "1D")).toEqual({ text: "Never synced", stale: true });
    // Without a dataset the day is the yardstick.
    expect(f(NOW - 36 * HOUR, null).stale).toBe(false);
  });
});

describe("Watchlists", () => {
  it("create, rename, delete list", async () => {
    installEngine([]);
    const user = userEvent.setup();
    renderScreen();

    expect(
      await screen.findByText("No watchlists yet — Create a list"),
    ).toBeTruthy();
    await user.click(screen.getByRole("button", { name: "Create a list" }));
    await user.type(
      screen.getByRole("textbox", { name: "New list name" }),
      "Core{Enter}",
    );
    expect(calls("post", "/watchlists")[0]?.[2].body).toEqual({ name: "Core" });
    const lists = await screen.findByRole("list", { name: "Watchlists" });
    expect(within(lists).getByRole("button", { name: "Core" })).toBeTruthy();
    expect(
      await screen.findByText("This list is empty — Add a symbol"),
    ).toBeTruthy();

    await user.click(screen.getByRole("button", { name: "Rename list Core" }));
    const box = screen.getByRole("textbox", { name: "List name" });
    expect((box as HTMLInputElement).value).toBe("Core");
    await user.clear(box);
    await user.type(box, "Coins{Enter}");
    expect(calls("patch", "/watchlists/{watchlist_id}")[0]?.[2]).toMatchObject({
      path: { watchlist_id: 100 },
      body: { name: "Coins" },
    });
    expect(await screen.findByRole("button", { name: "Coins" })).toBeTruthy();

    await user.click(screen.getByRole("button", { name: "Delete list Coins" }));
    const dialog = await screen.findByRole("alertdialog");
    await user.click(
      within(dialog).getByRole("button", { name: "Delete Coins" }),
    );
    await waitFor(() => {
      expect(calls("delete", "/watchlists/{watchlist_id}")).toHaveLength(1);
    });
    expect(
      await screen.findByText("No watchlists yet — Create a list"),
    ).toBeTruthy();
  });

  it("deleting an unselected list keeps one roving tab stop", async () => {
    installEngine(LISTS);
    const user = userEvent.setup();
    renderScreen();
    const lists = await screen.findByRole("list", { name: "Watchlists" });
    // Core is selected; Coins is not.
    await user.click(screen.getByRole("button", { name: "Delete list Coins" }));
    const dialog = await screen.findByRole("alertdialog");
    await user.click(
      within(dialog).getByRole("button", { name: "Delete Coins" }),
    );
    await waitFor(() => {
      expect(screen.queryByRole("alertdialog")).toBeNull();
    });
    const core = within(lists).getByRole("button", { name: "Core" });
    await waitFor(() => {
      expect(document.activeElement).toBe(core);
    });
    const stops = within(lists)
      .getAllByRole("button")
      .filter((b) => b.classList.contains("q-wl-pick") && b.tabIndex === 0);
    expect(stops).toEqual([core]);
  });

  it("after deleting the selected list, focus moves to the neighbouring list, or the lists heading", async () => {
    installEngine(LISTS);
    const user = userEvent.setup();
    renderScreen();
    const lists = await screen.findByRole("list", { name: "Watchlists" });

    // The middle list: focus goes to the list that took its place.
    await user.click(within(lists).getByRole("button", { name: "Coins" }));
    await user.click(screen.getByRole("button", { name: "Delete list Coins" }));
    let dialog = await screen.findByRole("alertdialog");
    await user.click(
      within(dialog).getByRole("button", { name: "Delete Coins" }),
    );
    await waitFor(() => {
      expect(screen.queryByRole("alertdialog")).toBeNull();
    });
    await waitFor(() => {
      expect(document.activeElement).toBe(
        within(lists).getByRole("button", { name: "Ideas" }),
      );
    });

    // The last list: the one before it.
    await user.click(screen.getByRole("button", { name: "Delete list Ideas" }));
    dialog = await screen.findByRole("alertdialog");
    await user.click(
      within(dialog).getByRole("button", { name: "Delete Ideas" }),
    );
    await waitFor(() => {
      expect(document.activeElement).toBe(
        within(lists).getByRole("button", { name: "Core" }),
      );
    });

    // The only list: the heading.
    await user.click(screen.getByRole("button", { name: "Delete list Core" }));
    dialog = await screen.findByRole("alertdialog");
    await user.click(
      within(dialog).getByRole("button", { name: "Delete Core" }),
    );
    await waitFor(() => {
      expect(document.activeElement).toBe(
        screen.getByRole("heading", { name: "Lists" }),
      );
    });
  });

  it("shows the engine's message and hint when a name is taken", async () => {
    installEngine(LISTS);
    const user = userEvent.setup();
    renderScreen();
    await screen.findByRole("button", { name: "Core" });
    apiCall.mockImplementationOnce(() =>
      Promise.reject(
        new EngineApiError(
          409,
          "watchlists.name_taken",
          'You already have a watchlist called "Ideas".',
          "Pick a different name.",
        ),
      ),
    );
    await user.click(screen.getByRole("button", { name: "New list" }));
    await user.type(
      screen.getByRole("textbox", { name: "New list name" }),
      "Ideas{Enter}",
    );
    expect(
      await screen.findByText('You already have a watchlist called "Ideas".'),
    ).toBeTruthy();
    expect(screen.getByText("Pick a different name.")).toBeTruthy();
  });

  it("Alt+ArrowUp reorders and PUTs order", async () => {
    installEngine(LISTS);
    const user = userEvent.setup();
    renderScreen();
    const coins = await screen.findByRole("button", { name: "Coins" });
    coins.focus();
    await user.keyboard("{Alt>}{ArrowUp}{/Alt}");

    await waitFor(() => {
      expect(calls("put", "/watchlists/order")[0]?.[2].body).toEqual([2, 1, 3]);
    });
    const names = within(screen.getByRole("list", { name: "Watchlists" }))
      .getAllByRole("button", { name: /^(Core|Coins|Ideas)$/ })
      .map((b) => b.textContent);
    expect(names).toEqual(["Coins", "Core", "Ideas"]);
    // Focus stays on the list that moved.
    expect(document.activeElement).toBe(
      screen.getByRole("button", { name: "Coins" }),
    );

    await user.keyboard("{Alt>}{ArrowDown}{ArrowDown}{/Alt}");
    await waitFor(() => {
      expect(calls("put", "/watchlists/order")).toHaveLength(3);
    });
    expect(calls("put", "/watchlists/order")[2]?.[2].body).toEqual([1, 3, 2]);
    expect(document.activeElement).toBe(
      screen.getByRole("button", { name: "Coins" }),
    );
  });

  it("Alt+ArrowUp on the first list does nothing, plain arrows move focus", async () => {
    installEngine(LISTS);
    const user = userEvent.setup();
    renderScreen();
    const core = await screen.findByRole("button", { name: "Core" });
    core.focus();
    await user.keyboard("{Alt>}{ArrowUp}{/Alt}");
    expect(calls("put", "/watchlists/order")).toHaveLength(0);
    await user.keyboard("{ArrowDown}");
    expect(document.activeElement).toBe(
      screen.getByRole("button", { name: "Coins" }),
    );
  });

  it("dragging a list onto another reorders and PUTs order", async () => {
    installEngine(LISTS);
    renderScreen();
    const lists = await screen.findByRole("list", { name: "Watchlists" });
    const [first, , third] = within(lists).getAllByRole("listitem");
    if (!first || !third) throw new Error("rows missing");
    const data = { setData: vi.fn(), effectAllowed: "", dropEffect: "" };
    fireEvent.dragStart(third, { dataTransfer: data });
    fireEvent.dragOver(first, { dataTransfer: data });
    fireEvent.drop(first, { dataTransfer: data });
    await waitFor(() => {
      expect(calls("put", "/watchlists/order")[0]?.[2].body).toEqual([3, 1, 2]);
    });
  });

  it("row shows change in rise/fall and stale freshness in amber", async () => {
    installEngine([
      {
        id: 1,
        name: "Core",
        sort: 0,
        items: [
          item(10, "AAPL", { change_pct: 1.5, last_close: 189.5 }),
          item(11, "MSFT", { change_pct: -2, last_close: 400 }),
          item(12, "OLD", {
            last_synced_at: NOW - 3 * DAY,
            timeframe: "1h",
            change_pct: null,
            last_close: null,
          }),
          item(13, "NEW", {
            last_synced_at: null,
            last_close: null,
            change_pct: null,
          }),
        ],
      },
    ]);
    renderScreen();
    const grid = await screen.findByRole("grid", { name: "Core" });
    const summary = screen.getByRole("region", { name: "Last close moves" });
    expect(
      within(summary)
        .getAllByRole("listitem")
        .map((entry) => entry.textContent),
    ).toEqual(["1 Up", "1 Down", "0 Flat", "2 No change data"]);
    const row = (symbol: string) =>
      within(grid).getByRole("row", { name: new RegExp(`^${symbol}\\b`) });

    const up = within(row("AAPL")).getByText("+1.50%");
    expect(up.getAttribute("data-dir")).toBe("rise");
    const down = within(row("MSFT")).getByText("−2.00%");
    expect(down.getAttribute("data-dir")).toBe("fall");
    expect(within(row("AAPL")).getByText("189.50")).toBeTruthy();

    const fresh = within(row("AAPL")).getByText("Updated 3 h ago");
    expect(fresh.closest("[data-stale]")?.getAttribute("data-stale")).toBe(
      "false",
    );
    const old = within(row("OLD")).getByText("Updated 3 d ago");
    expect(old.closest("[data-stale]")?.getAttribute("data-stale")).toBe(
      "true",
    );
    const never = within(row("NEW")).getByText("Never synced");
    expect(never.closest("[data-stale]")?.getAttribute("data-stale")).toBe(
      "true",
    );
    // Stale is said in visible words, not by colour alone; fresh rows say no such thing.
    expect(within(row("OLD")).getByText("· stale")).toBeTruthy();
    expect(within(row("AAPL")).queryByText("· stale")).toBeNull();
    expect(within(row("OLD")).getAllByText("—").length).toBeGreaterThan(0);
  });

  it("Enter opens the asset, Delete takes the symbol out of the list", async () => {
    installEngine(LISTS);
    const user = userEvent.setup();
    useUi.getState().setScreen("watchlists");
    renderScreen();
    const grid = await screen.findByRole("grid", { name: "Core" });
    const msft = within(grid).getByRole("row", { name: /^MSFT\b/ });
    msft.focus();
    await user.keyboard("{Delete}");
    await waitFor(() => {
      expect(
        calls("put", "/watchlists/{watchlist_id}/items")[0]?.[2],
      ).toMatchObject({
        path: { watchlist_id: 1 },
        body: [10],
      });
    });
    await waitFor(() => {
      expect(within(grid).queryByRole("row", { name: /^MSFT\b/ })).toBeNull();
    });

    const aapl = within(grid).getByRole("row", { name: /^AAPL\b/ });
    aapl.focus();
    await user.keyboard("{Enter}");
    expect(useUi.getState().screen).toBe("asset");
    expect(useUi.getState().assetInstrumentId).toBe(10);
    expect(useUi.getState().assetTf).toBeNull();
  });

  it("a removal the unreachable engine never took is put back, and says so", async () => {
    installEngine(LISTS);
    const base = apiCall.getMockImplementation();
    apiCall.mockImplementation((method, path, raw) =>
      method === "put" && path === "/watchlists/{watchlist_id}/items"
        ? Promise.reject(new EngineUnavailable())
        : (base?.(method, path, raw) ?? Promise.resolve(undefined)),
    );
    const user = userEvent.setup();
    renderScreen();
    const grid = await screen.findByRole("grid", { name: "Core" });
    within(grid)
      .getByRole("row", { name: /^MSFT\b/ })
      .focus();
    await user.keyboard("{Delete}");
    expect(
      await screen.findByText(
        "The Quantora engine is not reachable right now.",
      ),
    ).toBeTruthy();
    expect(within(grid).getByRole("row", { name: /^MSFT\b/ })).toBeTruthy();
  });

  it("returns focus to Add a symbol after the first symbol fills an empty list", async () => {
    installEngine([{ id: 1, name: "Ideas", sort: 0, items: [] }], {
      hits: [
        {
          provider: "alpaca",
          provider_symbol: "ACME",
          symbol: "ACME",
          name: "Acme Corp",
          asset_class: "equity",
          status: "active",
          instrument_id: null,
        },
      ],
    });
    const user = userEvent.setup();
    renderScreen();
    const opener = await screen.findByRole("button", { name: "Add a symbol" });
    await user.click(opener);
    await user.type(
      screen.getByRole("combobox", { name: "Search symbols" }),
      "ACME",
    );
    await user.click(await screen.findByRole("option", { name: /ACME/ }));
    await screen.findByText("Added ACME to Ideas.");
    await user.click(screen.getByRole("button", { name: "Done" }));
    await waitFor(() => {
      expect(document.activeElement).toBe(
        screen.getByRole("button", { name: "Add a symbol" }),
      );
    });
    expect(opener.isConnected).toBe(false);
    await user.click(screen.getByRole("button", { name: "Open NEW500" }));
    expect(useUi.getState().assetInstrumentId).toBe(500);
  });

  it("a failed reorder's message goes once a list is chosen", async () => {
    installEngine(LISTS);
    const base = apiCall.getMockImplementation();
    apiCall.mockImplementation((method, path, raw) =>
      method === "put" && path === "/watchlists/order"
        ? Promise.reject(
            new EngineApiError(
              409,
              "watchlists.order",
              "The order did not match the lists.",
              "Try again.",
            ),
          )
        : (base?.(method, path, raw) ?? Promise.resolve(undefined)),
    );
    const user = userEvent.setup();
    renderScreen();
    const coins = await screen.findByRole("button", { name: "Coins" });
    coins.focus();
    await user.keyboard("{Alt>}{ArrowUp}{/Alt}");
    expect(
      await screen.findByText("The order did not match the lists."),
    ).toBeTruthy();
    await user.click(screen.getByRole("button", { name: "Ideas" }));
    await waitFor(() => {
      expect(
        screen.queryByText("The order did not match the lists."),
      ).toBeNull();
    });
  });

  it("hover prefetches bars once", async () => {
    installEngine(LISTS);
    renderScreen();
    const grid = await screen.findByRole("grid", { name: "Core" });
    // Timers are faked only now: the grid is up and the engine has answered.
    vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout"] });
    const aapl = within(grid).getByRole("row", { name: /^AAPL\b/ });

    fireEvent.mouseEnter(aapl);
    for (let i = 0; i < 6; i++) fireEvent.mouseMove(aapl);
    await vi.advanceTimersByTimeAsync(149);
    expect(fetchBars).not.toHaveBeenCalled();
    fireEvent.mouseMove(aapl);
    await vi.advanceTimersByTimeAsync(1);
    await vi.advanceTimersByTimeAsync(0);
    expect(fetchBars).toHaveBeenCalledTimes(1);
    expect(fetchBars.mock.calls[0]?.[0]).toMatchObject({
      instrumentId: 10,
      tf: "1h",
      source: "alpaca",
      limit: 5000,
      adjust: "split",
      sessions: "regular",
    });

    // Moving about on the same row, focusing it, or returning does not fetch again.
    fireEvent.focus(aapl);
    await vi.advanceTimersByTimeAsync(300);
    fireEvent.mouseLeave(aapl);
    fireEvent.mouseEnter(aapl);
    await vi.advanceTimersByTimeAsync(300);
    expect(fetchBars).toHaveBeenCalledTimes(1);
  });

  it("leaving a row before the dwell cancels the prefetch", async () => {
    installEngine(LISTS);
    renderScreen();
    const grid = await screen.findByRole("grid", { name: "Core" });
    // Timers are faked only now: the grid is up and the engine has answered.
    vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout"] });
    const aapl = within(grid).getByRole("row", { name: /^AAPL\b/ });
    const msft = within(grid).getByRole("row", { name: /^MSFT\b/ });
    fireEvent.mouseEnter(aapl);
    await vi.advanceTimersByTimeAsync(100);
    fireEvent.mouseLeave(aapl);
    fireEvent.mouseEnter(msft);
    await vi.advanceTimersByTimeAsync(100);
    fireEvent.blur(msft);
    await vi.advanceTimersByTimeAsync(500);
    expect(fetchBars).not.toHaveBeenCalled();
  });

  it("adding unknown symbol POSTs instrument then items", async () => {
    installEngine(LISTS, {
      hits: [
        {
          provider: "alpaca",
          provider_symbol: "ACME",
          symbol: "ACME",
          name: "Acme Corp",
          asset_class: "equity",
          status: "active",
          instrument_id: null,
        },
        {
          provider: "alpaca",
          provider_symbol: "AAPL",
          symbol: "AAPL",
          name: "AAPL Inc.",
          asset_class: "equity",
          status: "active",
          instrument_id: 10,
        },
      ],
    });
    const user = userEvent.setup();
    renderScreen();
    await screen.findByRole("grid", { name: "Core" });
    await user.click(screen.getByRole("button", { name: "Add a symbol" }));
    const dialog = await screen.findByRole("dialog", { name: "Add a symbol" });
    const search = within(dialog).getByRole("combobox", {
      name: "Search symbols",
    });
    await user.type(search, "ACME");

    const option = await within(dialog).findByRole("option", { name: /ACME/ });
    // One request for the finished word, not one per keystroke.
    expect(calls("get", "/instruments/search")).toHaveLength(1);
    expect(calls("get", "/instruments/search")[0]?.[2]).toMatchObject({
      query: { q: "ACME" },
    });
    // A symbol already in the list cannot be picked twice.
    expect(
      within(dialog)
        .getByRole("option", { name: /AAPL/ })
        .getAttribute("aria-disabled"),
    ).toBe("true");

    await user.click(option);
    await waitFor(() => {
      expect(calls("put", "/watchlists/{watchlist_id}/items")).toHaveLength(1);
    });
    expect(calls("post", "/instruments")[0]?.[2].body).toEqual({
      provider: "alpaca",
      provider_symbol: "ACME",
    });
    expect(
      calls("put", "/watchlists/{watchlist_id}/items")[0]?.[2],
    ).toMatchObject({
      path: { watchlist_id: 1 },
      body: [10, 11, 500],
    });
    const order = apiCall.mock.calls.map(([m, p]) => `${m} ${p}`);
    expect(order.indexOf("post /instruments")).toBeLessThan(
      order.lastIndexOf("put /watchlists/{watchlist_id}/items"),
    );
  });

  it("adding a known symbol skips POST /instruments, and Enter picks the highlighted result", async () => {
    installEngine(LISTS, {
      hits: [
        {
          provider: "binance",
          provider_symbol: "BTCUSDT",
          symbol: "BTCUSDT",
          name: null,
          asset_class: "crypto",
          status: "active",
          instrument_id: 77,
        },
      ],
    });
    const user = userEvent.setup();
    renderScreen();
    await screen.findByRole("grid", { name: "Core" });
    await user.click(screen.getByRole("button", { name: "Add a symbol" }));
    const search = await screen.findByRole("combobox", {
      name: "Search symbols",
    });
    await user.type(search, "BTC");
    await screen.findByRole("option", { name: /BTCUSDT/ });
    await user.keyboard("{Enter}");
    await waitFor(() => {
      expect(calls("put", "/watchlists/{watchlist_id}/items")).toHaveLength(1);
    });
    expect(calls("post", "/instruments")).toHaveLength(0);
    expect(
      calls("put", "/watchlists/{watchlist_id}/items")[0]?.[2],
    ).toMatchObject({
      body: [10, 11, 77],
    });
  });

  it("long search results are virtualised", async () => {
    const hits = Array.from({ length: 400 }, (_, i) => ({
      provider: "alpaca",
      provider_symbol: `S${String(i)}`,
      symbol: `S${String(i)}`,
      name: `Symbol ${String(i)}`,
      asset_class: "equity",
      status: "active",
      instrument_id: null,
    }));
    installEngine(LISTS, { hits });
    const user = userEvent.setup();
    renderScreen();
    await screen.findByRole("grid", { name: "Core" });
    await user.click(screen.getByRole("button", { name: "Add a symbol" }));
    await user.type(
      await screen.findByRole("combobox", { name: "Search symbols" }),
      "S",
    );
    await screen.findByRole("option", { name: /^S0,/ });
    const rendered = screen.getAllByRole("option").length;
    expect(rendered).toBeGreaterThan(5);
    expect(rendered).toBeLessThan(60);
  });

  it("sync list offline shows OfflineBlocked", async () => {
    installEngine(LISTS, {
      syncError: new EngineApiError(
        409,
        "network.blocked",
        "Offline mode is on, so Quantora did not contact any data provider.",
        "Switch to Sync mode to fetch bars.",
      ),
    });
    const user = userEvent.setup();
    renderScreen();
    await screen.findByRole("grid", { name: "Core" });
    await user.click(screen.getByRole("button", { name: "Sync list" }));
    expect(
      await screen.findByText(
        "Offline mode is on, so Quantora did not contact any data provider.",
      ),
    ).toBeTruthy();
    expect(screen.getByText("Switch to Sync mode to fetch bars.")).toBeTruthy();
    expect(
      screen.getByRole("button", { name: "Switch to Sync mode" }),
    ).toBeTruthy();
    expect(
      calls("post", "/sync/watchlist/{watchlist_id}")[0]?.[2],
    ).toMatchObject({
      path: { watchlist_id: 1 },
    });
  });

  it("sync list reports what was queued", async () => {
    installEngine(LISTS);
    const user = userEvent.setup();
    renderScreen();
    await screen.findByRole("grid", { name: "Core" });
    await user.click(screen.getByRole("button", { name: "Sync list" }));
    expect(await screen.findByText("Syncing 2 datasets.")).toBeTruthy();
  });
});
