// @vitest-environment jsdom
import { act, cleanup, screen, waitFor, within } from "@testing-library/react";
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

import { EngineApiError } from "../../engine/errors";
import type { components } from "../../engine/schema";
import { useDataTab } from "../../state/dataTab";
import { useEngineStatus } from "../../state/engineStatus";
import { useUi } from "../../state/ui";
import { Data } from "./index";
import { NOW, instrument, newClient, renderWith, stubLayout } from "./testing";

const apiCall = vi.hoisted(() =>
  vi.fn<(method: string, path: string, opts?: unknown) => Promise<unknown>>(),
);
vi.mock("../../engine/client", () => ({ api: apiCall }));
vi.mock("@tauri-apps/api/core", () => ({
  invoke: () => Promise.reject(new Error("no shell in tests")),
  isTauri: () => false,
}));

type CoverageRow = components["schemas"]["CoverageRow"];
type Call = [method: string, path: string, opts?: unknown];
const calls = (method: string, path: string) =>
  (apiCall.mock.calls as Call[]).filter(([m, p]) => m === method && p === path);

const HOUR = 3_600_000;

function row(
  instrument_id: number,
  symbol: string,
  timeframe: string,
  source: string,
  extra: Partial<CoverageRow> = {},
): CoverageRow {
  return {
    instrument_id,
    symbol,
    asset_class: "crypto",
    timeframe,
    source,
    is_primary: true,
    start_ts: Date.UTC(2024, 0, 1),
    end_ts: Date.UTC(2026, 11, 3, 23),
    bar_count: 26_000,
    volume_scope: "single_venue",
    turnover_kind: "quote",
    derived_from: null,
    last_synced_at: NOW - HOUR,
    last_error: null,
    notes: null,
    ...extra,
  };
}

const INSTRUMENTS = [
  instrument(2, "BTCUSDT", "binance", "crypto"),
  instrument(5, "ACME", "alpaca", "equity"),
];

function installEngine(
  rows: CoverageRow[] | (() => Promise<never>),
  settings: Record<string, unknown> = {},
) {
  apiCall.mockImplementation((method, path, raw) => {
    const opts = (raw ?? {}) as { query?: { limit?: number; offset?: number } };
    switch (`${method} ${path}`) {
      case "get /coverage": {
        if (typeof rows === "function") return rows();
        const offset = opts.query?.offset ?? 0;
        const limit = opts.query?.limit ?? 100;
        return Promise.resolve({
          items: rows.slice(offset, offset + limit),
          total: rows.length,
        });
      }
      case "get /instruments":
        return Promise.resolve(INSTRUMENTS);
      case "get /settings":
        return Promise.resolve({
          network_mode: "offline",
          display_tz: "utc",
          ...settings,
        });
      default:
        return Promise.reject(new Error(`unexpected ${method} ${path}`));
    }
  });
}

function renderCoverage() {
  return renderWith(newClient(), <Data />);
}

beforeAll(stubLayout);

beforeEach(() => {
  apiCall.mockReset();
  useUi.getState().reset();
  useDataTab.setState({ tab: "coverage", preset: undefined });
  useEngineStatus.getState().reset();
  act(() => {
    useEngineStatus.getState().applyShellState({ kind: "ready", port: 7 });
  });
});

afterEach(() => {
  cleanup();
});

describe("Data, Coverage", () => {
  it("coverage renders 5k rows virtualised (DOM rows < 60)", async () => {
    installEngine(
      Array.from({ length: 5000 }, (_, i) =>
        row(i + 1, `SYM${String(i).padStart(4, "0")}`, "1h", "binance"),
      ),
    );
    renderCoverage();
    const grid = await screen.findByRole("grid", { name: "Coverage" });
    // Every dataset is counted (and the header row), but only those in view are drawn.
    expect(grid.getAttribute("aria-rowcount")).toBe("5001");
    await within(grid).findByText("SYM0000");
    const rows = within(grid).getAllByRole("row");
    expect(rows.length).toBeGreaterThan(1);
    expect(rows.length).toBeLessThan(60);
    // Read a page at a time, never the whole table.
    for (const [, , opts] of calls("get", "/coverage")) {
      expect((opts as { query: { limit: number } }).query.limit).toBe(500);
    }
  });

  it("shows each dataset's columns: primary, evidence kind, range, bars, sync and error", async () => {
    installEngine([
      row(2, "BTCUSDT", "1h", "binance"),
      row(2, "BTCUSDT", "1h", "import:btc.csv", {
        is_primary: false,
        bar_count: 1234,
        last_synced_at: null,
        last_error: "The file had 3 rows the engine could not read.",
      }),
      row(5, "ACME", "1h", "derived:alpaca-30m", {
        asset_class: "equity",
        derived_from: "30m",
      }),
    ]);
    renderCoverage();
    const grid = await screen.findByRole("grid", { name: "Coverage" });
    const headers = within(grid)
      .getAllByRole("columnheader")
      .map((h) => h.textContent);
    expect(headers).toEqual([
      "Instrument",
      "Timeframe",
      "Source",
      "Evidence",
      "Range",
      "Bars",
      "Last synced",
      "Last error",
    ]);

    const primary = await within(grid).findByRole("row", {
      name: /^BTCUSDT 1h binance, primary/,
    });
    expect(within(primary).getByText("Primary")).toBeTruthy();
    expect(within(primary).getByText("Observed")).toBeTruthy();
    expect(within(primary).getByText("26,000")).toBeTruthy();
    // Intraday ranges in the display zone (UTC here), with its name.
    expect(
      within(primary).getByText(
        "1 Jan 2024, 00:00 UTC – 3 Dec 2026, 23:00 UTC",
      ),
    ).toBeTruthy();

    const imported = within(grid).getByRole("row", {
      name: /^BTCUSDT 1h import:btc\.csv/,
    });
    expect(within(imported).queryByText("Primary")).toBeNull();
    expect(within(imported).getByText("1,234")).toBeTruthy();
    expect(within(imported).getByText("Never")).toBeTruthy();
    expect(
      within(imported).getByText(
        "The file had 3 rows the engine could not read.",
      ),
    ).toBeTruthy();

    // A derived source is calculated, never stored as such.
    const derived = within(grid).getByRole("row", { name: /^ACME 1h/ });
    expect(within(derived).getByText("Calculated")).toBeTruthy();
  });

  it("a row opens Asset on that dataset, its source included, without changing the primary", async () => {
    const user = userEvent.setup();
    installEngine([
      row(2, "BTCUSDT", "1h", "binance"),
      row(2, "BTCUSDT", "1h", "import:btc.csv", { is_primary: false }),
      row(2, "BTCUSDT", "1D", "binance"),
    ]);
    renderCoverage();
    const grid = await screen.findByRole("grid", { name: "Coverage" });
    await user.click(
      await within(grid).findByRole("row", {
        name: /^BTCUSDT 1h import:btc\.csv/,
      }),
    );
    const ui = useUi.getState();
    expect(ui.screen).toBe("asset");
    expect(ui.assetInstrumentId).toBe(2);
    expect(ui.assetTf).toBe("1h");
    expect(ui.assetSource).toBe("import:btc.csv");
    expect(ui.assetFocus).toBeNull();
    // Viewing a source is not choosing it: nothing is written.
    expect(apiCall.mock.calls.some(([m]) => m !== "get")).toBe(false);
  });

  it("rows are keyboard-operable: arrows move, Enter opens", async () => {
    const user = userEvent.setup();
    installEngine([
      row(2, "BTCUSDT", "1h", "binance"),
      row(2, "BTCUSDT", "1D", "binance"),
    ]);
    renderCoverage();
    const grid = await screen.findByRole("grid", { name: "Coverage" });
    const first = await within(grid).findByRole("row", {
      name: /^BTCUSDT 1h binance/,
    });
    expect(first.tabIndex).toBe(0);
    act(() => {
      first.focus();
    });
    await user.keyboard("{ArrowDown}");
    const second = within(grid).getByRole("row", {
      name: /^BTCUSDT 1D binance/,
    });
    expect(document.activeElement).toBe(second);
    await user.keyboard("{Enter}");
    expect(useUi.getState()).toMatchObject({
      screen: "asset",
      assetInstrumentId: 2,
      assetTf: "1D",
      assetSource: "binance",
    });
  });

  it("no datasets: names the next action, sync or import", async () => {
    const user = userEvent.setup();
    installEngine([]);
    renderCoverage();
    expect(await screen.findByText("No datasets yet")).toBeTruthy();
    await user.click(screen.getByRole("button", { name: "Import a file" }));
    expect(useDataTab.getState().tab).toBe("import");
  });

  it("no datasets: Sync opens Sync jobs", async () => {
    const user = userEvent.setup();
    installEngine([]);
    renderCoverage();
    await user.click(
      await screen.findByRole("button", { name: "Sync a dataset" }),
    );
    expect(useDataTab.getState().tab).toBe("sync");
  });

  it("shows the engine's message and hint verbatim when coverage fails", async () => {
    installEngine(() =>
      Promise.reject(
        new EngineApiError(
          500,
          "engine.internal",
          "Something went wrong in the engine.",
          "Restart the engine.",
        ),
      ),
    );
    renderCoverage();
    expect(
      await screen.findByText("Something went wrong in the engine."),
    ).toBeTruthy();
    expect(screen.getByText("Restart the engine.")).toBeTruthy();
    await waitFor(() => {
      expect(screen.getByRole("button", { name: "Try again" })).toBeTruthy();
    });
  });
});
