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
import type { ReactNode } from "react";
import {
  afterEach,
  beforeAll,
  beforeEach,
  describe,
  expect,
  it,
  vi,
} from "vitest";

import { TooltipProvider } from "../design/primitives";
import { useEngineStatus } from "../state/engineStatus";
import { useSystem } from "../state/system";
import { useUi } from "../state/ui";
import { EngineGate } from "./EngineGate";
import { Layout } from "./Layout";
import { StatusBar } from "./StatusBar";

const invoke = vi.hoisted(() => vi.fn<(cmd: string) => Promise<unknown>>());
const apiCall = vi.hoisted(() =>
  vi.fn<(method: string, path: string, opts?: unknown) => Promise<unknown>>(),
);

vi.mock("@tauri-apps/api/core", () => ({
  invoke,
  isTauri: () => false,
}));

vi.mock("../engine/client", () => ({ api: apiCall }));
// The Asset workspace has its own tests; here it only has to be the screen that shows.
vi.mock("../screens/AssetWorkspace", () => ({
  AssetWorkspace: () => <p>Asset workspace</p>,
}));
vi.mock("../screens/Watchlists", () => ({
  Watchlists: () => <p>Watchlists screen</p>,
}));
vi.mock("../screens/Scanner", () => ({
  Scanner: () => <p>Scanner screen</p>,
}));
vi.mock("../screens/Data", () => ({
  Data: () => <p>Data screen</p>,
}));
vi.mock("../screens/ForecastLab", () => ({
  ForecastLab: () => <p>Forecast Lab screen</p>,
}));
vi.mock("../screens/Research", () => ({
  Research: () => <p>Research screen</p>,
}));
vi.mock("../screens/Models", () => ({
  Models: () => <p>Models screen</p>,
}));
vi.mock("../screens/SystemMonitor", () => ({
  SystemMonitor: () => <p>System monitor</p>,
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
});

function wrap(ui: ReactNode, qc = new QueryClient()) {
  qc.setDefaultOptions({ queries: { retry: false } });
  return render(
    <QueryClientProvider client={qc}>
      <TooltipProvider>{ui}</TooltipProvider>
    </QueryClientProvider>,
  );
}

function engineAnswers(overrides: Record<string, unknown> = {}) {
  const answers: Record<string, unknown> = {
    "/settings": { network_mode: "offline" },
    "/system/status": {
      profile: { name: "balanced", override: false },
      pressure: { state: "normal" },
    },
    "/tasks": { items: [], total: 2 },
    ...overrides,
  };
  apiCall.mockImplementation((_method, path) => Promise.resolve(answers[path]));
}

beforeEach(() => {
  useEngineStatus.getState().reset();
  useSystem.getState().reset();
  useUi.getState().reset();
  invoke.mockReset();
  invoke.mockResolvedValue(undefined);
  apiCall.mockReset();
  engineAnswers();
});

afterEach(() => {
  cleanup();
});

const ready = () => {
  act(() => {
    useEngineStatus.getState().applyShellState({ kind: "ready", port: 7 });
  });
};

describe("EngineGate", () => {
  it("each engine state renders its copy and actions", async () => {
    const user = userEvent.setup();
    wrap(
      <EngineGate>
        <p>Last content</p>
      </EngineGate>,
    );

    // Starting: on the first render, with no data fetched.
    expect(screen.getByRole("status").textContent).toBe("Starting engine…");
    expect(screen.queryByText("Last content")).toBeNull();
    expect(apiCall).not.toHaveBeenCalled();

    // Ready: the children.
    ready();
    expect(screen.getByText("Last content")).toBeTruthy();
    expect(screen.queryByText("Starting engine…")).toBeNull();

    // Restarting: a banner over the last content, which stays mounted. Restart 2 is the
    // third of the five tries.
    act(() => {
      useEngineStatus
        .getState()
        .applyShellState({ kind: "restarting", attempt: 2, inMs: 2000 });
    });
    expect(screen.getByText("Last content")).toBeTruthy();
    expect(screen.getByRole("alert").textContent).toBe(
      "Engine stopped — restarting (attempt 3 of 5)",
    );
    // The old content cannot be used (or send requests) while the engine is down.
    const content = screen.getByText("Last content").closest(".q-gate-content");
    expect(content?.hasAttribute("inert")).toBe(true);
    // The new start that follows keeps the banner and the content.
    act(() => {
      useEngineStatus.getState().applyShellState({ kind: "starting" });
    });
    expect(screen.getByText("Last content")).toBeTruthy();
    expect(screen.getByRole("alert").textContent).toBe(
      "Engine stopped — restarting (attempt 3 of 5)",
    );
    ready();
    expect(screen.queryByRole("alert")).toBeNull();
    expect(
      screen
        .getByText("Last content")
        .closest(".q-gate-content")
        ?.hasAttribute("inert"),
    ).toBe(false);

    // Failed: the engine's message and hint verbatim, plus both actions.
    act(() => {
      useEngineStatus.getState().applyShellState({
        kind: "failed",
        error: {
          code: "store.locked",
          message: "Another Quantora engine is using the data folder.",
          hint: "Quit the other copy of Quantora, then restart the engine.",
        },
      });
    });
    expect(screen.queryByText("Last content")).toBeNull();
    const failed = screen.getByRole("alert");
    expect(failed.textContent).toContain(
      "Another Quantora engine is using the data folder.",
    );
    expect(failed.textContent).toContain(
      "Quit the other copy of Quantora, then restart the engine.",
    );
    expect(within(failed).queryByText(/Backup/)).toBeNull();
    await user.click(screen.getByRole("button", { name: "Restart engine" }));
    expect(invoke).toHaveBeenCalledWith("engine_restart");
    await user.click(screen.getByRole("button", { name: "Open logs" }));
    expect(invoke).toHaveBeenCalledWith("open_logs");
  });

  it("a failed Open logs says why", async () => {
    const user = userEvent.setup();
    invoke.mockRejectedValue("Finder could not open the logs folder.");
    useEngineStatus.getState().applyShellState({ kind: "failed", error: null });
    wrap(<EngineGate>content</EngineGate>);
    expect(screen.getByRole("alert").textContent).toContain(
      "The engine could not start.",
    );
    await user.click(screen.getByRole("button", { name: "Open logs" }));
    expect(
      await screen.findByText("Finder could not open the logs folder."),
    ).toBeTruthy();
  });

  it("store.migration_failed also shows the backup path from the hint", () => {
    const path =
      "/Users/me/Library/Application Support/Quantora/app.sqlite.pre-v3.bak";
    useEngineStatus.getState().applyShellState({
      kind: "failed",
      error: {
        code: "store.migration_failed",
        message: "Updating the database to version 3 failed.",
        hint: `Your data was left unchanged. A backup was saved at ${path}.`,
      },
    });
    wrap(<EngineGate>content</EngineGate>);
    const failed = screen.getByRole("alert");
    expect(failed.textContent).toContain(
      `Your data was left unchanged. A backup was saved at ${path}.`,
    );
    expect(within(failed).getByTestId("backup-path").textContent).toBe(path);
    expect(screen.getByRole("button", { name: "Restart engine" })).toBeTruthy();
    expect(screen.getByRole("button", { name: "Open logs" })).toBeTruthy();
  });

  it("fatal shows the app's message and both actions", () => {
    useEngineStatus
      .getState()
      .setFatal(
        "The Quantora engine did not accept this window's access token.",
      );
    wrap(<EngineGate>content</EngineGate>);
    expect(screen.getByRole("alert").textContent).toContain(
      "The Quantora engine did not accept this window's access token.",
    );
    expect(screen.getByRole("button", { name: "Restart engine" })).toBeTruthy();
    expect(screen.getByRole("button", { name: "Open logs" })).toBeTruthy();
  });

  it("no copy has an exclamation mark or an apology", () => {
    for (const status of [
      { kind: "starting" },
      { kind: "failed", error: null },
      { kind: "stopped" },
    ] as const) {
      useEngineStatus.getState().applyShellState(status);
      const { container, unmount } = wrap(<EngineGate>content</EngineGate>);
      expect(container.textContent).not.toMatch(/!|sorry|apolog/i);
      unmount();
    }
  });
});

describe("Rail", () => {
  const NAMES = [
    "Dashboard",
    "Asset",
    "Watchlists",
    "Scanner",
    "Research",
    "Forecast Lab",
    "Settings",
  ] as const;

  it("rail stays dark in the Daylight theme", () => {
    document.documentElement.dataset.theme = "daylight";
    try {
      ready();
      wrap(<Layout />);
      const nav = screen.getByRole("navigation", { name: "Main" });
      // The traffic-light strip belongs to the title row and follows the page theme;
      // the rail below it is always dark.
      const strip = nav.querySelector(".q-rail-traffic");
      const body = nav.querySelector(".q-rail-body");
      expect(strip?.closest("[data-theme]")).toBe(document.documentElement);
      expect(body?.getAttribute("data-theme")).toBe("dark");
      expect(
        body?.contains(within(nav).getByRole("toolbar", { name: "Screens" })),
      ).toBe(true);
    } finally {
      delete document.documentElement.dataset.theme;
    }
  });

  it("rail items dip when pressed", () => {
    ready();
    wrap(<Layout />);
    const nav = screen.getByRole("navigation", { name: "Main" });
    for (const item of within(nav).getAllByRole("button"))
      expect(item.classList.contains("q-press")).toBe(true);
  });

  it("rail fully keyboard navigable", async () => {
    const user = userEvent.setup();
    ready();
    wrap(<Layout />);
    const nav = screen.getByRole("navigation", { name: "Main" });
    const items = within(nav).getAllByRole("button");
    expect(items.map((b) => b.getAttribute("aria-label"))).toEqual(NAMES);
    // Roving tabindex: only the current screen is in the tab order.
    expect(items.map((b) => b.tabIndex)).toEqual([0, -1, -1, -1, -1, -1, -1]);
    expect(items[0]?.getAttribute("aria-current")).toBe("page");

    await user.tab();
    expect(document.activeElement).toBe(items[0]);
    // Its tooltip opens on focus.
    expect((await screen.findByRole("tooltip")).textContent).toBe("Dashboard");

    await user.keyboard("{ArrowDown}");
    expect(document.activeElement).toBe(items[1]);
    await user.keyboard("{ArrowUp}{ArrowUp}");
    expect(document.activeElement).toBe(items.at(-1)); // wraps to the end
    await user.keyboard("{Home}");
    expect(document.activeElement).toBe(items[0]);
    await user.keyboard("{End}{ArrowDown}");
    expect(document.activeElement).toBe(items[0]); // wraps to the start

    await user.keyboard("{ArrowDown}{ArrowDown}{Enter}");
    expect(items[2]?.getAttribute("aria-current")).toBe("page");
    expect(items.map((b) => b.tabIndex)).toEqual([-1, -1, 0, -1, -1, -1, -1]);
    const main = screen.getByRole("main");
    expect(within(main).getByRole("heading", { level: 1 }).textContent).toBe(
      "Watchlists",
    );
    expect(within(main).getByText("Watchlists screen")).toBeTruthy();

    // Leaving the rail and coming back lands on the current screen.
    await user.keyboard("{ArrowDown}");
    await user.click(document.body);
    await user.tab();
    expect(document.activeElement).toBe(items[2]);
  });

  it("Scanner is reachable in the rail by keyboard", async () => {
    const user = userEvent.setup();
    ready();
    wrap(<Layout />);
    const nav = screen.getByRole("navigation", { name: "Main" });
    const items = within(nav).getAllByRole("button");
    expect(items[3]?.getAttribute("aria-label")).toBe("Scanner");
    await user.tab();
    await user.keyboard("{ArrowDown}{ArrowDown}{ArrowDown}{Enter}");
    expect(items[3]?.getAttribute("aria-current")).toBe("page");
    const main = screen.getByRole("main");
    expect(within(main).getByRole("heading", { level: 1 }).textContent).toBe(
      "Scanner",
    );
    expect(within(main).getByText("Scanner screen")).toBeTruthy();
  });

  it("every screen shows its content or a placeholder that names it", async () => {
    const user = userEvent.setup();
    ready();
    wrap(<Layout />);
    for (const name of NAMES) {
      await user.click(screen.getByRole("button", { name }));
      const main = screen.getByRole("main");
      expect(within(main).getByRole("heading", { level: 1 }).textContent).toBe(
        name,
      );
      if (name === "Dashboard") {
        expect(await within(main).findByLabelText("Dashboard")).toBeTruthy();
        continue;
      }
      if (name === "Settings") {
        expect(
          await within(main).findByRole("heading", { name: "Resources" }),
        ).toBeTruthy();
        continue;
      }
      const text = {
        Asset: "Asset workspace",
        Watchlists: "Watchlists screen",
        Scanner: "Scanner screen",
        Research: "Research screen",
        "Forecast Lab": "Forecast Lab screen",
      }[name];
      if (text) expect(await within(main).findByText(text)).toBeTruthy();
    }
  });

  it("groups Data, Models, System, and Logs under the same Settings entry", async () => {
    const user = userEvent.setup();
    ready();
    wrap(<Layout />);
    const rail = screen.getByRole("toolbar", { name: "Screens" });
    const settings = within(rail).getByRole("button", { name: "Settings" });
    await user.click(settings);
    const tablist = screen.getByRole("tablist", { name: "Settings sections" });
    expect(
      within(tablist)
        .getAllByRole("tab")
        .map((tab) => tab.textContent),
    ).toEqual(["Settings", "Models", "System", "Data", "Logs"]);

    const models = within(tablist).getByRole("tab", { name: "Models" });
    within(tablist).getByRole("tab", { name: "Settings" }).focus();
    await user.keyboard("{ArrowRight}");
    expect(document.activeElement).toBe(models);
    expect(models.getAttribute("aria-selected")).toBe("false");
    await user.keyboard("{Enter}");
    expect(await screen.findByText("Models screen")).toBeTruthy();
    expect(settings.getAttribute("aria-current")).toBe("page");

    act(() => {
      useUi.getState().setScreen("data");
    });
    expect(await screen.findByText("Data screen")).toBeTruthy();
    expect(
      within(tablist)
        .getByRole("tab", { name: "Data" })
        .getAttribute("aria-selected"),
    ).toBe("true");
    expect(screen.getByRole("heading", { level: 1 }).textContent).toBe(
      "Settings",
    );

    await user.click(within(tablist).getByRole("tab", { name: "System" }));
    expect(await screen.findByText("System monitor")).toBeTruthy();
  });

  it("the window can be dragged from the top edge", () => {
    const { container } = wrap(<Layout />);
    expect(
      container.querySelectorAll("[data-tauri-drag-region]").length,
    ).toBeGreaterThan(0);
  });
});

describe("StatusBar", () => {
  it("status bar reflects pressure from metrics store", async () => {
    ready();
    wrap(<StatusBar />);
    const bar = screen.getByRole("contentinfo");
    const pressure = await within(bar).findByText("Pressure: normal");
    expect(
      pressure.closest("[data-pressure]")?.getAttribute("data-pressure"),
    ).toBe("normal");

    act(() => {
      useSystem.getState().setPressure({ state: "elevated" });
    });
    const elevated = within(bar).getByText("Pressure: elevated");
    expect(
      elevated.closest("[data-pressure]")?.getAttribute("data-pressure"),
    ).toBe("elevated");

    act(() => {
      useSystem.getState().setPressure({ state: "critical" });
    });
    const critical = within(bar).getByText("Pressure: critical");
    expect(
      critical.closest("[data-pressure]")?.getAttribute("data-pressure"),
    ).toBe("critical");
  });

  it("shows network mode, profile and running tasks from the engine", async () => {
    engineAnswers({ "/settings": { network_mode: "sync" } });
    ready();
    wrap(<StatusBar />);
    const bar = screen.getByRole("contentinfo");
    const mode = await within(bar).findByText("Sync");
    expect(mode.closest("[data-mode]")?.getAttribute("data-mode")).toBe("sync");
    expect(await within(bar).findByText("Balanced")).toBeTruthy();
    expect(await within(bar).findByText("2 running tasks")).toBeTruthy();
    expect(apiCall).toHaveBeenCalledWith("get", "/tasks", {
      query: { state: ["running"], limit: 1 },
      signal: expect.any(AbortSignal) as unknown,
    });
  });

  it("a non-ready engine's last values are shown as last known, not live", async () => {
    ready();
    wrap(<StatusBar />);
    const bar = screen.getByRole("contentinfo");
    await within(bar).findByText("2 running tasks");
    act(() => {
      useSystem.getState().setPressure({ state: "critical" });
    });
    expect(bar.hasAttribute("data-stale")).toBe(false);
    expect(within(bar).queryByText("Last known")).toBeNull();

    for (const status of [
      { kind: "restarting", attempt: 1, inMs: 1000 },
      { kind: "failed", error: null },
      { kind: "stopped" },
      { kind: "starting" },
    ] as const) {
      act(() => {
        useEngineStatus.getState().applyShellState(status);
      });
      expect(bar.getAttribute("data-stale")).toBe("true");
      expect(within(bar).getByText("Last known")).toBeTruthy();
      // Still visible for reference, but no live colour for a dead engine's pressure.
      expect(within(bar).getByText("Pressure: critical")).toBeTruthy();
      expect(
        bar
          .querySelector('[data-pressure="critical"]')
          ?.hasAttribute("data-live"),
      ).toBe(false);
    }

    act(() => {
      useEngineStatus.getState().applyShellState({ kind: "ready", port: 8 });
      useEngineStatus.getState().setStream("open");
    });
    expect(bar.hasAttribute("data-stale")).toBe(false);
    expect(
      bar
        .querySelector('[data-pressure="critical"]')
        ?.hasAttribute("data-live"),
    ).toBe(true);
  });

  it("after a reconnect, pressure follows the refetched status, not the dropped socket", async () => {
    const qc = new QueryClient();
    ready();
    act(() => {
      useEngineStatus.getState().setStream("open");
    });
    wrap(<StatusBar />, qc);
    const bar = screen.getByRole("contentinfo");
    await within(bar).findByText("Pressure: normal");
    act(() => {
      useSystem.getState().setPressure({ state: "elevated" });
    });
    const item = () => bar.querySelector("[data-pressure]");
    expect(item()?.getAttribute("data-pressure")).toBe("elevated");
    expect(item()?.hasAttribute("data-live")).toBe(true);

    // 1013: the socket drops (the stream clears its live values); pressure falls back to
    // the status fetched before, which is no longer live.
    act(() => {
      useEngineStatus.getState().setStream("closed");
      useSystem.getState().clearLive();
    });
    expect(item()?.getAttribute("data-pressure")).toBe("normal");
    expect(item()?.hasAttribute("data-live")).toBe(false);
    expect(item()?.getAttribute("data-stale")).toBe("true");

    // Reopened: the status refetch says normal, and that is live again.
    engineAnswers({
      "/system/status": {
        profile: { name: "balanced", override: false },
        pressure: { state: "normal" },
      },
    });
    await act(async () => {
      useEngineStatus.getState().setStream("open");
      await qc.invalidateQueries();
    });
    expect(item()?.getAttribute("data-pressure")).toBe("normal");
    expect(within(bar).getByText("Pressure: normal")).toBeTruthy();
    await waitFor(() => {
      expect(item()?.hasAttribute("data-live")).toBe(true);
    });
    expect(item()?.hasAttribute("data-stale")).toBe(false);
  });

  it("right after Ready, the previous engine's cached status is last known, not live", async () => {
    const qc = new QueryClient();
    qc.setQueryData(
      ["system", "status"],
      {
        profile: { name: "balanced", override: false },
        pressure: { state: "critical" },
      },
      { updatedAt: 1 },
    );
    ready();
    wrap(<StatusBar />, qc);
    const bar = screen.getByRole("contentinfo");
    const item = () => bar.querySelector("[data-pressure]");
    expect(item()?.getAttribute("data-pressure")).toBe("critical");
    expect(item()?.hasAttribute("data-live")).toBe(false);
    expect(item()?.getAttribute("data-stale")).toBe("true");
    await waitFor(() => {
      expect(item()?.getAttribute("data-pressure")).toBe("normal");
    });
    // Fetched before the event stream opened: shown, but not live.
    expect(item()?.hasAttribute("data-live")).toBe(false);
    expect(item()?.getAttribute("data-stale")).toBe("true");

    await act(async () => {
      useEngineStatus.getState().setStream("open");
      await qc.invalidateQueries();
    });
    await waitFor(() => {
      expect(item()?.hasAttribute("data-live")).toBe(true);
    });
  });

  it("asks the engine nothing until it is ready", () => {
    wrap(<StatusBar />);
    expect(apiCall).not.toHaveBeenCalled();
  });
});

describe("Layout during first-run onboarding", () => {
  it("fresh settings show onboarding instead of the rail screens", async () => {
    engineAnswers({
      "/settings": { network_mode: "offline", onboarded: false },
    });
    wrap(<Layout />);
    ready();
    expect(
      await screen.findByRole("heading", { level: 2, name: "Welcome" }),
    ).toBeTruthy();
    expect(
      document.querySelector('[aria-label="Dashboard"]:not(button)'),
    ).toBeNull();
    // The shell around it stays.
    expect(screen.getByRole("contentinfo", { name: "Status" })).toBeTruthy();
  });

  it("onboarded settings show the rail screens", async () => {
    engineAnswers({
      "/settings": { network_mode: "offline", onboarded: true },
    });
    wrap(<Layout />);
    ready();
    expect(
      await within(screen.getByRole("main")).findByLabelText("Dashboard"),
    ).toBeTruthy();
    expect(
      screen.queryByRole("heading", { level: 2, name: "Welcome" }),
    ).toBeNull();
  });
});

describe("Layout when settings cannot be read", () => {
  it("shows the engine's message and hint with Try again, not onboarding or the rail", async () => {
    const { EngineApiError } = await import("../engine/errors");
    let fail = true;
    apiCall.mockImplementation((_m, path) =>
      path === "/settings"
        ? fail
          ? Promise.reject(
              new EngineApiError(
                500,
                "engine.internal",
                "Settings are unreadable.",
                "Restart the engine.",
              ),
            )
          : Promise.resolve({ network_mode: "offline", onboarded: false })
        : Promise.resolve({
            items: [],
            total: 0,
            profile: { name: "balanced", override: false },
            pressure: { state: "normal" },
          }),
    );
    const user = userEvent.setup();
    wrap(<Layout />);
    ready();
    expect(await screen.findByText("Settings are unreadable.")).toBeTruthy();
    expect(screen.getByText("Restart the engine.")).toBeTruthy();
    expect(
      document.querySelector('[aria-label="Dashboard"]:not(button)'),
    ).toBeNull();
    fail = false;
    await user.click(screen.getByRole("button", { name: "Try again" }));
    expect(
      await screen.findByRole("heading", { level: 2, name: "Welcome" }),
    ).toBeTruthy();
  });
});

describe("Pressure banner", () => {
  const banner = () => screen.queryByText(/Memory is tight/);

  it("appears in the window while pressure is critical, and goes when it eases", async () => {
    ready();
    act(() => {
      useEngineStatus.getState().setStream("open");
    });
    wrap(<Layout />);
    await screen.findByText("Pressure: normal");
    expect(banner()).toBeNull();

    act(() => {
      useSystem.getState().setPressure({ state: "elevated" });
    });
    expect(banner()).toBeNull();

    act(() => {
      useSystem.getState().setPressure({ state: "critical" });
    });
    expect(banner()).not.toBeNull();
    expect(banner()?.closest('[role="status"]')).not.toBeNull();
    expect(banner()?.textContent).toBe(
      "Memory is tight. Background work is on hold until it eases.",
    );

    act(() => {
      useSystem.getState().setPressure({ state: "normal" });
    });
    expect(banner()).toBeNull();
  });

  it("does not show a critical pressure that is only last known", async () => {
    const qc = new QueryClient();
    qc.setQueryData(
      ["system", "status"],
      {
        profile: { name: "balanced", override: false },
        pressure: { state: "critical" },
      },
      { updatedAt: 1 },
    );
    ready();
    wrap(<Layout />, qc);
    await screen.findByText("Pressure: critical");
    expect(banner()).toBeNull();
  });
});
