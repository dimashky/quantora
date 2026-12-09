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
import { useSystem } from "../../state/system";
import { formatClock } from "./data";
import { SystemMonitor } from "./index";
import { MemoryChart } from "./MemoryChart";

const apiCall = vi.hoisted(() =>
  vi.fn<(method: string, path: string, opts?: unknown) => Promise<unknown>>(),
);
vi.mock("../../engine/client", () => ({ api: apiCall }));

// Canvas drawing is not available in jsdom: a stand-in chart records what it is fed.
const chart = vi.hoisted(() => ({
  setData: [] as { series: number; points: number }[],
  seriesCount: 0,
  reset() {
    this.setData = [];
    this.seriesCount = 0;
  },
}));
vi.mock("lightweight-charts", () => {
  const timeScale = {
    setVisibleLogicalRange: () => undefined,
    applyOptions: () => undefined,
  };
  return {
    ColorType: { Solid: "solid" },
    CrosshairMode: { Normal: 0 },
    LineStyle: { Solid: 0, Dashed: 2 },
    LineSeries: "Line",
    AreaSeries: "Area",
    createChart: () => ({
      addSeries: () => {
        const series = chart.seriesCount++;
        return {
          setData: (points: unknown[]) => {
            chart.setData.push({ series, points: points.length });
          },
          applyOptions: () => undefined,
        };
      },
      applyOptions: () => undefined,
      timeScale: () => timeScale,
      panes: () => [
        { setStretchFactor: () => undefined },
        { setStretchFactor: () => undefined },
      ],
      subscribeCrosshairMove: () => undefined,
      unsubscribeCrosshairMove: () => undefined,
      remove: () => undefined,
    }),
  };
});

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
  // jsdom has no font loading; the chart waits on it to repaint its axes.
  Object.defineProperty(document, "fonts", {
    configurable: true,
    value: { ready: Promise.resolve() },
  });
});

const GIB = 1024 ** 3;
const MIB = 1024 ** 2;
const T0 = Date.UTC(2026, 11, 4, 10, 0);

const HARDWARE = {
  arm64: true,
  chip: "Apple M2",
  memsize_bytes: 16 * GIB,
  p_cores: 4,
  e_cores: 4,
  gpu_cores: null,
  macos: "15.2",
  disk_free_bytes: 200 * GIB,
  suggested_profile: "economy",
};

function metrics(t: number, extra: Record<string, unknown> = {}) {
  return {
    t,
    level: 2,
    swap_used: 1.5 * GIB,
    compressed_bytes: 3 * GIB,
    wired_bytes: 2 * GIB,
    pageouts_total: 1000,
    cpu_pct: 12.5,
    engine_footprint: 212 * MIB,
    app_footprint: null,
    top_processes: [
      ["Safari", 2 * GIB],
      ["Xcode", 1.2 * GIB],
    ],
    gpu_pct: null,
    disk_free: 200 * GIB,
    data_dir_bytes: 1.3 * GIB,
    ...extra,
  };
}

function profile(name: string, override: boolean) {
  return {
    name,
    override,
    batch_rows: 100_000,
    bg_concurrency: 2,
    duckdb_memory_mb: 2048,
    duckdb_threads: 4,
    engine_budget_mb: 3072,
    headroom_mb: 5632,
  };
}

const THRESHOLDS = {
  swap_elevated: 300 * MIB,
  swap_critical: 2048 * MIB,
  compressed_elevated: 700 * MIB,
  pageout_elevated: 640,
  pageout_critical: 3000,
};

function status(
  profileName = "economy",
  override = false,
  sample: Record<string, unknown> = {},
) {
  return {
    metrics: metrics(T0, sample),
    pressure: {
      state: "normal",
      level: 2,
      swap_delta_60s: 0,
      compressed_delta_60s: 48 * MIB,
      pageout_rate: 0,
      thresholds: THRESHOLDS,
    },
    profile: profile(profileName, override),
    resources: {
      active: [],
      budget_mb: 2560,
      profile: profileName,
      state: "normal",
      used_mb: 0,
      waiting: 0,
    },
  };
}

function task(id: string, state: string, extra: Record<string, unknown> = {}) {
  return {
    id,
    type: "sync_bars",
    state,
    priority: "background",
    params: { instrument_id: 2, tf: "1h" },
    progress: state === "running" ? 0.42 : 0,
    notes: [],
    error: null,
    created_at: T0,
    started_at: null,
    finished_at: null,
    ...extra,
  };
}

interface Answers {
  status?: () => unknown;
  tasks?: unknown[];
  profile?: (body: unknown) => Promise<unknown>;
  action?: (path: string, id: string) => Promise<unknown>;
}

function engineAnswers(a: Answers = {}) {
  apiCall.mockImplementation((method, path, opts) => {
    const o = (opts ?? {}) as {
      path?: { task_id?: string };
      body?: unknown;
      query?: { kind?: string };
    };
    if (method === "put" && path === "/settings/profile")
      return a.profile?.(o.body) ?? Promise.resolve(profile("economy", false));
    if (method === "post")
      return (
        a.action?.(path, o.path?.task_id ?? "") ??
        Promise.resolve(task(o.path?.task_id ?? "", "paused"))
      );
    switch (path) {
      case "/system/hardware":
        return Promise.resolve(HARDWARE);
      case "/system/status":
        return Promise.resolve(a.status?.() ?? status());
      case "/settings":
        return Promise.resolve({ network_mode: "offline" });
      case "/instruments":
        return Promise.resolve([
          {
            id: 2,
            symbol: "BTCUSDT",
            name: null,
            asset_class: "crypto",
          },
        ]);
      case "/llm/status":
        return Promise.resolve({
          backend: "api_key",
          blocked_by: "llm.offline",
          can_send: false,
          credential_present: false,
          prices_as_of: "",
          tiers: [],
        });
      case "/llm/usage":
        return Promise.resolve({
          period: (o.query as { period?: string } | undefined)?.period ?? "day",
          since_ms: 0,
          cost_usd_micros: 1_500_000,
          calls: 3,
          tokens: 1200,
          by_model: { "m-small": 3 },
          caps: {
            month_usd: 20,
            day_usd: 2,
            run_usd: 0.5,
            call_usd: 0.1,
            chatgpt_day_requests: 200,
            chatgpt_day_tokens: 2_000_000,
          },
          last_refusal: null,
        });
      case "/models":
        return Promise.resolve({
          models: [
            {
              id: "kronos-base",
              name: "Kronos-base",
              family: "kronos",
              variant: "base",
              licence: "MIT",
              revision: "abc123abc123",
              state: "ready",
              installed: true,
              environment_ready: true,
              missing: [],
              bytes: 1,
              outputs: "sample_paths",
              channels: ["open", "high", "low", "close", "volume", "turnover"],
              uses_volume: true,
              max_context: 512,
              max_horizon: 120,
              backend: "mps",
              backend_requested: "auto",
              pending_runs: 0,
              last_used_at: T0,
              last_peak_mb: 400,
              last_load_ms: 1200,
              idle_unload_s: 300,
              error: null,
              install_task_id: null,
            },
          ],
          pool: { slots: 1, resident: 1, used_mb: 400, budget_mb: 3072 },
        });
      case "/tasks": {
        const items = a.tasks ?? [];
        return Promise.resolve({ items, total: items.length });
      }
      case "/audit":
        return Promise.resolve(
          o.query?.kind === "egress"
            ? [
                {
                  id: 9,
                  ts: T0,
                  kind: "egress",
                  action: "request",
                  target: "data-api.binance.vision",
                  detail: {
                    method: "GET",
                    host: "data-api.binance.vision",
                    path: "/api/v3/klines",
                    provider: "binance",
                    ms: 967,
                    status: 200,
                  },
                },
              ]
            : [],
        );
      default:
        return Promise.reject(new Error(`unexpected ${method} ${path}`));
    }
  });
}

function renderScreen(ui = <SystemMonitor />) {
  const qc = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  return render(
    <QueryClientProvider client={qc}>
      <TooltipProvider>{ui}</TooltipProvider>
    </QueryClientProvider>,
  );
}

beforeEach(() => {
  useEngineStatus.getState().reset();
  act(() => {
    useEngineStatus.getState().applyShellState({ kind: "ready", port: 7 });
    useSystem.getState().reset();
  });
  apiCall.mockReset();
  chart.reset();
});

afterEach(() => {
  cleanup();
  vi.useRealTimers();
});

describe("SystemMonitor", () => {
  it("pressure is live only from the open socket or a status fetched since it opened", async () => {
    engineAnswers();
    act(() => {
      useEngineStatus.getState().setStream("open");
    });
    renderScreen();
    const state = () => document.querySelector(".q-pressure-state");
    await waitFor(() => {
      expect(state()?.getAttribute("data-pressure")).toBe("normal");
    });
    act(() => {
      useSystem.getState().setPressure({ state: "elevated" });
    });
    expect(state()?.getAttribute("data-pressure")).toBe("elevated");
    expect(state()?.hasAttribute("data-live")).toBe(true);

    // The socket drops: the stream clears its live values, and the status fetched before
    // the drop is shown as last known until a fetch after the reopen.
    act(() => {
      useEngineStatus.getState().setStream("closed");
      useSystem.getState().clearLive();
    });
    expect(state()?.getAttribute("data-pressure")).toBe("normal");
    expect(state()?.hasAttribute("data-live")).toBe(false);
    expect(within(state() as HTMLElement).getByText("Last known")).toBeTruthy();
  });

  it("renders n/a for missing metrics", async () => {
    engineAnswers();
    renderScreen();

    // The app footprint, WebKit, GPU utilisation and GPU cores are not readable here.
    const app = await screen.findByRole("note", { name: /^App: n\/a/ });
    expect(app.textContent).toBe("n/a");
    expect(
      screen.getByRole("note", { name: /^WebKit content: n\/a/ }).textContent,
    ).toBe("n/a");
    expect(screen.getByRole("note", { name: /^GPU: n\/a/ })).toBeTruthy();
    expect(
      await screen.findByRole("note", { name: /^GPU cores: n\/a/ }),
    ).toBeTruthy();

    // The reason is one hover (or focus) away.
    const user = userEvent.setup();
    await user.hover(screen.getByRole("note", { name: /^WebKit content/ }));
    expect(
      (await screen.findAllByText(/separate system service/)).length,
    ).toBeGreaterThan(0);

    // Values that are present are not n/a.
    expect(screen.getByText("212 MB")).toBeTruthy();
    expect(screen.getByText("12.5%")).toBeTruthy();
  });

  it("app footprint is n/a in the browser preview, whatever the engine measured", async () => {
    // The harness engine's parent is a node script: its footprint is not the app's.
    engineAnswers({
      status: () => status("economy", false, { app_footprint: 21 * MIB }),
    });
    renderScreen();
    expect(
      await screen.findByRole("note", {
        name: /^App: n\/a\. This is the browser preview/,
      }),
    ).toBeTruthy();
    expect(screen.queryByText("21 MB")).toBeNull();
  });

  it("app footprint shows under Tauri, or n/a with the engine's reason", async () => {
    const g = globalThis as { isTauri?: boolean };
    g.isTauri = true;
    try {
      engineAnswers({
        status: () => status("economy", false, { app_footprint: 300 * MIB }),
      });
      const { unmount } = renderScreen();
      expect(await screen.findByText("300 MB")).toBeTruthy();
      unmount();

      engineAnswers({ status: () => status() });
      renderScreen();
      expect(
        await screen.findByRole("note", {
          name: "App: n/a. The engine could not read the app's footprint.",
        }),
      ).toBeTruthy();
    } finally {
      delete g.isTauri;
    }
  });

  it("shows loaded models and the AI usage panel", async () => {
    engineAnswers();
    renderScreen();
    expect(
      await screen.findByText("1 loaded. Pool 400 of 3072 MiB."),
    ).toBeTruthy();
    expect(screen.getByRole("button", { name: "Open Models" })).toBeTruthy();
    expect(
      await screen.findByRole("region", { name: "AI usage" }),
    ).toBeTruthy();
    expect(await screen.findByText(/Today: \$1\.50 of \$2\.00/)).toBeTruthy();
  });

  it("profile override calls engine and updates status", async () => {
    let current = status("economy", false);
    engineAnswers({
      status: () => current,
      profile: () => {
        current = status("performance", true);
        return Promise.resolve(current.profile);
      },
    });
    renderScreen();
    const user = userEvent.setup();

    await user.click(
      await screen.findByRole("button", { name: "Profile: Economy" }),
    );
    await user.click(
      await screen.findByRole("menuitemradio", { name: /Performance/ }),
    );

    expect(apiCall).toHaveBeenCalledWith("put", "/settings/profile", {
      body: { profile: "performance" },
    });
    expect(
      await screen.findByRole("button", { name: "Profile: Performance" }),
    ).toBeTruthy();
    expect(screen.getByText("Chosen by you")).toBeTruthy();

    // Back to the suggestion: `null`.
    await user.click(
      screen.getByRole("button", { name: "Profile: Performance" }),
    );
    await user.click(
      await screen.findByRole("menuitemradio", { name: /Follow this Mac/ }),
    );
    expect(apiCall).toHaveBeenCalledWith("put", "/settings/profile", {
      body: { profile: null },
    });
  });

  it("shows the engine's message and hint when a profile change fails", async () => {
    engineAnswers({
      profile: () =>
        Promise.reject(
          new EngineApiError(
            409,
            "profile.busy",
            "A profile change is already in progress.",
            "Wait for it to finish, then try again.",
          ),
        ),
    });
    renderScreen();
    const user = userEvent.setup();
    await user.click(
      await screen.findByRole("button", { name: "Profile: Economy" }),
    );
    await user.click(
      await screen.findByRole("menuitemradio", { name: /Balanced/ }),
    );
    const alert = await screen.findByRole("alert");
    expect(alert.textContent).toContain(
      "A profile change is already in progress.",
    );
    expect(alert.textContent).toContain(
      "Wait for it to finish, then try again.",
    );
  });

  it("task actions call the right endpoints", async () => {
    engineAnswers({
      tasks: [
        task("t-run", "running"),
        task("t-pause", "paused"),
        task("t-int", "interrupted", { notes: ["Stopped: offline mode"] }),
        task("t-wait", "awaiting_confirmation"),
        task("t-done", "completed"),
      ],
    });
    renderScreen();
    const user = userEvent.setup();
    const list = await screen.findByRole("table", { name: "Tasks" });
    const row = (id: string) => within(list).getByTestId(`task-${id}`);

    await waitFor(() => {
      expect(within(list).getAllByRole("row")).toHaveLength(5);
    });
    const actionsOf = (id: string) =>
      within(row(id))
        .queryAllByRole("button")
        .map((b) => b.textContent);
    expect(actionsOf("t-run")).toEqual(["Pause", "Cancel"]);
    expect(actionsOf("t-pause")).toEqual(["Resume", "Cancel"]);
    expect(actionsOf("t-int")).toEqual(["Resume", "Cancel"]);
    expect(actionsOf("t-wait")).toEqual(["Cancel"]);
    expect(actionsOf("t-done")).toEqual([]);

    await user.click(
      within(row("t-run")).getByRole("button", { name: "Pause" }),
    );
    expect(apiCall).toHaveBeenCalledWith("post", "/tasks/{task_id}/pause", {
      path: { task_id: "t-run" },
    });
    await user.click(
      within(row("t-pause")).getByRole("button", { name: "Resume" }),
    );
    expect(apiCall).toHaveBeenCalledWith("post", "/tasks/{task_id}/resume", {
      path: { task_id: "t-pause" },
    });
    await user.click(
      within(row("t-int")).getByRole("button", { name: "Cancel" }),
    );
    expect(apiCall).toHaveBeenCalledWith("post", "/tasks/{task_id}/cancel", {
      path: { task_id: "t-int" },
    });

    // The list is read again after each action.
    const listReads = apiCall.mock.calls.filter(([, p]) => p === "/tasks");
    expect(listReads.length).toBeGreaterThan(1);
  });

  it("shows the engine's message and hint when a task action fails", async () => {
    engineAnswers({
      tasks: [task("t-int", "interrupted")],
      action: () =>
        Promise.reject(
          new EngineApiError(
            409,
            "task.invalid_state",
            "This task has already finished.",
            "Refresh the list.",
          ),
        ),
    });
    renderScreen();
    const user = userEvent.setup();
    await user.click(await screen.findByRole("button", { name: "Resume" }));
    const alert = await screen.findByRole("alert");
    expect(alert.textContent).toContain("This task has already finished.");
    expect(alert.textContent).toContain("Refresh the list.");
  });

  it("empty task list names the next action", async () => {
    engineAnswers({ tasks: [] });
    renderScreen();
    expect(
      await screen.findByText(
        "No tasks yet — Sync a symbol or Import a file from the Data screen",
      ),
    ).toBeTruthy();
  });

  it("lists egress requests without query values or headers", async () => {
    engineAnswers();
    renderScreen();
    const log = await screen.findByRole("table", { name: "Egress log" });
    await waitFor(() => {
      expect(within(log).getByText("GET /api/v3/klines")).toBeTruthy();
    });
    expect(within(log).getByText("data-api.binance.vision")).toBeTruthy();
    expect(log.textContent).not.toContain("?");
    expect(await screen.findByText("Offline")).toBeTruthy();
  });

  it("gauges use engine thresholds", async () => {
    engineAnswers();
    renderScreen();
    // Values that differ from the old built-in constants, so a copy would show.
    const swap = await screen.findByRole("meter", {
      name: /^Swap, against/,
    });
    expect(swap.getAttribute("aria-label")).toContain("300 MB");
    expect(swap.querySelector("[title='Critical at +2.00 GB']")).not.toBeNull();
    expect(
      screen
        .getByRole("meter", { name: /^Compressed/ })
        .getAttribute("aria-label"),
    ).toContain("700 MB");
    const pageouts = screen.getByRole("meter", { name: /^Pageouts/ });
    expect(pageouts.getAttribute("aria-label")).toContain("640/s");
    expect(
      pageouts.querySelector("[title='Critical at 3,000/s']"),
    ).not.toBeNull();
  });

  it("egress refetches only while visible", async () => {
    const observers: {
      cb: (entries: { isIntersecting: boolean }[]) => void;
      disconnected: boolean;
    }[] = [];
    vi.stubGlobal(
      "IntersectionObserver",
      class {
        o = {
          cb: undefined as unknown as (
            e: { isIntersecting: boolean }[],
          ) => void,
          disconnected: false,
        };
        constructor(cb: (e: { isIntersecting: boolean }[]) => void) {
          this.o.cb = cb;
          observers.push(this.o);
        }
        observe() {
          /* the test drives visibility */
        }
        unobserve() {
          /* none */
        }
        disconnect() {
          this.o.disconnected = true;
        }
      },
    );
    try {
      engineAnswers();
      const view = renderScreen();
      await screen.findByRole("table", { name: "Egress log" });
      const audits = () =>
        apiCall.mock.calls.filter((c) => c[1] === "/audit").length;
      const show = (isIntersecting: boolean) => {
        act(() => {
          for (const o of observers) o.cb([{ isIntersecting }]);
        });
      };
      vi.useFakeTimers({
        toFake: [
          "setTimeout",
          "clearTimeout",
          "setInterval",
          "clearInterval",
          "Date",
        ],
      });
      vi.setSystemTime(Date.now());

      // Off screen: no polling.
      show(false);
      const base = audits();
      await act(async () => {
        await vi.advanceTimersByTimeAsync(20_000);
      });
      expect(audits()).toBe(base);

      // On screen: one refetch (two kinds) per 5 s.
      show(true);
      await act(async () => {
        await vi.advanceTimersByTimeAsync(5100);
      });
      expect(audits()).toBe(base + 2);

      // An engine notice refetches at once.
      act(() => {
        useSystem.getState().addNotice({
          code: "x",
          level: "info",
          message: "m",
          receivedAt: Date.now(),
        });
      });
      await act(async () => {
        await vi.advanceTimersByTimeAsync(10);
      });
      expect(audits()).toBe(base + 4);

      // Hidden again: it stops.
      show(false);
      await act(async () => {
        await vi.advanceTimersByTimeAsync(20_000);
      });
      expect(audits()).toBe(base + 4);

      // Leaving the screen disconnects the observer.
      view.unmount();
      expect(observers.every((o) => o.disconnected)).toBe(true);
    } finally {
      vi.unstubAllGlobals();
    }
  });

  it("marks live readouts Last known while the event socket is down", async () => {
    engineAnswers();
    act(() => {
      useEngineStatus.getState().setStream("open");
    });
    renderScreen();
    await screen.findByText("Wired");
    await waitFor(() => {
      expect(screen.getByText("12.5%")).toBeTruthy();
    });
    expect(screen.queryAllByText(/^Last known/)).toHaveLength(0);

    act(() => {
      useEngineStatus.getState().setStream("closed");
      useSystem.getState().clearLive();
    });
    const readouts = screen.getByRole("group", { name: "Current readings" });
    // The time is that of the last sample the readouts hold.
    expect(
      within(readouts).getByText(`Last known ${formatClock(T0)}`),
    ).toBeTruthy();
    expect(
      within(
        screen.getByRole("region", { name: "Footprint by process" }),
      ).getByText(/^Last known/),
    ).toBeTruthy();

    act(() => {
      useEngineStatus.getState().setStream("open");
    });
    expect(within(readouts).queryByText(/^Last known/)).toBeNull();
    expect(
      within(
        screen.getByRole("region", { name: "Footprint by process" }),
      ).queryByText(/^Last known/),
    ).toBeNull();
  });

  it("shows no Last known marker on a cold start with no sample", async () => {
    apiCall.mockImplementation((_m, path) =>
      path === "/system/status"
        ? Promise.resolve({ ...status(), metrics: null })
        : Promise.reject(new Error("pending")),
    );
    act(() => {
      useEngineStatus.getState().setStream("connecting");
    });
    renderScreen();
    await screen.findByRole("group", { name: "Current readings" });
    await waitFor(() => {
      expect(apiCall).toHaveBeenCalledWith(
        "get",
        "/system/status",
        expect.anything(),
      );
    });
    // The readouts, Memory and Footprint sections hold no sample, so they mark nothing.
    expect(
      within(
        screen.getByRole("region", { name: "Footprint by process" }),
      ).queryByText(/Last known/),
    ).toBeNull();
    expect(
      within(
        screen.getByRole("group", { name: "Current readings" }),
      ).queryByText(/Last known/),
    ).toBeNull();
  });

  it("metrics chart throttled to 1 Hz", () => {
    vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout", "Date"] });
    vi.setSystemTime(T0);
    act(() => {
      useSystem.getState().setMetrics(metrics(T0 - 2000));
    });
    renderScreen(<MemoryChart />);
    // Three series (swap, compressed, engine footprint), fed once on mount.
    const feeds = () => chart.setData.filter((c) => c.series === 1).length;
    expect(chart.seriesCount).toBe(3);
    expect(feeds()).toBe(1);

    // A burst of samples inside one second: at most one more feed.
    for (let i = 1; i <= 5; i++) {
      act(() => {
        vi.setSystemTime(T0 + i * 150);
        useSystem.getState().setMetrics(metrics(T0 + i * 150));
      });
    }
    expect(feeds()).toBeLessThanOrEqual(2);

    // The rest arrive together once the second is up, carrying the latest sample.
    act(() => {
      vi.advanceTimersByTime(1000);
    });
    expect(feeds()).toBe(2);
    expect(chart.setData.at(-2)?.points).toBe(6);

    // Nothing new: no feed.
    act(() => {
      vi.advanceTimersByTime(5000);
    });
    expect(feeds()).toBe(2);
  });
});
