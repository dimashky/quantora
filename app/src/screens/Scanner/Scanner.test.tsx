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
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { TooltipProvider } from "../../design/primitives";
import { EngineApiError } from "../../engine/errors";
import { useEngineStatus } from "../../state/engineStatus";
import { useSystem } from "../../state/system";
import { useUi } from "../../state/ui";
import { formatDateTime } from "../AssetWorkspace/format";
import {
  CONFIG,
  FEATURES,
  type ScanBody,
  type ScanRun,
  type ScanRunDetail,
  type TaskRecord,
  detail,
  run,
  task,
  TOO_FEW_BARS_TEMPLATE,
  tooFewBars,
} from "./fixtures";
import { caveatText } from "./describe";
import { INTERRUPTED, Scanner } from "./index";

type Call = [method: string, path: string, opts: Record<string, unknown>];

const apiCall = vi.hoisted(() =>
  vi.fn<(method: string, path: string, opts?: unknown) => Promise<unknown>>(),
);
vi.mock("../../engine/client", () => ({ api: apiCall }));

interface Engine {
  runs: ScanRun[];
  details: Record<number, ScanRunDetail>;
  /** Tasks the engine lists as active scans. */
  active: TaskRecord[];
  /** Task records by id (`GET /tasks/{id}`). */
  tasks: Record<string, TaskRecord>;
  taskResponse?: Promise<TaskRecord>;
  postedTaskId: string;
  postedReused?: boolean;
  postedResumed?: boolean;
  postError?: EngineApiError;
}

let engine: Engine;

function calls(method: string, path: string): Call[] {
  return (apiCall.mock.calls as unknown as Call[]).filter(
    ([m, p]) => m === method && p === path,
  );
}

function install(over: Partial<Engine> = {}) {
  engine = {
    runs: [],
    details: {},
    active: [],
    tasks: {},
    postedTaskId: "t1",
    ...over,
  };
  apiCall.mockImplementation((method, path, raw) => {
    const opts = (raw ?? {}) as {
      path?: { run_id?: number; task_id?: string };
    };
    switch (`${method} ${path}`) {
      case "get /analysis/scan/features":
        return Promise.resolve(FEATURES);
      case "get /analysis/scan/runs":
        return Promise.resolve(engine.runs);
      case "get /analysis/scan/runs/{run_id}": {
        const d = engine.details[opts.path?.run_id ?? 0];
        return d ? Promise.resolve(d) : Promise.reject(new Error("no run"));
      }
      case "post /analysis/scan":
        return engine.postError
          ? Promise.reject(engine.postError)
          : Promise.resolve({
              task_id: engine.postedTaskId,
              reused: engine.postedReused ?? false,
              resumed: engine.postedResumed ?? false,
            });
      case "get /tasks":
        return Promise.resolve({
          items: engine.active,
          total: engine.active.length,
        });
      case "get /tasks/{task_id}":
        if (engine.taskResponse) return engine.taskResponse;
        return Promise.resolve(
          engine.tasks[opts.path?.task_id ?? ""] ??
            engine.active.find((t) => t.id === opts.path?.task_id),
        );
      case "post /tasks/{task_id}/cancel":
      case "post /tasks/{task_id}/pause":
      case "post /tasks/{task_id}/resume":
        return Promise.resolve(task());
      case "get /watchlists":
        return Promise.resolve([
          { id: 1, name: "Core", sort: 0, items: [] },
          { id: 2, name: "Coins", sort: 1, items: [] },
        ]);
      case "get /instruments":
        return Promise.resolve([
          instrument(10, "AAPL"),
          instrument(11, "MSFT"),
          instrument(20, "SPY"),
        ]);
      default:
        return Promise.reject(new Error(`unexpected ${method} ${path}`));
    }
  });
}

function instrument(id: number, symbol: string) {
  return {
    id,
    symbol,
    name: `${symbol} Inc.`,
    asset_class: "equity",
    base_asset: null,
    quote_asset: null,
    currency: "USD",
    exchange: null,
    price_precision: 2,
    provider: "alpaca",
    provider_symbol: symbol,
    status: "active",
    tz: "America/New_York",
    added_at: 0,
  };
}

function renderScreen() {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={qc}>
      <TooltipProvider>
        <Scanner />
      </TooltipProvider>
    </QueryClientProvider>,
  );
}

beforeEach(() => {
  Element.prototype.scrollIntoView = vi.fn();
  useUi.getState().reset();
  useSystem.getState().reset();
  useEngineStatus.getState().reset();
  act(() => {
    useEngineStatus.getState().applyShellState({ kind: "ready", port: 7 });
  });
  apiCall.mockReset();
});
afterEach(cleanup);

const ready = async () => {
  // The form needs the feature list before it can show conditions.
  await screen.findByRole("group", { name: "Condition 1" });
};

function at<T>(items: readonly T[], i: number): T {
  const v = items[i];
  if (v === undefined) throw new Error(`no item ${String(i)}`);
  return v;
}

const condition = (n: number) =>
  within(screen.getByRole("group", { name: `Condition ${String(n)}` }));

describe("Scanner form", () => {
  it("preset fills the conditions editor", async () => {
    const user = userEvent.setup();
    install();
    renderScreen();
    await ready();
    await user.selectOptions(
      screen.getByLabelText("Preset"),
      "Breakout with participation",
    );
    expect(screen.getAllByRole("group", { name: /^Condition / })).toHaveLength(
      2,
    );
    expect(
      condition(1).getByLabelText<HTMLSelectElement>("Feature").value,
    ).toBe("breakout");
    expect(
      condition(1).getByLabelText<HTMLSelectElement>("Operator").value,
    ).toBe(">=");
    expect(condition(1).getByLabelText<HTMLInputElement>("Value").value).toBe(
      "1",
    );
    expect(
      condition(2).getByLabelText<HTMLSelectElement>("Feature").value,
    ).toBe("rel_volume");
    expect(condition(2).getByLabelText<HTMLInputElement>("Value").value).toBe(
      "1.5",
    );
    await user.selectOptions(screen.getByLabelText("Preset"), "Unusual volume");
    expect(screen.getAllByRole("group", { name: /^Condition / })).toHaveLength(
      1,
    );
    expect(condition(1).getByLabelText<HTMLInputElement>("Value").value).toBe(
      "2",
    );
  });

  it("conditions editor rejects more than four conditions and missing values", async () => {
    const user = userEvent.setup();
    install();
    renderScreen();
    await ready();
    const runButton = screen.getByRole("button", { name: "Run scan" });
    // A blank value is named, and Run waits.
    expect(screen.getByText("Enter a value for condition 1.")).toBeTruthy();
    expect((runButton as HTMLButtonElement).disabled).toBe(true);
    await user.type(condition(1).getByLabelText("Value"), "2");
    expect(screen.queryByText(/Enter a value/)).toBeNull();
    expect((runButton as HTMLButtonElement).disabled).toBe(false);
    // Between needs two values.
    await user.selectOptions(
      condition(1).getByLabelText("Operator"),
      "between",
    );
    expect(
      screen.getByText("Enter a second value for condition 1."),
    ).toBeTruthy();
    await user.type(condition(1).getByLabelText("Second value"), "5");
    expect(screen.queryByText(/Enter a second value/)).toBeNull();
    // Four at most.
    const add = screen.getByRole("button", { name: "Add a condition" });
    await user.click(add);
    await user.click(add);
    await user.click(add);
    expect(screen.getAllByRole("group", { name: /^Condition / })).toHaveLength(
      4,
    );
    expect((add as HTMLButtonElement).disabled).toBe(true);
    expect(screen.getByText("Up to four conditions.")).toBeTruthy();
    await user.click(
      screen.getByRole("button", { name: "Remove condition 4" }),
    );
    expect((add as HTMLButtonElement).disabled).toBe(false);
  });

  it("benchmark select appears only for correlation features", async () => {
    const user = userEvent.setup();
    install();
    renderScreen();
    await ready();
    expect(screen.queryByLabelText("Benchmark")).toBeNull();
    await user.selectOptions(
      screen.getByLabelText("Preset"),
      "Correlation break",
    );
    const bench = screen.getByLabelText<HTMLSelectElement>("Benchmark");
    // Run waits for one; the benchmark need not be in the universe, any instrument does.
    expect(
      screen.getByText("Choose a benchmark for the correlation feature."),
    ).toBeTruthy();
    expect(
      screen.getByRole<HTMLButtonElement>("button", { name: "Run scan" })
        .disabled,
    ).toBe(true);
    await user.selectOptions(bench, "SPY");
    expect(
      screen.getByRole<HTMLButtonElement>("button", { name: "Run scan" })
        .disabled,
    ).toBe(false);
    await user.selectOptions(screen.getByLabelText("Preset"), "Unusual volume");
    expect(screen.queryByLabelText("Benchmark")).toBeNull();
  });
});

describe("Scanner run", () => {
  it("keeps the scan button disabled and shows a loader until the task arrives", async () => {
    const user = userEvent.setup();
    let resolveTask!: (value: TaskRecord) => void;
    const taskResponse = new Promise<TaskRecord>((resolve) => {
      resolveTask = resolve;
    });
    install({ taskResponse });
    renderScreen();
    await ready();
    await user.selectOptions(screen.getByLabelText("Preset"), "Unusual volume");
    const button = screen.getByRole<HTMLButtonElement>("button", {
      name: "Run scan",
    });
    await user.click(button);
    await waitFor(() => {
      expect(calls("get", "/tasks/{task_id}")).toHaveLength(1);
    });
    expect(button.disabled).toBe(true);
    expect(
      screen
        .getByRole("progressbar", { name: "Starting scan" })
        .getAttribute("aria-valuenow"),
    ).toBeNull();
    resolveTask(task({ state: "paused", progress: 0.24 }));
    const meter = await screen.findByRole("progressbar", {
      name: "Scan progress",
    });
    expect(meter.getAttribute("aria-valuenow")).toBe("24");
    expect(meter.hasAttribute("data-paused")).toBe(true);
    expect(screen.getByRole("button", { name: "Resume" })).toBeTruthy();
  });

  it("marks single-venue and unknown volume on the row, and says nothing for consolidated", () => {
    const base = { flagged_bars: 0, stale_bars: 0, provisional: false };
    expect(caveatText({ ...base, volume_scope: "consolidated" })).toBe("None");
    expect(caveatText({ ...base, volume_scope: "single_venue" })).toBe(
      "single-venue volume",
    );
    expect(
      caveatText({
        flagged_bars: 1,
        stale_bars: 2,
        provisional: true,
        volume_scope: "unknown",
      }),
    ).toBe("1 flagged bar; 2 bars stale; provisional; volume scope unknown");
  });

  it("posts the request and shows the finished run's table with caveats as text and Open buttons", async () => {
    const user = userEvent.setup();
    install({
      runs: [run(5)],
      details: { 5: detail(5) },
      tasks: {
        t1: task({ state: "completed", result: { run_id: 5 } }),
      },
    });
    renderScreen();
    await ready();
    await user.selectOptions(screen.getByLabelText("Preset"), "Unusual volume");
    await user.selectOptions(screen.getByLabelText("Timeframe"), "1D");
    await user.click(screen.getByRole("button", { name: "Run scan" }));
    await waitFor(() => {
      expect(calls("post", "/analysis/scan")).toHaveLength(1);
    });
    const body = calls("post", "/analysis/scan")[0]?.[2].body as ScanBody;
    expect(body).toEqual({
      universe: { kind: "all", id: null },
      tf: "1D",
      adjust: "split",
      sessions: "all",
      conditions: [{ feature: "rel_volume", op: ">=", value: 2, value2: null }],
      sort: null,
      benchmark_id: null,
    });
    const table = await screen.findByRole("table", { name: "Scan results" });
    const rows = within(table).getAllByRole("row");
    expect(rows).toHaveLength(3); // header + 2
    const head = within(at(rows, 0))
      .getAllByRole("columnheader")
      .map((h) => h.textContent);
    expect(head).toEqual([
      "Symbol",
      "Last bar",
      "Relative volume",
      "Notes",
      "Open",
    ]);
    const aapl = within(at(rows, 1));
    expect(aapl.getByText("AAPL")).toBeTruthy();
    expect(aapl.getByText("3 Dec 2026")).toBeTruthy();
    expect(aapl.getByText("3.46x")).toBeTruthy();
    expect(aapl.getByText("2 flagged bars")).toBeTruthy();
    const msft = within(at(rows, 2));
    expect(msft.getByText("3 bars stale; provisional")).toBeTruthy();
    expect(aapl.getByRole("button", { name: "Open AAPL" })).toBeTruthy();
    expect(msft.getByRole("button", { name: "Open MSFT" })).toBeTruthy();
    expect(
      screen.getByText(
        "Observations on the latest data; they describe the past and are not recommendations.",
      ),
    ).toBeTruthy();
    expect(screen.getByText(/NEWCO/)).toBeTruthy(); // skipped, with its reason
    expect(
      screen.getByText("NEWCO: Only 39 1D bars; at least 60 are needed."),
    ).toBeTruthy();
  });

  it("Open selects the instrument and timeframe in the Asset workspace", async () => {
    const user = userEvent.setup();
    install({
      runs: [run(5, { config: { ...CONFIG, tf: "4h" } })],
      details: {
        5: detail(5, { run: run(5, { config: { ...CONFIG, tf: "4h" } }) }),
      },
    });
    renderScreen();
    await user.click(await screen.findByRole("button", { name: /^Open run/ }));
    await user.click(await screen.findByRole("button", { name: "Open MSFT" }));
    const ui = useUi.getState();
    expect(ui.screen).toBe("asset");
    expect(ui.assetInstrumentId).toBe(11);
    expect(ui.assetTf).toBe("4h");
  });

  it("Run is disabled while a scan is active, and says which one", async () => {
    const user = userEvent.setup();
    install({ active: [task()] });
    renderScreen();
    const region = await screen.findByRole("region", {
      name: "Scan in progress",
    });
    expect(within(region).getByText(/A scan is already running/)).toBeTruthy();
    // Its own configuration, not the form's.
    expect(within(region).getByText(/Relative volume ≥ 2/)).toBeTruthy();
    expect(within(region).getByText(/All instruments/)).toBeTruthy();
    await ready();
    await user.selectOptions(
      screen.getByLabelText("Preset"),
      "High volatility",
    );
    const runButton = screen.getByRole("button", { name: "Run scan" });
    expect((runButton as HTMLButtonElement).disabled).toBe(true);
    // The form keeps its own settings; the active scan's panel did not change.
    expect(within(region).getByText(/Relative volume ≥ 2/)).toBeTruthy();
    expect(within(region).queryByText(/ATR percentile/)).toBeNull();
  });

  it("the user's own new scan reads as scanning, not as one already running", async () => {
    const user = userEvent.setup();
    install({ tasks: { t1: task() } });
    renderScreen();
    await ready();
    await user.selectOptions(screen.getByLabelText("Preset"), "Unusual volume");
    await user.click(screen.getByRole("button", { name: "Run scan" }));
    const region = await screen.findByRole("region", {
      name: "Scan in progress",
    });
    expect(within(region).getByText(/^Scanning: /)).toBeTruthy();
    expect(within(region).queryByText(/already running/)).toBeNull();
  });

  it("says so when the engine returned the same scan, already running", async () => {
    const user = userEvent.setup();
    install({ tasks: { t1: task() }, postedReused: true });
    renderScreen();
    await ready();
    await user.selectOptions(screen.getByLabelText("Preset"), "Unusual volume");
    await user.click(screen.getByRole("button", { name: "Run scan" }));
    const region = await screen.findByRole("region", {
      name: "Scan in progress",
    });
    expect(
      within(region).getByText(/The same scan was already running/),
    ).toBeTruthy();
  });

  it("says so when the same scan was paused and has been resumed", async () => {
    const user = userEvent.setup();
    install({
      tasks: { t1: task() },
      postedReused: true,
      postedResumed: true,
    });
    renderScreen();
    await ready();
    await user.selectOptions(screen.getByLabelText("Preset"), "Unusual volume");
    await user.click(screen.getByRole("button", { name: "Run scan" }));
    const region = await screen.findByRole("region", {
      name: "Scan in progress",
    });
    expect(
      within(region).getByText(/The same scan was paused and has been resumed/),
    ).toBeTruthy();
  });

  it("a different scan while one runs is refused in the engine's words", async () => {
    const user = userEvent.setup();
    install({
      postError: new EngineApiError(
        409,
        "scan.busy",
        "A scan is already running, so this one was not started.",
        "Wait for it to finish, or cancel it on the Scanner screen, then run this scan.",
      ),
    });
    renderScreen();
    await ready();
    await user.selectOptions(screen.getByLabelText("Preset"), "Unusual volume");
    await user.click(screen.getByRole("button", { name: "Run scan" }));
    const alert = await screen.findByRole("alert");
    expect(alert.textContent).toContain(
      "A scan is already running, so this one was not started.",
    );
    expect(alert.textContent).not.toContain("scan.busy");
  });

  it("an interrupted scan says so, with no run", async () => {
    install({ active: [task({ state: "interrupted" })] });
    renderScreen();
    expect(await screen.findByText(INTERRUPTED)).toBeTruthy();
    expect(
      screen.queryByRole("region", { name: "Scan in progress" }),
    ).toBeNull();
    expect(screen.queryByText(/values are as of then/)).toBeNull();
  });

  it("progress shows n of N and Cancel works", async () => {
    const user = userEvent.setup();
    install({ active: [task({ progress: 0.24 })] });
    renderScreen();
    const region = await screen.findByRole("region", {
      name: "Scan in progress",
    });
    act(() => {
      useSystem.getState().setTaskMessage("t1", "120 of 500 instruments");
    });
    expect(within(region).getByText("120 of 500 instruments")).toBeTruthy();
    await user.click(within(region).getByRole("button", { name: "Pause" }));
    await waitFor(() => {
      expect(calls("post", "/tasks/{task_id}/pause")).toHaveLength(1);
    });
    await user.click(within(region).getByRole("button", { name: "Cancel" }));
    await waitFor(() => {
      expect(calls("post", "/tasks/{task_id}/cancel")).toHaveLength(1);
    });
    expect(calls("post", "/tasks/{task_id}/cancel")[0]?.[2].path).toEqual({
      task_id: "t1",
    });
  });
});

describe("Scanner results states", () => {
  it("filters saved matches and submits the same configuration after reuse", async () => {
    const user = userEvent.setup();
    const config: ScanBody = {
      ...CONFIG,
      universe: { kind: "watchlist", id: 1 },
      tf: "4h",
      adjust: "raw",
      sessions: "regular",
      sort_dir: "asc",
    };
    const saved = run(5, { config });
    install({
      runs: [saved],
      details: { 5: detail(5, { run: saved }) },
      tasks: { t1: task({ params: { config } }) },
    });
    renderScreen();
    await user.click(await screen.findByRole("button", { name: /^Open run/ }));

    const filter = await screen.findByRole("searchbox", {
      name: "Filter by symbol",
    });
    await user.type(filter, "msft");
    expect(screen.queryByRole("button", { name: "Open AAPL" })).toBeNull();
    expect(screen.getByRole("button", { name: "Open MSFT" })).toBeTruthy();
    expect(screen.getByText("Showing 1 of 2 available matches")).toBeTruthy();
    await user.clear(filter);
    expect(screen.getByRole("button", { name: "Open AAPL" })).toBeTruthy();

    await user.click(screen.getByRole("button", { name: "Use run settings" }));
    expect(document.activeElement).toBe(screen.getByLabelText("Preset"));
    await user.click(screen.getByRole("button", { name: "Run scan" }));
    expect(calls("post", "/analysis/scan")[0]?.[2].body).toEqual(config);
  });

  it("past run opens with the run time banner", async () => {
    const user = userEvent.setup();
    install({ runs: [run(5)], details: { 5: detail(5) } });
    renderScreen();
    const list = await screen.findByRole("list", { name: "Recent runs" });
    expect(within(list).getByText(/2 of 40/)).toBeTruthy();
    await user.click(within(list).getByRole("button", { name: /^Open run/ }));
    expect(
      await screen.findByText(
        `Run on ${formatDateTime(detail(5).run.created_at)} UTC; values are as of then.`,
      ),
    ).toBeTruthy();
    expect(screen.getByRole("table", { name: "Scan results" })).toBeTruthy();
  });

  it("empty result explains nothing matched", async () => {
    const user = userEvent.setup();
    const empty = detail(6, { hits: [], run: run(6, { matched: 0 }) });
    install({ runs: [run(6, { matched: 0 })], details: { 6: empty } });
    renderScreen();
    await user.click(await screen.findByRole("button", { name: /^Open run/ }));
    expect(
      await screen.findByText(/0 of 40 instruments met every condition/),
    ).toBeTruthy();
    // Said once, not as a title and again in the sentence.
    expect(screen.getAllByText(/Nothing matched/)).toHaveLength(1);
    expect(screen.queryByRole("table", { name: "Scan results" })).toBeNull();
  });

  it("error from the engine is shown in plain language", async () => {
    const user = userEvent.setup();
    install({
      postError: new EngineApiError(
        422,
        "scan.universe_empty",
        "None of these instruments has 1D bars yet, so there is nothing to scan.",
        "Sync that timeframe, or choose another timeframe or universe.",
      ),
    });
    renderScreen();
    await ready();
    await user.selectOptions(screen.getByLabelText("Preset"), "Unusual volume");
    await user.click(screen.getByRole("button", { name: "Run scan" }));
    const alert = await screen.findByRole("alert");
    expect(alert.textContent).toContain("nothing to scan");
    expect(alert.textContent).toContain("choose another timeframe");
    expect(alert.textContent).not.toContain("scan.universe_empty");
  });

  it("a failed scan task says why", async () => {
    install({
      tasks: {
        t1: task({
          state: "failed",
          error: {
            code: "tasks.failed",
            message: "The scan stopped because of an unexpected error.",
            hint: "See the engine log for details.",
          },
        }),
      },
    });
    const user = userEvent.setup();
    renderScreen();
    await ready();
    await user.selectOptions(screen.getByLabelText("Preset"), "Unusual volume");
    await user.click(screen.getByRole("button", { name: "Run scan" }));
    expect(
      await screen.findByText(
        "The scan stopped because of an unexpected error.",
      ),
    ).toBeTruthy();
  });

  it("no buy sell or signal wording on the screen", async () => {
    const user = userEvent.setup();
    const FORBIDDEN =
      /\b(buy|buys|buying|sell|sells|selling|avoid|avoids|signal|signals|bullish|bearish)\b/i;
    install({
      runs: [run(5), run(6, { matched: 0 })],
      details: {
        5: detail(5),
        6: detail(6, { hits: [], run: run(6, { matched: 0 }) }),
      },
      active: [task()],
    });
    const seen: string[] = [];
    const snap = () => {
      seen.push(document.body.textContent);
    };
    renderScreen();
    await screen.findByRole("region", { name: "Scan in progress" });
    await ready();
    snap();
    // Every preset, every option of every select.
    const preset = screen.getByLabelText<HTMLSelectElement>("Preset");
    for (const option of Array.from(preset.options)) {
      await user.selectOptions(preset, option.value);
      snap();
    }
    // Both past runs: results and empty.
    const list = screen.getByRole("list", { name: "Recent runs" });
    for (const button of within(list).getAllByRole("button", {
      name: /^Open run/,
    })) {
      await user.click(button);
      await screen.findByText(/Run on /);
      snap();
    }
    for (const text of seen) expect(text).not.toMatch(FORBIDDEN);
    expect(seen.join(" ")).toContain("not recommendations");
  });
});

describe("Scanner fixtures", () => {
  it("use the engine's own skip reason, word for word", () => {
    // Vitest runs from app/ (jsdom rewrites import.meta.url, so it is not used here).
    const engine = (file: string) =>
      readFileSync(
        join(
          process.cwd(),
          "..",
          "engine",
          "quantora_engine",
          "analysis",
          file,
        ),
        "utf8",
      );
    expect(engine("scan_task.py")).toContain(TOO_FEW_BARS_TEMPLATE);
    expect(engine("scan.py")).toMatch(/^MIN_BARS = 60\b/m);
    expect(tooFewBars(39, "1D")).toBe(
      TOO_FEW_BARS_TEMPLATE.slice(2, -1)
        .replace("{n}", "39")
        .replace("{tf}", "1D")
        .replace("{MIN_BARS}", "60"),
    );
  });
});
