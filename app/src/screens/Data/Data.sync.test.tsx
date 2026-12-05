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
import { applyEvent } from "../../engine/events";
import type { TaskPage, TaskRecord } from "../../engine/queries";
import { useDataTab } from "../../state/dataTab";
import { useEngineStatus } from "../../state/engineStatus";
import { useSystem } from "../../state/system";
import { useUi } from "../../state/ui";
import { Data } from "./index";
import {
  alpacaRow,
  binanceRow,
  instrument,
  newClient,
  renderWith,
  stubLayout,
  task,
} from "./testing";

const apiCall = vi.hoisted(() =>
  vi.fn<(method: string, path: string, opts?: unknown) => Promise<unknown>>(),
);
vi.mock("../../engine/client", () => ({ api: apiCall }));
vi.mock("@tauri-apps/api/core", () => ({
  invoke: () => Promise.reject(new Error("no shell in tests")),
  isTauri: () => false,
}));

type Call = [method: string, path: string, opts?: unknown];
const calls = (method: string, path: string) =>
  (apiCall.mock.calls as Call[]).filter(([m, p]) => m === method && p === path);

interface Engine {
  tasks: TaskRecord[];
  syncError?: EngineApiError;
}
let engine: Engine;

const INSTRUMENTS = [
  instrument(1, "BTCUSDT", "binance", "crypto"),
  instrument(2, "AAPL", "alpaca", "equity"),
  instrument(3, "ETHUSDT", "binance", "crypto"),
  instrument(4, "MYFILE", "import", "equity"),
];

function installEngine(extra: Partial<Engine> = {}) {
  engine = { tasks: [], ...extra };
  apiCall.mockImplementation((method, path, raw) => {
    const opts = (raw ?? {}) as {
      path?: { task_id?: string };
      query?: { limit?: number; offset?: number };
    };
    const id = opts.path?.task_id;
    const setState = (state: TaskRecord["state"]) => {
      const t = engine.tasks.find((x) => x.id === id);
      if (t) t.state = state;
      return Promise.resolve(t);
    };
    switch (`${method} ${path}`) {
      case "get /providers":
        return Promise.resolve([alpacaRow(), binanceRow()]);
      case "get /instruments":
        return Promise.resolve(INSTRUMENTS);
      case "get /tasks": {
        const offset = opts.query?.offset ?? 0;
        const limit = opts.query?.limit ?? 100;
        const page: TaskPage = {
          items: structuredClone(engine.tasks.slice(offset, offset + limit)),
          total: engine.tasks.length,
        };
        return Promise.resolve(page);
      }
      case "post /sync":
        return engine.syncError
          ? Promise.reject(engine.syncError)
          : Promise.resolve({ task_ids: ["n1", "n2"], skipped: [] });
      case "post /tasks/{task_id}/pause":
        return setState("paused");
      case "post /tasks/{task_id}/resume":
        return setState("queued");
      case "post /tasks/{task_id}/cancel":
        return setState("cancelled");
      case "put /settings/network-mode":
        return Promise.resolve({ network_mode: "sync" });
      default:
        return Promise.reject(new Error(`unexpected ${method} ${path}`));
    }
  });
}

beforeAll(stubLayout);

beforeEach(() => {
  apiCall.mockReset();
  useUi.getState().reset();
  useSystem.getState().reset();
  useDataTab.setState({ tab: "sync", preset: undefined });
  useEngineStatus.getState().reset();
  act(() => {
    useEngineStatus.getState().applyShellState({ kind: "ready", port: 7 });
  });
  installEngine();
});

afterEach(() => {
  cleanup();
});

function rowAt(rows: HTMLElement[], i: number): HTMLElement {
  const row = rows[i];
  if (row === undefined) throw new Error(`no row ${String(i)}`);
  return row;
}

function taskList() {
  return screen.getByRole("list", { name: "Tasks" });
}

describe("Sync jobs: the form", () => {
  it("sync form posts selected ids and timeframes", async () => {
    const user = userEvent.setup();
    renderWith(newClient(), <Data />);
    const form = await screen.findByRole("form", { name: "Start a sync" });
    // Only instruments a provider can sync are offered.
    await within(form).findByRole("checkbox", { name: /BTCUSDT/ });
    expect(within(form).queryByRole("checkbox", { name: /MYFILE/ })).toBeNull();

    await user.click(within(form).getByRole("checkbox", { name: /BTCUSDT/ }));
    await user.click(within(form).getByRole("checkbox", { name: /ETHUSDT/ }));
    await user.click(within(form).getByRole("button", { name: "1h" }));
    await user.click(within(form).getByRole("button", { name: "1D" }));
    await user.type(within(form).getByLabelText(/Start from/), "2024-01-01");
    await user.click(within(form).getByRole("button", { name: /^Sync/ }));

    await waitFor(() => {
      expect(calls("post", "/sync")).toHaveLength(1);
    });
    expect(calls("post", "/sync")[0]?.[2]).toEqual({
      body: {
        instrument_ids: [1, 3],
        timeframes: ["1h", "1D"],
        start_ms: Date.UTC(2024, 0, 1),
      },
    });
    expect(await within(form).findByText("2 sync tasks queued")).toBeTruthy();
  });

  it("offers only the timeframes every selected provider serves", async () => {
    const user = userEvent.setup();
    renderWith(newClient(), <Data />);
    const form = await screen.findByRole("form", { name: "Start a sync" });
    await user.click(
      await within(form).findByRole("checkbox", { name: /AAPL/ }),
    );
    // Alpaca serves no native 1h: equity 1h is built from 30m bars.
    expect(within(form).queryByRole("button", { name: "1h" })).toBeNull();
    expect(within(form).getByRole("button", { name: "30m" })).toBeTruthy();
  });

  it("offline refusal offers the switch to Sync mode", async () => {
    const user = userEvent.setup();
    installEngine({
      syncError: new EngineApiError(
        409,
        "network.blocked",
        "Offline mode is on, so Quantora did not start the sync.",
        "Switch to Sync mode to let Quantora fetch data.",
      ),
    });
    renderWith(newClient(), <Data />);
    const form = await screen.findByRole("form", { name: "Start a sync" });
    await user.click(
      await within(form).findByRole("checkbox", { name: /BTCUSDT/ }),
    );
    await user.click(within(form).getByRole("button", { name: "1D" }));
    await user.click(within(form).getByRole("button", { name: /^Sync/ }));
    expect(
      await within(form).findByRole("button", { name: "Switch to Sync mode" }),
    ).toBeTruthy();
  });
});

describe("Sync jobs: the task list", () => {
  it("lists sync tasks newest first, paged 100, with notes under the row", async () => {
    installEngine({
      tasks: [
        task("t1", {
          state: "waiting_resources",
          notes: ["Held: memory pressure"],
        }),
        task("t2", {
          state: "completed",
          progress: 1,
          params: { instrument_id: 2, tf: "1D" },
        }),
      ],
    });
    renderWith(newClient(), <Data />);
    await screen.findByText("Held: memory pressure");
    const rows = within(taskList()).getAllByRole("listitem");
    expect(rows).toHaveLength(2);
    expect(rows[0]?.textContent).toContain("BTCUSDT 1h");
    expect(rows[1]?.textContent).toContain("AAPL 1D");
    const query = (calls("get", "/tasks")[0]?.[2] ?? {}) as {
      query?: Record<string, unknown>;
    };
    expect(query.query).toEqual({ limit: 100, offset: 0 });
  });

  it("lists every task kind with its label and subject", async () => {
    installEngine({
      tasks: [
        task("i1", {
          type: "import_file",
          state: "interrupted",
          params: { path: "/Users/me/bars.csv", instrument_id: 2, tf: "1D" },
        }),
        task("e1", {
          type: "export_bars",
          state: "completed",
          params: { instrument_id: 1, tf: "1h", dest: "/tmp/btc.parquet" },
        }),
        task("r1", {
          type: "refresh_symbol_universe",
          state: "queued",
          params: { provider: "binance" },
        }),
        task("s1", { state: "running" }),
      ],
    });
    renderWith(newClient(), <Data />);
    await screen.findByText("bars.csv into AAPL 1D");
    const rows = within(taskList()).getAllByRole("listitem");
    expect(
      rows.map((r) => r.querySelector(".q-sync-kind")?.textContent),
    ).toEqual(["Import", "Export", "Symbol list", "Sync"]);
    expect(rows[1]?.textContent).toContain("BTCUSDT 1h to btc.parquet");
    expect(rows[2]?.textContent).toContain("Binance");
    expect(rows[3]?.textContent).toContain("BTCUSDT 1h");
    // Actions stay as the engine allows per state.
    expect(
      within(rowAt(rows, 0)).getByRole("button", {
        name: "Resume import bars.csv into AAPL 1D",
      }),
    ).toBeTruthy();
    expect(within(rowAt(rows, 1)).queryByRole("button")).toBeNull();
  });

  it("cancel asks for confirmation", async () => {
    const user = userEvent.setup();
    installEngine({ tasks: [task("t1", { state: "running" })] });
    renderWith(newClient(), <Data />);
    await screen.findByText("BTCUSDT 1h");
    await user.click(
      within(taskList()).getByRole("button", { name: "Cancel BTCUSDT 1h" }),
    );
    const dialog = await screen.findByRole("alertdialog");
    expect(calls("post", "/tasks/{task_id}/cancel")).toHaveLength(0);
    await user.click(
      within(dialog).getByRole("button", { name: "Cancel the sync" }),
    );
    await waitFor(() => {
      expect(calls("post", "/tasks/{task_id}/cancel")).toHaveLength(1);
    });
    expect(calls("post", "/tasks/{task_id}/cancel")[0]?.[2]).toEqual({
      path: { task_id: "t1" },
    });
  });

  it("pause goes straight through", async () => {
    const user = userEvent.setup();
    installEngine({ tasks: [task("t1", { state: "running" })] });
    renderWith(newClient(), <Data />);
    await screen.findByText("BTCUSDT 1h");
    await user.click(
      within(taskList()).getByRole("button", { name: "Pause BTCUSDT 1h" }),
    );
    await waitFor(() => {
      expect(calls("post", "/tasks/{task_id}/pause")).toHaveLength(1);
    });
    expect(
      await within(taskList()).findByRole("button", {
        name: "Resume BTCUSDT 1h",
      }),
    ).toBeTruthy();
  });

  it("task progress updates from events", async () => {
    installEngine({ tasks: [task("t1", { state: "running", progress: 0.1 })] });
    const qc = newClient();
    renderWith(qc, <Data />);
    await screen.findByText("10%");
    act(() => {
      applyEvent(qc, {
        type: "task.progress",
        data: { id: "t1", progress: 0.62, message: "Fetched 2024-03" },
      });
    });
    expect(await screen.findByText("62%")).toBeTruthy();
    expect(screen.getByText("Fetched 2024-03")).toBeTruthy();
    act(() => {
      applyEvent(qc, {
        type: "task.state",
        data: { ...task("t1", { state: "completed", progress: 1 }) },
      });
    });
    expect(await within(taskList()).findByText("Completed")).toBeTruthy();
  });

  it("names the next action when there are no sync tasks", async () => {
    renderWith(newClient(), <Data />);
    expect(
      await screen.findByText(
        "No tasks yet. Choose instruments and timeframes above, then Sync.",
      ),
    ).toBeTruthy();
  });
});
