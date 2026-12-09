// @vitest-environment jsdom
import { cleanup, screen, waitFor, within } from "@testing-library/react";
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

import { EngineApiError } from "../engine/errors";
import type { components } from "../engine/schema";
import { useDataTab } from "../state/dataTab";
import { useEngineStatus } from "../state/engineStatus";
import { useUi } from "../state/ui";
import { newClient, renderWith, task } from "../screens/Data/testing";
import { CommandPalette } from "./CommandPalette";
import { installPaletteShortcut, usePalette } from "./store";

type SettingsT = components["schemas"]["Settings"];

const apiCall = vi.hoisted(() =>
  vi.fn<(method: string, path: string, opts?: unknown) => Promise<unknown>>(),
);
vi.mock("../engine/client", () => ({ api: apiCall }));

type Call = [method: string, path: string, opts?: Record<string, unknown>];
const calls = (method: string, path: string) =>
  (apiCall.mock.calls as Call[]).filter(([m, p]) => m === method && p === path);

let current: SettingsT;
let running: ReturnType<typeof task>[];
let syncError: EngineApiError | null;
let removeShortcut: () => void;

beforeAll(() => {
  window.matchMedia = (query: string) =>
    ({ matches: false, media: query }) as MediaQueryList;
  globalThis.ResizeObserver = class {
    observe() {
      /* no layout in jsdom */
    }
    unobserve() {
      /* no layout in jsdom */
    }
    disconnect() {
      /* no layout in jsdom */
    }
  };
  Element.prototype.scrollIntoView = () => {
    /* no layout in jsdom */
  };
});

beforeEach(() => {
  useEngineStatus.setState({ status: { kind: "ready" } } as never);
  useUi.getState().reset();
  usePalette.setState({ open: false, returnTo: null });
  useDataTab.setState({ tab: "providers", preset: undefined });
  document.documentElement.dataset.theme = "dark";
  delete document.documentElement.dataset.updown;
  current = {
    audit_retention_days: 180,
    default_tf: "1D",
    display_tz: "exchange",
    network_mode: "sync",
    onboarded: true,
    profile_override: null,
    refresh_on_launch: false,
    llm_backend: "api_key",
    llm_confirm_each_run: true,
    llm_max_input_chars: 60000,
    sessions: "regular",
    theme: "dark",
    updown: "standard",
  };
  running = [];
  syncError = null;
  apiCall.mockReset();
  apiCall.mockImplementation((method, path, raw) => {
    const o = (raw ?? {}) as { body?: Record<string, unknown> };
    if (method === "get" && path === "/settings")
      return Promise.resolve({ ...current });
    if (method === "get" && path === "/tasks")
      return Promise.resolve({ items: running, total: running.length });
    if (method === "get" && path === "/instruments/search")
      return Promise.resolve([
        {
          asset_class: "equity",
          provider: "alpaca",
          provider_symbol: "AAPL",
          symbol: "AAPL",
          name: "Apple Inc.",
          instrument_id: 7,
        },
      ]);
    if (method === "post" && path === "/sync") {
      if (syncError) return Promise.reject(syncError);
      return Promise.resolve({ task_ids: ["t1"] });
    }
    if (method === "put" && path === "/settings") {
      current = { ...current, ...o.body };
      return Promise.resolve({ ...current });
    }
    if (method === "put" && path === "/settings/network-mode") {
      current = { ...current, network_mode: o.body?.mode } as SettingsT;
      return Promise.resolve({ ...current });
    }
    return Promise.resolve({});
  });
  removeShortcut = installPaletteShortcut(window, { mac: true });
});

afterEach(() => {
  removeShortcut();
  cleanup();
});

function show() {
  return renderWith(
    newClient(),
    <>
      <button type="button">Opener</button>
      <CommandPalette />
    </>,
  );
}

describe("Command palette", () => {
  it("cmd+k opens and esc restores focus", async () => {
    const user = userEvent.setup();
    show();
    const opener = screen.getByRole("button", { name: "Opener" });
    opener.focus();
    await user.keyboard("{Meta>}k{/Meta}");
    const input = await screen.findByRole("combobox");
    expect(
      screen.getByRole("dialog", { name: "Command palette" }),
    ).toBeTruthy();
    expect(document.activeElement).toBe(input);
    await user.keyboard("{Escape}");
    await waitFor(() => {
      expect(screen.queryByRole("dialog")).toBeNull();
    });
    expect(document.activeElement).toBe(opener);
  });

  it("lists every screen under Go to and opens one", async () => {
    const user = userEvent.setup();
    show();
    usePalette.getState().show();
    for (const name of [
      "Dashboard",
      "Asset",
      "Watchlists",
      "Data",
      "System",
      "Settings",
    ]) {
      expect(await screen.findByRole("option", { name })).toBeTruthy();
    }
    await user.click(screen.getByRole("option", { name: "Watchlists" }));
    expect(useUi.getState().screen).toBe("watchlists");
    await waitFor(() => {
      expect(screen.queryByRole("dialog")).toBeNull();
    });
  });

  it("typing a symbol searches engine and opens asset", async () => {
    const user = userEvent.setup();
    show();
    usePalette.getState().show();
    await user.type(await screen.findByRole("combobox"), "aapl");
    const hit = await screen.findByRole("option", { name: /AAPL/ });
    expect(calls("get", "/instruments/search")[0]?.[2]).toMatchObject({
      query: { q: "aapl" },
    });
    // One request for the finished word, not one per key.
    expect(calls("get", "/instruments/search")).toHaveLength(1);
    await user.click(hit);
    await waitFor(() => {
      expect(useUi.getState().screen).toBe("asset");
    });
    expect(useUi.getState().assetInstrumentId).toBe(7);
  });

  it("timeframe group only on asset", async () => {
    const user = userEvent.setup();
    show();
    usePalette.getState().show();
    await screen.findByRole("option", { name: "Dashboard" });
    expect(screen.queryByRole("group", { name: "Timeframe" })).toBeNull();
    usePalette.getState().hide();

    useUi.setState({
      screen: "asset",
      assetShown: {
        instrumentId: 7,
        symbol: "AAPL",
        tf: "1D",
        timeframes: ["1h", "1D"],
      },
    });
    usePalette.getState().show();
    const group = await screen.findByRole("group", { name: "Timeframe" });
    await user.click(within(group).getByRole("option", { name: "1h" }));
    expect(useUi.getState().assetTf).toBe("1h");
  });

  it("syncs the open dataset and says what offline blocked", async () => {
    useUi.setState({
      screen: "asset",
      assetShown: {
        instrumentId: 7,
        symbol: "AAPL",
        tf: "1D",
        timeframes: ["1D"],
      },
    });
    syncError = new EngineApiError(
      409,
      "network.blocked",
      "Offline mode is on, so nothing was sent.",
      "Switch to Sync mode to fetch bars.",
    );
    const user = userEvent.setup();
    show();
    usePalette.getState().show();
    await user.click(
      await screen.findByRole("option", { name: "Sync AAPL 1D" }),
    );
    expect(calls("post", "/sync")[0]?.[2]).toMatchObject({
      body: { instrument_ids: [7], timeframes: ["1D"] },
    });
    expect(
      await screen.findByText("Offline mode is on, so nothing was sent."),
    ).toBeTruthy();
    expect(
      screen.getByRole("button", { name: "Switch to Sync mode" }),
    ).toBeTruthy();
  });

  it("import and export open the Data tabs", async () => {
    const user = userEvent.setup();
    show();
    usePalette.getState().show();
    await user.click(
      await screen.findByRole("option", { name: "Import a file" }),
    );
    expect(useUi.getState().screen).toBe("data");
    expect(useDataTab.getState().tab).toBe("import");
    usePalette.getState().show();
    await user.click(await screen.findByRole("option", { name: "Export…" }));
    expect(useDataTab.getState().tab).toBe("export");
  });

  it("switch to offline from palette asks when tasks run", async () => {
    running = [task("t1", { state: "running" })];
    const user = userEvent.setup();
    show();
    usePalette.getState().show();
    await user.click(
      await screen.findByRole("option", { name: "Switch to Offline mode" }),
    );
    const dialog = await screen.findByRole("alertdialog");
    expect(calls("put", "/settings/network-mode")).toHaveLength(0);
    await user.click(
      within(dialog).getByRole("button", {
        name: "Stop network tasks and go offline",
      }),
    );
    await waitFor(() => {
      expect(calls("put", "/settings/network-mode")[0]?.[2]?.body).toEqual({
        mode: "offline",
      });
    });
  });

  it("switching to offline with nothing running does not ask", async () => {
    const user = userEvent.setup();
    show();
    usePalette.getState().show();
    await user.click(
      await screen.findByRole("option", { name: "Switch to Offline mode" }),
    );
    await waitFor(() => {
      expect(calls("put", "/settings/network-mode")).toHaveLength(1);
    });
    expect(screen.queryByRole("alertdialog")).toBeNull();
  });

  it("toggles the theme from the applied look", async () => {
    const user = userEvent.setup();
    show();
    usePalette.getState().show();
    await user.click(
      await screen.findByRole("option", { name: "Use Daylight theme" }),
    );
    expect(document.documentElement.dataset.theme).toBe("daylight");
    await waitFor(() => {
      expect(calls("put", "/settings")[0]?.[2]?.body).toEqual({
        theme: "daylight",
      });
    });
  });
});

describe("the palette shortcut and first run", () => {
  function press(init: KeyboardEventInit, target: EventTarget = window) {
    const e = new KeyboardEvent("keydown", {
      key: "k",
      bubbles: true,
      cancelable: true,
      ...init,
    });
    target.dispatchEvent(e);
    return e;
  }

  it("on macOS only Cmd+K opens it: Ctrl+K stays the text fields' kill-line", () => {
    removeShortcut();
    removeShortcut = installPaletteShortcut(window, { mac: true });
    const ctrl = press({ ctrlKey: true });
    expect(usePalette.getState().open).toBe(false);
    expect(ctrl.defaultPrevented).toBe(false);
    press({ metaKey: true });
    expect(usePalette.getState().open).toBe(true);
  });

  it("elsewhere Ctrl+K opens it", () => {
    removeShortcut();
    removeShortcut = installPaletteShortcut(window, { mac: false });
    press({ ctrlKey: true });
    expect(usePalette.getState().open).toBe(true);
  });

  it("a held key does not toggle it over and over", () => {
    removeShortcut();
    removeShortcut = installPaletteShortcut(window, { mac: true });
    press({ metaKey: true });
    press({ metaKey: true, repeat: true });
    press({ metaKey: true, repeat: true });
    expect(usePalette.getState().open).toBe(true);
  });

  it("does not open over another dialog", () => {
    removeShortcut();
    removeShortcut = installPaletteShortcut(window, { mac: true });
    const other = document.createElement("div");
    other.setAttribute("role", "alertdialog");
    document.body.append(other);
    try {
      press({ metaKey: true });
      expect(usePalette.getState().open).toBe(false);
    } finally {
      other.remove();
    }
  });

  it("before onboarding ends it offers only Appearance and Mode", async () => {
    current = { ...current, onboarded: false };
    show();
    usePalette.getState().show();
    expect(
      await screen.findByRole("option", { name: "Switch to Sync mode" }),
    ).toBeTruthy();
    expect(
      screen.getByRole("option", { name: "Use Daylight theme" }),
    ).toBeTruthy();
    expect(screen.queryByRole("option", { name: "Dashboard" })).toBeNull();
    expect(screen.queryByRole("option", { name: "Import a file" })).toBeNull();
    expect(screen.queryByRole("group", { name: "Symbols" })).toBeNull();
  });
});

describe("the palette's symbol list", () => {
  it("is virtualised: a hundred hits mount only the rows in view", async () => {
    apiCall.mockImplementation((method, path) => {
      if (method === "get" && path === "/settings")
        return Promise.resolve({ ...current });
      if (method === "get" && path === "/instruments/search")
        return Promise.resolve(
          Array.from({ length: 100 }, (_, i) => ({
            asset_class: "crypto",
            provider: "binance",
            provider_symbol: `C${String(i)}USDT`,
            symbol: `C${String(i)}USDT`,
            name: null,
            instrument_id: i + 1,
          })),
        );
      return Promise.resolve({});
    });
    const user = userEvent.setup();
    show();
    usePalette.getState().show();
    await user.type(await screen.findByRole("combobox"), "usdt");
    const group = await screen.findByRole("group", { name: "Symbols" });
    const rows = await within(group).findAllByRole("option");
    expect(rows.length).toBeGreaterThan(5);
    expect(rows.length).toBeLessThan(100);
    expect(rows[0]?.getAttribute("aria-setsize")).toBe("100");
    expect(rows[0]?.textContent).toBe("C0USDT");
  });

  it("End reaches the last symbol", async () => {
    apiCall.mockImplementation((method, path) => {
      if (method === "get" && path === "/settings")
        return Promise.resolve({ ...current });
      if (method === "get" && path === "/instruments/search")
        return Promise.resolve(
          Array.from({ length: 500 }, (_, i) => ({
            asset_class: "crypto",
            provider: "binance",
            provider_symbol: `C${String(i)}USDT`,
            symbol: `C${String(i)}USDT`,
            name: null,
            instrument_id: i + 1,
          })),
        );
      return Promise.resolve({});
    });
    const user = userEvent.setup();
    show();
    usePalette.getState().show();
    await user.type(await screen.findByRole("combobox"), "zzusdt");
    const group = await screen.findByRole("group", { name: "Symbols" });
    await within(group).findAllByRole("option");
    await user.keyboard("{End}");
    const selected = within(group)
      .getAllByRole("option")
      .filter((o) => o.getAttribute("aria-selected") === "true");
    expect(selected.map((o) => o.textContent)).toEqual(["C499USDT"]);
  });
});
