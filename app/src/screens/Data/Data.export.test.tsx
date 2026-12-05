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
import type { TaskRecord } from "../../engine/queries";
import type { components } from "../../engine/schema";
import { useDataTab } from "../../state/dataTab";
import { useEngineStatus } from "../../state/engineStatus";
import { useSystem } from "../../state/system";
import { useUi } from "../../state/ui";
import { Data } from "./index";
import { NOW, newClient, renderWith, stubLayout, task } from "./testing";

type CoverageRow = components["schemas"]["CoverageRow"];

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

const DEST = "/Users/me/Desktop/btc-1h.parquet";

function row(
  instrument_id: number,
  symbol: string,
  timeframe: string,
  source: string,
  is_primary: boolean,
): CoverageRow {
  return {
    asset_class: "crypto",
    bar_count: 8759,
    derived_from: null,
    end_ts: NOW,
    instrument_id,
    is_primary,
    last_error: null,
    last_synced_at: NOW,
    notes: null,
    source,
    start_ts: Date.UTC(2025, 11, 4),
    symbol,
    timeframe,
    turnover_kind: "measured",
    volume_scope: "single_venue",
  };
}

const COVERAGE = [
  row(1, "BTCUSDT", "1h", "binance", true),
  row(1, "BTCUSDT", "1h", "import:btc.csv", false),
  row(1, "BTCUSDT", "1D", "binance", true),
  row(3, "ETHUSDT", "1h", "binance", true),
];

function exportTask(extra: Partial<TaskRecord> = {}): TaskRecord {
  return task("exp1", {
    type: "export_bars",
    params: {},
    state: "queued",
    progress: 0,
    ...extra,
  });
}

let exportError: EngineApiError | undefined;

beforeAll(stubLayout);

beforeEach(() => {
  apiCall.mockReset();
  shell.invoke.mockReset();
  shell.tauri = false;
  exportError = undefined;
  useUi.getState().reset();
  useSystem.getState().reset();
  useDataTab.setState({
    tab: "export",
    preset: undefined,
    importTaskId: undefined,
  });
  useEngineStatus.getState().reset();
  act(() => {
    useEngineStatus.getState().applyShellState({ kind: "ready", port: 7 });
  });
  apiCall.mockImplementation((method, path) => {
    switch (`${method} ${path}`) {
      case "get /coverage":
        return Promise.resolve({ items: COVERAGE, total: COVERAGE.length });
      case "post /export":
        return exportError
          ? Promise.reject(exportError)
          : Promise.resolve(exportTask());
      case "get /tasks/{task_id}":
        return Promise.resolve(exportTask());
      default:
        return Promise.reject(new Error(`unexpected ${method} ${path}`));
    }
  });
});

afterEach(() => {
  cleanup();
});

async function fillForm(user: ReturnType<typeof userEvent.setup>) {
  const form = await screen.findByRole("form", { name: "Export bars" });
  const instrument = within(form).getByRole("combobox", { name: "Instrument" });
  await waitFor(() => {
    expect(
      within(instrument).getByRole("option", { name: "BTCUSDT" }),
    ).toBeTruthy();
  });
  await user.selectOptions(instrument, "1");
  await user.selectOptions(
    within(form).getByRole("combobox", { name: "Timeframe" }),
    "1h",
  );
  return form;
}

describe("Export", () => {
  it("export posts the chosen spec and shows the written path", async () => {
    const user = userEvent.setup();
    const qc = newClient();
    renderWith(qc, <Data />);
    const form = await fillForm(user);

    // The primary source is preselected; the other datasets are offered.
    const source = within(form).getByRole("combobox", { name: "Source" });
    expect((source as HTMLSelectElement).value).toBe("binance");
    await user.selectOptions(source, "import:btc.csv");
    await user.type(within(form).getByLabelText("From"), "2026-01-01");
    await user.type(within(form).getByLabelText("To"), "2026-01-31");
    await user.click(within(form).getByRole("radio", { name: "Parquet" }));
    await user.type(within(form).getByLabelText(/Save to/), DEST);
    await user.click(within(form).getByRole("button", { name: "Export" }));

    await waitFor(() => {
      expect(calls("post", "/export")).toHaveLength(1);
    });
    expect(calls("post", "/export")[0]?.[2]).toEqual({
      body: {
        instrument_id: 1,
        tf: "1h",
        source: "import:btc.csv",
        start: Date.UTC(2026, 0, 1),
        end: Date.UTC(2026, 0, 31) + 86_400_000 - 1,
        fmt: "parquet",
        dest: DEST,
      },
    });

    // Progress, then the written path.
    act(() => {
      applyEvent(qc, {
        type: "task.state",
        data: exportTask({ state: "running", progress: 0.1 }),
      });
    });
    expect(await screen.findByText("10%")).toBeTruthy();
    act(() => {
      applyEvent(qc, {
        type: "task.state",
        data: exportTask({
          state: "completed",
          progress: 1,
          result: { path: DEST, rows: 744, source: "import:btc.csv" },
        }),
      });
    });
    const done = await screen.findByRole("status");
    await waitFor(() => {
      expect(done.textContent).toContain("744 rows");
    });
    expect(within(done).getByText(DEST)).toBeTruthy();
  });

  it("the desktop app asks where to save with the native save dialog", async () => {
    const user = userEvent.setup();
    shell.tauri = true;
    shell.invoke.mockResolvedValue(DEST);
    renderWith(newClient(), <Data />);
    const form = await fillForm(user);
    expect(within(form).queryByLabelText(/Save to/)).toBeNull();
    await user.click(within(form).getByRole("button", { name: "Export…" }));
    await waitFor(() => {
      expect(calls("post", "/export")).toHaveLength(1);
    });
    expect(shell.invoke).toHaveBeenCalledWith("plugin:dialog|save", {
      options: expect.objectContaining({
        defaultPath: "BTCUSDT-1h-binance.csv",
      }) as unknown,
    });
    expect(
      (calls("post", "/export")[0]?.[2] as { body: { dest: string } }).body
        .dest,
    ).toBe(DEST);
  });

  it("a dismissed save dialog exports nothing", async () => {
    const user = userEvent.setup();
    shell.tauri = true;
    shell.invoke.mockResolvedValue(null);
    renderWith(newClient(), <Data />);
    const form = await fillForm(user);
    await user.click(within(form).getByRole("button", { name: "Export…" }));
    await waitFor(() => {
      expect(shell.invoke).toHaveBeenCalledTimes(1);
    });
    expect(calls("post", "/export")).toHaveLength(0);
  });

  it("a refused destination shows the engine's words", async () => {
    const user = userEvent.setup();
    exportError = new EngineApiError(
      422,
      "export.bad_destination",
      "Quantora can't save to 'x': its folder doesn't exist.",
      "Choose a folder you can write to.",
    );
    renderWith(newClient(), <Data />);
    const form = await fillForm(user);
    await user.type(within(form).getByLabelText(/Save to/), "/nope/x.csv");
    await user.click(within(form).getByRole("button", { name: "Export" }));
    expect(
      await screen.findByText(
        "Quantora can't save to 'x': its folder doesn't exist.",
      ),
    ).toBeTruthy();
    expect(screen.getByText("Choose a folder you can write to.")).toBeTruthy();
  });

  it("with nothing stored, names the next action", async () => {
    apiCall.mockImplementation((method, path) =>
      `${method} ${path}` === "get /coverage"
        ? Promise.resolve({ items: [], total: 0 })
        : Promise.reject(new Error("unexpected")),
    );
    renderWith(newClient(), <Data />);
    expect(await screen.findByText(/Nothing to export yet/)).toBeTruthy();
  });
});
