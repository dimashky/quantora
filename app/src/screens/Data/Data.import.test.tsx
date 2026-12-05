// @vitest-environment jsdom
import { QueryClientProvider } from "@tanstack/react-query";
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

import { TooltipProvider } from "../../design/primitives";
import { EngineApiError } from "../../engine/errors";
import { applyEvent } from "../../engine/events";
import type { TaskRecord } from "../../engine/queries";
import type { components } from "../../engine/schema";
import { useDataTab } from "../../state/dataTab";
import { useEngineStatus } from "../../state/engineStatus";
import { useSystem } from "../../state/system";
import { useUi } from "../../state/ui";
import { Data } from "./index";
import {
  binanceRow,
  instrument,
  newClient,
  renderWith,
  stubLayout,
  task,
} from "./testing";

type ImportPreview = components["schemas"]["ImportPreview"];

const apiCall = vi.hoisted(() =>
  vi.fn<(method: string, path: string, opts?: unknown) => Promise<unknown>>(),
);
const shell = vi.hoisted(() => ({
  tauri: false,
  invoke: vi.fn<(cmd: string, args?: unknown) => Promise<unknown>>(),
}));
vi.mock("../../engine/client", () => ({ api: apiCall }));
vi.mock("@tauri-apps/api/core", () => ({
  invoke: shell.invoke,
  isTauri: () => shell.tauri,
}));

type Call = [method: string, path: string, opts?: unknown];
const calls = (method: string, path: string) =>
  (apiCall.mock.calls as Call[]).filter(([m, p]) => m === method && p === path);
const commits = () => calls("post", "/tasks/{task_id}/commit");

const FILE = "/Users/me/Downloads/bars.csv";
const GiB = 2 ** 30;

const INSTRUMENTS = [
  instrument(1, "BTCUSDT", "binance", "crypto"),
  instrument(2, "DEMO", "import", "equity"),
];

function preview(extra: Partial<ImportPreview> = {}): ImportPreview {
  return {
    columns: ["Date", "Open", "High", "Low", "Close", "Adj Close", "Volume"],
    dtypes: [
      "DATE",
      "DOUBLE",
      "DOUBLE",
      "DOUBLE",
      "DOUBLE",
      "DOUBLE",
      "BIGINT",
    ],
    rows: [
      {
        Date: "2024-03-01",
        Open: 100,
        High: 102,
        Low: 99.5,
        Close: 101,
        "Adj Close": 100.5,
        Volume: 1000,
      },
      {
        Date: "2024-03-04",
        Open: 101,
        High: 103,
        Low: 100.5,
        Close: 102.5,
        "Adj Close": 102,
        Volume: 1200,
      },
    ],
    size_bytes: 4096,
    suggested_mapping: {
      ts: "Date",
      open: "Open",
      high: "High",
      low: "Low",
      close: "Close",
      volume: "Volume",
    },
    ...extra,
  };
}

const REPORT = {
  rows: 1234,
  rows_total: 1240,
  rows_rejected: 6,
  start_ts: Date.UTC(2024, 2, 1),
  end_ts: Date.UTC(2024, 11, 31),
  issues_by_kind: { gap: 3, outlier: 2 },
  issue_samples: [],
  warnings: ["rows_rejected"],
  staging_table: "stg_imp1",
  source: "import:bars.csv",
};

function importTask(extra: Partial<TaskRecord> = {}): TaskRecord {
  return task("imp1", {
    type: "import_file",
    params: {
      path: FILE,
      instrument_id: 2,
      tf: "1D",
      mapping: preview().suggested_mapping,
      tz: "UTC",
      ts_unit: "iso",
      confirm_large: false,
    },
    state: "queued",
    progress: 0,
    ...extra,
  });
}

interface Engine {
  preview: ImportPreview;
  task: TaskRecord;
}
let engine: Engine;

function installEngine(extra: Partial<Engine> = {}) {
  engine = { preview: preview(), task: importTask(), ...extra };
  apiCall.mockImplementation((method, path) => {
    switch (`${method} ${path}`) {
      case "get /providers":
        return Promise.resolve([binanceRow()]);
      case "get /instruments":
        return Promise.resolve(INSTRUMENTS);
      case "post /import/preview":
        return Promise.resolve(structuredClone(engine.preview));
      case "post /import":
        return Promise.resolve(structuredClone(engine.task));
      case "get /tasks/{task_id}":
        return Promise.resolve(structuredClone(engine.task));
      case "get /tasks": {
        // The import among many newer syncs: far down the first page.
        const syncs = Array.from({ length: 40 }, (_, i) =>
          task(`s${String(i)}`, { state: "completed", progress: 1 }),
        );
        const items = [...syncs, structuredClone(engine.task)];
        return Promise.resolve({ items, total: items.length });
      }
      case "post /tasks/{task_id}/commit":
        engine.task = { ...engine.task, state: "waiting_resources" };
        return Promise.resolve(structuredClone(engine.task));
      case "post /tasks/{task_id}/cancel":
        engine.task = { ...engine.task, state: "cancelled" };
        return Promise.resolve(structuredClone(engine.task));
      default:
        return Promise.reject(new Error(`unexpected ${method} ${path}`));
    }
  });
}

beforeAll(stubLayout);

beforeEach(() => {
  apiCall.mockReset();
  shell.invoke.mockReset();
  shell.tauri = false;
  useUi.getState().reset();
  useSystem.getState().reset();
  useDataTab.setState({
    tab: "import",
    preset: undefined,
    importTaskId: undefined,
  });
  useEngineStatus.getState().reset();
  act(() => {
    useEngineStatus.getState().applyShellState({ kind: "ready", port: 7 });
  });
  installEngine();
});

afterEach(() => {
  cleanup();
});

/** Send a task.state event, as the event stream would after its frame flush. */
function taskEvent(qc: ReturnType<typeof newClient>, record: TaskRecord) {
  act(() => {
    applyEvent(qc, {
      type: "task.state",
      data: structuredClone(record),
    });
  });
}

async function choosePreviewFile(user: ReturnType<typeof userEvent.setup>) {
  const step = await screen.findByRole("region", { name: "Choose a file" });
  await user.type(within(step).getByLabelText("File path"), FILE);
  await user.click(within(step).getByRole("button", { name: "Preview" }));
  return screen.findByRole("region", { name: /Preview/ });
}

function mappingSelect(step: HTMLElement, name: string): HTMLSelectElement {
  return within(within(step).getByRole("group", { name: "Columns" })).getByRole(
    "combobox",
    { name },
  );
}

describe("Import: file and preview", () => {
  it("mapping prefilled from suggested_mapping and editable", async () => {
    const user = userEvent.setup();
    const qc = newClient();
    renderWith(qc, <Data />);
    const step = await choosePreviewFile(user);
    expect(calls("post", "/import/preview")[0]?.[2]).toEqual({
      body: { path: FILE },
    });

    // The first rows of the file.
    const table = within(step).getByRole("table", { name: "First rows" });
    expect(within(table).getByText("Adj Close")).toBeTruthy();
    expect(within(table).getByText("2024-03-04")).toBeTruthy();

    // Prefilled from the engine's guess; an unguessed optional column is left out.
    expect(mappingSelect(step, "Time").value).toBe("Date");
    expect(mappingSelect(step, "Close").value).toBe("Close");
    expect(mappingSelect(step, "Volume").value).toBe("Volume");
    expect(mappingSelect(step, "Turnover").value).toBe("");
    expect(within(step).getByLabelText(/Time zone/)).toHaveProperty(
      "value",
      "UTC",
    );

    // Editable: close from Adj Close, no volume.
    await user.selectOptions(mappingSelect(step, "Close"), "Adj Close");
    await user.selectOptions(mappingSelect(step, "Volume"), "");
    await user.selectOptions(
      within(step).getByRole("combobox", { name: "Instrument" }),
      "2",
    );
    await user.selectOptions(
      within(step).getByRole("combobox", { name: "Timeframe" }),
      "1D",
    );
    await user.click(
      within(step).getByRole("button", { name: "Check the file" }),
    );

    await waitFor(() => {
      expect(calls("post", "/import")).toHaveLength(1);
    });
    expect(calls("post", "/import")[0]?.[2]).toEqual({
      body: {
        path: FILE,
        instrument_id: 2,
        tf: "1D",
        mapping: {
          ts: "Date",
          open: "Open",
          high: "High",
          low: "Low",
          close: "Adj Close",
        },
        tz: "UTC",
        ts_unit: "iso",
        confirm_large: false,
      },
    });
    expect(useDataTab.getState().importTaskId).toBe("imp1");
    expect(commits()).toHaveLength(0);
  });

  it("an instrument preset from another screen reaches the instrument field", async () => {
    const user = userEvent.setup();
    act(() => {
      useDataTab.getState().open("import", { instrumentId: 2 });
    });
    renderWith(newClient(), <Data />);
    const step = await choosePreviewFile(user);
    const field = within(step).getByRole("combobox", { name: "Instrument" });
    await waitFor(() => {
      expect((field as HTMLSelectElement).value).toBe("2");
    });
  });

  it("opened for an instrument over a finished import, the wizard starts at step 1", async () => {
    const user = userEvent.setup();
    installEngine({
      task: importTask({ state: "completed", progress: 1, result: REPORT }),
    });
    useDataTab.setState({ importTaskId: "imp1" });
    act(() => {
      useDataTab.getState().open("import", { instrumentId: 2 });
    });
    renderWith(newClient(), <Data />);
    const step = await choosePreviewFile(user);
    const field = within(step).getByRole("combobox", { name: "Instrument" });
    await waitFor(() => {
      expect((field as HTMLSelectElement).value).toBe("2");
    });
    expect(useDataTab.getState().importTaskId).toBeUndefined();
  });

  it("opened for an instrument over an import still waiting, that import stays", async () => {
    installEngine({
      task: importTask({ state: "awaiting_confirmation", result: REPORT }),
    });
    useDataTab.setState({ importTaskId: "imp1" });
    act(() => {
      useDataTab.getState().open("import", { instrumentId: 2 });
    });
    renderWith(newClient(), <Data />);
    expect(
      await screen.findByRole("button", { name: "Import 1,234 rows" }),
    ).toBeTruthy();
    expect(useDataTab.getState().importTaskId).toBe("imp1");
  });

  it("checking waits until time, prices, instrument and timeframe are chosen", async () => {
    const user = userEvent.setup();
    installEngine({
      preview: preview({ suggested_mapping: { ts: "Date", open: "Open" } }),
    });
    renderWith(newClient(), <Data />);
    const step = await choosePreviewFile(user);
    const check = within(step).getByRole("button", { name: "Check the file" });
    expect(check).toHaveProperty("disabled", true);
    await user.selectOptions(mappingSelect(step, "High"), "High");
    await user.selectOptions(mappingSelect(step, "Low"), "Low");
    await user.selectOptions(mappingSelect(step, "Close"), "Close");
    await user.selectOptions(
      within(step).getByRole("combobox", { name: "Instrument" }),
      "1",
    );
    expect(check).toHaveProperty("disabled", true);
    await user.selectOptions(
      within(step).getByRole("combobox", { name: "Timeframe" }),
      "1h",
    );
    expect(check).toHaveProperty("disabled", false);
  });

  it("the desktop app chooses the file with the native open dialog", async () => {
    const user = userEvent.setup();
    shell.tauri = true;
    shell.invoke.mockResolvedValue(FILE);
    renderWith(newClient(), <Data />);
    const step = await screen.findByRole("region", { name: "Choose a file" });
    expect(within(step).queryByLabelText("File path")).toBeNull();
    await user.click(
      within(step).getByRole("button", { name: "Choose a file" }),
    );
    await screen.findByRole("region", { name: /Preview/ });
    expect(shell.invoke).toHaveBeenCalledWith("plugin:dialog|open", {
      options: expect.objectContaining({
        multiple: false,
        directory: false,
      }) as unknown,
    });
    expect(calls("post", "/import/preview")[0]?.[2]).toEqual({
      body: { path: FILE },
    });
  });

  it("a dismissed open dialog previews nothing", async () => {
    const user = userEvent.setup();
    shell.tauri = true;
    shell.invoke.mockResolvedValue(null);
    renderWith(newClient(), <Data />);
    const step = await screen.findByRole("region", { name: "Choose a file" });
    await user.click(
      within(step).getByRole("button", { name: "Choose a file" }),
    );
    await waitFor(() => {
      expect(shell.invoke).toHaveBeenCalledTimes(1);
    });
    expect(calls("post", "/import/preview")).toHaveLength(0);
  });

  it("focus moves to the heading of each new step", async () => {
    const user = userEvent.setup();
    renderWith(newClient(), <Data />);
    await choosePreviewFile(user);
    await waitFor(() => {
      expect(document.activeElement).toBe(
        screen.getByRole("heading", { name: /Preview/ }),
      );
    });
    await user.click(screen.getByRole("button", { name: "Back" }));
    await waitFor(() => {
      expect(document.activeElement).toBe(
        screen.getByRole("heading", { name: "Choose a file" }),
      );
    });
  });

  it("an unreadable file shows the engine's words", async () => {
    const user = userEvent.setup();
    apiCall.mockImplementation((method, path) =>
      `${method} ${path}` === "post /import/preview"
        ? Promise.reject(
            new EngineApiError(
              422,
              "import.unsupported_format",
              "Quantora can't import 'bars.xlsx'.",
              "Export the data as CSV.",
            ),
          )
        : `${method} ${path}` === "get /instruments"
          ? Promise.resolve(INSTRUMENTS)
          : Promise.reject(new Error("unexpected")),
    );
    renderWith(newClient(), <Data />);
    const step = await screen.findByRole("region", { name: "Choose a file" });
    await user.type(within(step).getByLabelText("File path"), "/x/bars.xlsx");
    await user.click(within(step).getByRole("button", { name: "Preview" }));
    expect(
      await within(step).findByText("Quantora can't import 'bars.xlsx'."),
    ).toBeTruthy();
    expect(within(step).getByText("Export the data as CSV.")).toBeTruthy();
  });
});

describe("Import: validate and commit", () => {
  it("large file waits for explicit Import N rows before commit", async () => {
    const user = userEvent.setup();
    installEngine({ preview: preview({ size_bytes: 3 * GiB }) });
    const qc = newClient();
    const { rerender } = renderWith(qc, <Data />);
    const step = await choosePreviewFile(user);

    // A file over 2 GB needs its own yes before it is even checked.
    expect(within(step).getByText(/This file is 3\.0 GB/)).toBeTruthy();
    await user.selectOptions(
      within(step).getByRole("combobox", { name: "Instrument" }),
      "2",
    );
    await user.selectOptions(
      within(step).getByRole("combobox", { name: "Timeframe" }),
      "1D",
    );
    const check = within(step).getByRole("button", { name: "Check the file" });
    expect(check).toHaveProperty("disabled", true);
    await user.click(
      within(step).getByRole("checkbox", { name: /Import a file this large/ }),
    );
    await user.click(check);
    await waitFor(() => {
      expect(calls("post", "/import")).toHaveLength(1);
    });
    expect(
      (calls("post", "/import")[0]?.[2] as { body: { confirm_large: boolean } })
        .body.confirm_large,
    ).toBe(true);

    // Checking: progress, never a commit.
    const validate = await screen.findByRole("region", { name: /Check/ });
    engine.task = importTask({ state: "running", progress: 0.3 });
    taskEvent(qc, engine.task);
    expect(await within(validate).findByText("30%")).toBeTruthy();

    // The engine's report, and the explicit button.
    engine.task = importTask({
      state: "awaiting_confirmation",
      progress: 0.5,
      result: REPORT,
    });
    taskEvent(qc, engine.task);
    const button = await screen.findByRole("button", {
      name: "Import 1,234 rows",
    });
    const report = screen.getByRole("region", { name: /Check/ });
    expect(within(report).getByText(/1,240 rows in the file/)).toBeTruthy();
    expect(within(report).getByText(/6 rows/)).toBeTruthy();
    expect(within(report).getByText(/3\.0 GB/)).toBeTruthy();
    expect(within(report).getByText("Gap")).toBeTruthy();
    expect(within(report).getByText("Outlier")).toBeTruthy();

    // Nothing but the click commits: not a re-render, a repeated event, a reconnect or a
    // refetch.
    rerender(
      <QueryClientProvider client={qc}>
        <TooltipProvider>
          <Data />
        </TooltipProvider>
      </QueryClientProvider>,
    );
    taskEvent(qc, engine.task);
    await act(async () => {
      await qc.invalidateQueries();
    });
    act(() => {
      useEngineStatus.getState().setStream("closed");
      useEngineStatus.getState().setStream("open");
    });
    await act(async () => {
      await qc.refetchQueries();
    });
    expect(commits()).toHaveLength(0);

    await user.click(button);
    await waitFor(() => {
      expect(commits()).toHaveLength(1);
    });
    expect(commits()[0]?.[2]).toEqual({ path: { task_id: "imp1" } });
    // The button is gone once committed: no second commit.
    expect(
      screen.queryByRole("button", { name: "Import 1,234 rows" }),
    ).toBeNull();

    // Saving, then the result.
    engine.task = importTask({
      state: "running",
      progress: 0.7,
      result: REPORT,
    });
    taskEvent(qc, engine.task);
    expect(await screen.findByText(/Saving/)).toBeTruthy();
    engine.task = importTask({
      state: "completed",
      progress: 1,
      result: {
        ...REPORT,
        committed: { inserted: 1200, updated: 4, unchanged: 30 },
      },
    });
    taskEvent(qc, engine.task);
    const result = await screen.findByRole("region", { name: "Imported" });
    expect(within(result).getByText("1,234")).toBeTruthy();
    expect(within(result).getByText(/1,200 new/)).toBeTruthy();
    expect(within(result).getByText("import:bars.csv")).toBeTruthy();
    expect(commits()).toHaveLength(1);

    // Issues flagged: a link to Issues, filtered to this import's source.
    await user.click(
      within(result).getByRole("button", { name: "Show the 5 issues" }),
    );
    expect(useDataTab.getState().tab).toBe("issues");
    expect(useDataTab.getState().preset).toEqual({
      instrumentId: 2,
      source: "import:bars.csv",
    });
  });

  it("a task found waiting on mount still waits for the click", async () => {
    const user = userEvent.setup();
    installEngine({
      task: importTask({ state: "awaiting_confirmation", result: REPORT }),
    });
    useDataTab.setState({ importTaskId: "imp1" });
    renderWith(newClient(), <Data />);
    const button = await screen.findByRole("button", {
      name: "Import 1,234 rows",
    });
    expect(commits()).toHaveLength(0);
    act(() => {
      button.focus();
    });
    await user.keyboard("{Enter}");
    await waitFor(() => {
      expect(commits()).toHaveLength(1);
    });
  });

  it("Cancel import cancels the waiting task and commits nothing", async () => {
    const user = userEvent.setup();
    installEngine({
      task: importTask({ state: "awaiting_confirmation", result: REPORT }),
    });
    useDataTab.setState({ importTaskId: "imp1" });
    const qc = newClient();
    renderWith(qc, <Data />);
    await user.click(
      await screen.findByRole("button", { name: "Cancel import" }),
    );
    await waitFor(() => {
      expect(calls("post", "/tasks/{task_id}/cancel")).toHaveLength(1);
    });
    taskEvent(qc, engine.task);
    expect(await screen.findByText(/Nothing was saved/)).toBeTruthy();
    expect(commits()).toHaveLength(0);
  });

  it("a failed check shows the engine's words", async () => {
    installEngine({
      task: importTask({
        state: "failed",
        error: {
          code: "import.no_valid_rows",
          message: "None of the 4 rows in 'bars.csv' had a readable time.",
          hint: "Check the column choices.",
        },
      }),
    });
    useDataTab.setState({ importTaskId: "imp1" });
    renderWith(newClient(), <Data />);
    expect(
      await screen.findByText(
        "None of the 4 rows in 'bars.csv' had a readable time.",
      ),
    ).toBeTruthy();
    expect(screen.getByText("Check the column choices.")).toBeTruthy();
  });
});

describe("Import: engine restarts", () => {
  it("engine restart mid-wizard shows interrupted state, not success", async () => {
    const user = userEvent.setup();
    installEngine({
      task: importTask({ state: "awaiting_confirmation", result: REPORT }),
    });
    useDataTab.setState({ importTaskId: "imp1" });
    const qc = newClient();
    renderWith(qc, <Data />);
    await screen.findByRole("button", { name: "Import 1,234 rows" });

    // The engine goes away while the import waits.
    act(() => {
      useEngineStatus
        .getState()
        .applyShellState({ kind: "restarting", attempt: 1, inMs: 500 });
    });
    expect(
      await screen.findByText("The engine restarted during this import"),
    ).toBeTruthy();
    expect(
      screen.queryByRole("button", { name: "Import 1,234 rows" }),
    ).toBeNull();

    // It comes back with the task in some other state, even a finished one: the wizard
    // does not believe it.
    engine.task = importTask({
      state: "completed",
      result: {
        ...REPORT,
        committed: { inserted: 1, updated: 0, unchanged: 0 },
      },
    });
    act(() => {
      useEngineStatus.getState().applyShellState({ kind: "ready", port: 8 });
    });
    await act(async () => {
      await qc.invalidateQueries();
    });
    expect(
      screen.getByText("The engine restarted during this import"),
    ).toBeTruthy();
    expect(screen.queryByRole("region", { name: "Imported" })).toBeNull();
    expect(
      screen.queryByRole("button", { name: "Import 1,234 rows" }),
    ).toBeNull();
    expect(commits()).toHaveLength(0);

    await user.click(screen.getByRole("button", { name: "Open sync jobs" }));
    expect(useDataTab.getState().tab).toBe("sync");
  });

  it("a task the restart left interrupted shows the same state on mount", async () => {
    installEngine({
      task: importTask({ state: "interrupted", result: REPORT }),
    });
    useDataTab.setState({ importTaskId: "imp1" });
    renderWith(newClient(), <Data />);
    expect(
      await screen.findByText("The engine restarted during this import"),
    ).toBeTruthy();
    expect(screen.getByRole("button", { name: "Open sync jobs" })).toBeTruthy();
    expect(
      screen.queryByRole("button", { name: /^Import .* rows$/ }),
    ).toBeNull();
  });

  it("Open sync jobs lands on the task list with the interrupted import shown", async () => {
    const user = userEvent.setup();
    installEngine({
      task: importTask({ state: "interrupted", result: REPORT }),
    });
    useDataTab.setState({ importTaskId: "imp1" });
    renderWith(newClient(), <Data />);
    await user.click(
      await screen.findByRole("button", { name: "Open sync jobs" }),
    );
    expect(useDataTab.getState().tab).toBe("sync");
    const list = await screen.findByRole("list", { name: "Tasks" });
    const row = await waitFor(() => {
      const found = within(list)
        .getAllByRole("listitem")
        .find((r) => r.getAttribute("aria-current") === "true");
      if (!found) throw new Error("no highlighted row");
      return found;
    });
    expect(row.textContent).toContain("Import");
    expect(row.textContent).toContain("bars.csv into DEMO 1D");
    expect(row.textContent).toContain("Interrupted");
  });

  it("a resumed import waiting in Sync jobs opens its confirm step, and only the click commits", async () => {
    const user = userEvent.setup();
    installEngine({
      task: importTask({ state: "awaiting_confirmation", result: REPORT }),
    });
    // Far down the task list: opened on it, as "Open sync jobs" does.
    useDataTab.setState({
      tab: "sync",
      preset: { taskId: "imp1" },
      importTaskId: undefined,
    });
    renderWith(newClient(), <Data />);
    const list = await screen.findByRole("list", { name: "Tasks" });
    const review = await within(list).findByRole("button", {
      name: "Review and import bars.csv into DEMO 1D",
    });
    await user.click(review);
    expect(useDataTab.getState().tab).toBe("import");
    expect(useDataTab.getState().importTaskId).toBe("imp1");
    const button = await screen.findByRole("button", {
      name: "Import 1,234 rows",
    });
    expect(commits()).toHaveLength(0);
    await user.click(button);
    await waitFor(() => {
      expect(commits()).toHaveLength(1);
    });
  });

  it("Start again leaves the restarted import and returns to the file step", async () => {
    const user = userEvent.setup();
    installEngine({ task: importTask({ state: "interrupted" }) });
    useDataTab.setState({ importTaskId: "imp1" });
    renderWith(newClient(), <Data />);
    await user.click(
      await screen.findByRole("button", { name: "Start again" }),
    );
    expect(
      await screen.findByRole("region", { name: "Choose a file" }),
    ).toBeTruthy();
    expect(useDataTab.getState().importTaskId).toBeUndefined();
  });
});
