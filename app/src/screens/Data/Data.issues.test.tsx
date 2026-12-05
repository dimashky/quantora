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

type Issue = components["schemas"]["IssueOut"];
type Call = [method: string, path: string, opts?: unknown];
interface IssueQuery {
  instrument_id?: number;
  tf?: string;
  source?: string;
  kind?: string;
  limit?: number;
  offset?: number;
}
const issueQueries = () =>
  (apiCall.mock.calls as Call[])
    .filter(([m, p]) => m === "get" && p === "/issues")
    .map(([, , o]) => (o as { query: IssueQuery }).query);

const HOUR = 3_600_000;
const OLD = Date.UTC(2023, 4, 2, 13);

function issue(id: number, extra: Partial<Issue> = {}): Issue {
  return {
    id,
    instrument_id: 2,
    timeframe: "1h",
    source: "binance",
    kind: "outlier",
    ts_start: NOW - id * HOUR,
    ts_end: NOW - id * HOUR,
    detail: "Return beyond 6 MAD",
    detected_at: NOW,
    ...extra,
  };
}

const INSTRUMENTS = [
  instrument(2, "BTCUSDT", "binance", "crypto"),
  instrument(5, "ACME", "alpaca", "equity"),
];

const COVERAGE: Record<number, unknown[]> = {
  2: [
    { instrument_id: 2, timeframe: "1h", source: "binance", is_primary: true },
    {
      instrument_id: 2,
      timeframe: "1h",
      source: "import:btc.csv",
      is_primary: false,
    },
  ],
  5: [
    { instrument_id: 5, timeframe: "1D", source: "alpaca", is_primary: true },
  ],
};

let issues: Issue[];
let failure: EngineApiError | null;

function installEngine() {
  apiCall.mockImplementation((method, path, raw) => {
    const opts = (raw ?? {}) as {
      query?: IssueQuery;
      path?: { instrument_id?: number };
    };
    switch (`${method} ${path}`) {
      case "get /issues": {
        if (failure) return Promise.reject(failure);
        const q = opts.query ?? {};
        const hits = issues.filter(
          (i) =>
            (q.instrument_id === undefined ||
              i.instrument_id === q.instrument_id) &&
            (q.tf === undefined || i.timeframe === q.tf) &&
            (q.source === undefined || i.source === q.source) &&
            (q.kind === undefined || i.kind === q.kind),
        );
        const offset = q.offset ?? 0;
        const limit = q.limit ?? 100;
        return Promise.resolve({
          items: hits.slice(offset, offset + limit),
          total: hits.length,
        });
      }
      case "get /instruments":
        return Promise.resolve(INSTRUMENTS);
      case "get /instruments/{instrument_id}/coverage":
        return Promise.resolve(COVERAGE[opts.path?.instrument_id ?? -1] ?? []);
      case "get /settings":
        return Promise.resolve({ network_mode: "offline", display_tz: "utc" });
      default:
        return Promise.reject(new Error(`unexpected ${method} ${path}`));
    }
  });
}

function renderIssues() {
  return renderWith(newClient(), <Data />);
}

beforeAll(stubLayout);

beforeEach(() => {
  apiCall.mockReset();
  useUi.getState().reset();
  useDataTab.setState({ tab: "issues", preset: undefined });
  useEngineStatus.getState().reset();
  act(() => {
    useEngineStatus.getState().applyShellState({ kind: "ready", port: 7 });
  });
  issues = [
    issue(1),
    issue(2, { kind: "gap", detail: "3 bars missing" }),
    issue(3, { instrument_id: 5, timeframe: "1D", source: "alpaca" }),
    issue(4, { kind: "zero_volume", source: "import:btc.csv", ts_start: OLD }),
  ];
  failure = null;
  installEngine();
});

afterEach(() => {
  cleanup();
});

describe("Data, Issues", () => {
  it("lists issues with the chart's amber glyph for each kind", async () => {
    renderIssues();
    const grid = await screen.findByRole("grid", { name: "Issues" });
    expect(grid.getAttribute("aria-rowcount")).toBe("5");
    const gap = await within(grid).findByRole("row", { name: /^Gap, BTCUSDT/ });
    expect(gap.querySelector("svg.q-mark-glyph")).not.toBeNull();
    expect(within(gap).getByText("3 bars missing")).toBeTruthy();
    expect(within(gap).getByText("Gap")).toBeTruthy();
  });

  it("issues filter by kind queries engine", async () => {
    const user = userEvent.setup();
    renderIssues();
    const grid = await screen.findByRole("grid", { name: "Issues" });
    await within(grid).findByRole("row", { name: /^Outlier, BTCUSDT/ });

    await user.selectOptions(
      screen.getByRole("combobox", { name: "Kind" }),
      "gap",
    );
    await waitFor(() => {
      expect(issueQueries().some((q) => q.kind === "gap")).toBe(true);
    });
    // A new filter is a new list (a fresh grid).
    const filtered = () => screen.getByRole("grid", { name: "Issues" });
    await waitFor(() => {
      expect(
        within(filtered()).getByRole("row", { name: /^Gap, BTCUSDT/ }),
      ).toBeTruthy();
    });
    expect(
      within(filtered()).queryByRole("row", { name: /^Outlier/ }),
    ).toBeNull();
  });

  it("filters by instrument, timeframe and source, each sent to the engine", async () => {
    const user = userEvent.setup();
    renderIssues();
    await screen.findByRole("grid", { name: "Issues" });
    const source = screen.getByRole<HTMLSelectElement>("combobox", {
      name: "Source",
    });
    // Sources belong to an instrument: chosen once one is.
    expect(source.disabled).toBe(true);
    await user.selectOptions(
      screen.getByRole("combobox", { name: "Instrument" }),
      "2",
    );
    await user.selectOptions(
      screen.getByRole("combobox", { name: "Timeframe" }),
      "1h",
    );
    await waitFor(() => {
      expect(source.disabled).toBe(false);
    });
    await user.selectOptions(source, "import:btc.csv");
    await waitFor(() => {
      expect(issueQueries().at(-1)).toMatchObject({
        instrument_id: 2,
        tf: "1h",
        source: "import:btc.csv",
      });
    });
    const grid = screen.getByRole("grid", { name: "Issues" });
    expect(
      await within(grid).findByRole("row", { name: /^Zero volume, BTCUSDT/ }),
    ).toBeTruthy();
  });

  it("issue row opens asset at ts", async () => {
    const user = userEvent.setup();
    renderIssues();
    const grid = await screen.findByRole("grid", { name: "Issues" });
    await user.click(
      await within(grid).findByRole("row", { name: /^Zero volume, BTCUSDT/ }),
    );
    const ui = useUi.getState();
    expect(ui.screen).toBe("asset");
    expect(ui.assetInstrumentId).toBe(2);
    expect(ui.assetTf).toBe("1h");
    // The issue's own source, viewed (never made primary).
    expect(ui.assetSource).toBe("import:btc.csv");
    expect(ui.assetFocus?.ts).toBe(OLD);
    expect(apiCall.mock.calls.some(([m]) => m !== "get")).toBe(false);
  });

  it("Enter on an issue row opens asset at ts", async () => {
    const user = userEvent.setup();
    renderIssues();
    const grid = await screen.findByRole("grid", { name: "Issues" });
    const first = await within(grid).findByRole("row", {
      name: /^Outlier, BTCUSDT/,
    });
    act(() => {
      first.focus();
    });
    await user.keyboard("{ArrowDown}{Enter}");
    expect(useUi.getState()).toMatchObject({
      screen: "asset",
      assetInstrumentId: 2,
      assetTf: "1h",
      assetSource: "binance",
      assetFocus: { ts: NOW - 2 * HOUR },
    });
  });

  it("the import result's preset filters by instrument and source; a tab click clears it", async () => {
    const user = userEvent.setup();
    useDataTab.getState().open("issues", {
      instrumentId: 2,
      source: "import:btc.csv",
    });
    renderIssues();
    const grid = await screen.findByRole("grid", { name: "Issues" });
    expect(issueQueries()[0]).toMatchObject({
      instrument_id: 2,
      source: "import:btc.csv",
    });
    expect(
      screen.getByRole<HTMLSelectElement>("combobox", { name: "Instrument" })
        .value,
    ).toBe("2");
    await waitFor(() => {
      expect(
        screen.getByRole<HTMLSelectElement>("combobox", { name: "Source" })
          .value,
      ).toBe("import:btc.csv");
    });
    expect(
      await within(grid).findByRole("row", { name: /^Zero volume/ }),
    ).toBeTruthy();
    expect(within(grid).getAllByRole("row")).toHaveLength(2);

    await user.click(screen.getByRole("tab", { name: "Coverage" }));
    expect(useDataTab.getState().preset).toBeUndefined();
  });

  it("no issues for these filters: Clear filters brings every issue back", async () => {
    const user = userEvent.setup();
    renderIssues();
    await screen.findByRole("grid", { name: "Issues" });
    await user.selectOptions(
      screen.getByRole("combobox", { name: "Kind" }),
      "duplicate_in_source",
    );
    expect(await screen.findByText("No issues for these filters")).toBeTruthy();
    // The empty state's own action (the filter row has one too).
    const clears = screen.getAllByRole("button", { name: "Clear filters" });
    const last = clears.at(-1);
    if (last) await user.click(last);
    const grid = await screen.findByRole("grid", { name: "Issues" });
    expect(
      await within(grid).findByRole("row", { name: /^Outlier, BTCUSDT/ }),
    ).toBeTruthy();
    expect(
      screen.getByRole<HTMLSelectElement>("combobox", { name: "Kind" }).value,
    ).toBe("");
  });

  it("no issues at all: names the next action", async () => {
    const user = userEvent.setup();
    issues = [];
    renderIssues();
    expect(await screen.findByText("No issues found")).toBeTruthy();
    await user.click(screen.getByRole("button", { name: "View coverage" }));
    expect(useDataTab.getState().tab).toBe("coverage");
  });

  it("shows the engine's message and hint verbatim when issues fail", async () => {
    failure = new EngineApiError(
      500,
      "engine.internal",
      "Something went wrong in the engine.",
      "Restart the engine.",
    );
    renderIssues();
    expect(
      await screen.findByText("Something went wrong in the engine."),
    ).toBeTruthy();
    expect(screen.getByText("Restart the engine.")).toBeTruthy();
  });
});
