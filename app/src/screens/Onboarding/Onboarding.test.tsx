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

import type { components } from "../../engine/schema";
import { useDataTab } from "../../state/dataTab";
import { useEngineStatus } from "../../state/engineStatus";
import { useUi } from "../../state/ui";
import { newClient, renderWith, stubLayout } from "../Data/testing";
import { Onboarding } from "./index";

type SettingsT = components["schemas"]["Settings"];

const apiCall = vi.hoisted(() =>
  vi.fn<(method: string, path: string, opts?: unknown) => Promise<unknown>>(),
);
vi.mock("../../engine/client", () => ({ api: apiCall }));
vi.mock("@tauri-apps/api/core", () => ({
  invoke: vi.fn(() => Promise.resolve({ present: false, key_type: null })),
  isTauri: () => false,
}));

type Call = [method: string, path: string, opts?: { body?: unknown }];
const calls = (method: string, path: string) =>
  (apiCall.mock.calls as Call[]).filter(([m, p]) => m === method && p === path);

let current: SettingsT;

const HITS = [
  {
    provider: "binance",
    provider_symbol: "BTCUSDT",
    symbol: "BTCUSDT",
    name: "Bitcoin",
    asset_class: "crypto",
    instrument_id: null,
  },
  {
    provider: "binance",
    provider_symbol: "ETHUSDT",
    symbol: "ETHUSDT",
    name: "Ether",
    asset_class: "crypto",
    instrument_id: 7,
  },
];

function profileStatus(name: string, override: boolean) {
  return {
    name,
    override,
    engine_budget_mb: 1024,
    duckdb_memory_mb: 512,
    duckdb_threads: 2,
    batch_rows: 50000,
    bg_concurrency: 1,
    headroom_mb: 2048,
  };
}

beforeAll(() => {
  stubLayout();
  window.matchMedia = (query: string) =>
    ({ matches: false, media: query }) as MediaQueryList;
});

beforeEach(() => {
  useEngineStatus.setState({ status: { kind: "ready" } } as never);
  useUi.getState().reset();
  useDataTab.setState({ tab: "providers", preset: undefined });
  current = {
    audit_retention_days: 180,
    default_tf: "1D",
    display_tz: "exchange",
    network_mode: "offline",
    onboarded: false,
    profile_override: null,
    refresh_on_launch: false,
    llm_backend: "api_key",
    llm_confirm_each_run: true,
    llm_max_input_chars: 60000,
    sessions: "regular",
    theme: "dark",
    updown: "standard",
  };
  apiCall.mockReset();
  apiCall.mockImplementation((method, path, raw) => {
    const o = (raw ?? {}) as {
      body?: Record<string, unknown>;
      query?: Record<string, unknown>;
    };
    if (method === "get" && path === "/settings")
      return Promise.resolve({ ...current });
    if (method === "get" && path === "/providers") return Promise.resolve([]);
    if (method === "get" && path === "/tasks")
      return Promise.resolve({ items: [], total: 0 });
    if (method === "get" && path === "/system/status")
      return Promise.resolve({
        profile: profileStatus("economy", false),
        resources: { used_mb: 0, active: [] },
        pressure: {},
        metrics: null,
      });
    if (method === "get" && path === "/system/hardware")
      return Promise.resolve({
        arm64: true,
        chip: "Apple M2",
        disk_free_bytes: 1e11,
        e_cores: 4,
        gpu_cores: 10,
        macos: "15.1",
        memsize_bytes: 16 * 1024 ** 3,
        p_cores: 4,
        suggested_profile: "economy",
      });
    if (method === "get" && path === "/instruments/search")
      return Promise.resolve(HITS);
    if (method === "post" && path === "/instruments")
      return Promise.resolve({ id: 42 });
    if (method === "post" && path === "/sync")
      return Promise.resolve({ task_ids: ["t1"], skipped: [] });
    if (method === "put" && path === "/settings") {
      current = { ...current, ...o.body };
      return Promise.resolve({ ...current });
    }
    if (method === "put" && path === "/settings/network-mode") {
      current = { ...current, network_mode: o.body?.mode } as SettingsT;
      return Promise.resolve({ ...current });
    }
    if (method === "put" && path === "/settings/profile")
      return Promise.resolve(profileStatus("performance", true));
    return Promise.resolve({});
  });
});

afterEach(() => {
  cleanup();
});

function show() {
  return renderWith(newClient(), <Onboarding />);
}

const next = (user: ReturnType<typeof userEvent.setup>) =>
  user.click(screen.getByRole("button", { name: /^(Next|Skip for now)$/ }));

async function toStep(user: ReturnType<typeof userEvent.setup>, n: number) {
  show();
  await screen.findByRole("heading", { level: 2, name: "Welcome" });
  for (let i = 1; i < n; i++) await next(user);
}

describe("Onboarding", () => {
  it("starts on the welcome step and explains the three modes", async () => {
    show();
    const heading = await screen.findByRole("heading", {
      level: 2,
      name: "Welcome",
    });
    expect(document.activeElement).toBe(heading);
    expect(screen.getByText("Offline")).toBeTruthy();
    expect(screen.getByText("Sync")).toBeTruthy();
    expect(screen.getByText("Hybrid")).toBeTruthy();
    expect(
      screen.getByRole<HTMLButtonElement>("button", { name: "Back" }).disabled,
    ).toBe(true);
  });

  it("defaults to Offline", async () => {
    const user = userEvent.setup();
    await toStep(user, 2);
    const group = await screen.findByRole("radiogroup", {
      name: "Network mode",
    });
    expect(
      within(group).getByRole<HTMLInputElement>("radio", { name: /Offline/ })
        .checked,
    ).toBe(true);
    expect(calls("put", "/settings/network-mode")).toHaveLength(0);
  });

  it("choosing Sync switches the engine's network mode", async () => {
    const user = userEvent.setup();
    await toStep(user, 2);
    const group = await screen.findByRole("radiogroup", {
      name: "Network mode",
    });
    await user.click(within(group).getByRole("radio", { name: /Sync/ }));
    await waitFor(() => {
      expect(calls("put", "/settings/network-mode")[0]?.[2]?.body).toEqual({
        mode: "sync",
      });
    });
    await waitFor(() => {
      expect(
        within(group).getByRole<HTMLInputElement>("radio", { name: /Sync/ })
          .checked,
      ).toBe(true);
    });
  });

  it("the key step can be skipped and shows the form disabled in the browser", async () => {
    const user = userEvent.setup();
    await toStep(user, 3);
    const heading = await screen.findByRole("heading", {
      level: 2,
      name: "Alpaca key",
    });
    expect(document.activeElement).toBe(heading);
    expect(
      screen.getByRole<HTMLButtonElement>("button", { name: "Skip for now" })
        .disabled,
    ).toBe(false);
    await user.click(screen.getByRole("button", { name: "Skip for now" }));
    expect(
      await screen.findByRole("heading", { level: 2, name: "Profile" }),
    ).toBeTruthy();
  });

  it("the profile step shows the hardware its suggestion is based on", async () => {
    const user = userEvent.setup();
    await toStep(user, 4);
    expect(await screen.findByText(/Apple M2/)).toBeTruthy();
    expect(screen.getByText(/16 GB/)).toBeTruthy();
    expect(screen.getByText(/Suggested for this Mac: Economy/)).toBeTruthy();
    expect(screen.getByRole("button", { name: /^Profile:/ })).toBeTruthy();
  });

  it("skip key and finish sets onboarded", async () => {
    const user = userEvent.setup();
    await toStep(user, 3);
    await user.click(screen.getByRole("button", { name: "Skip for now" }));
    await next(user); // profile -> first symbol
    expect(
      await screen.findByRole("heading", { level: 2, name: "First symbol" }),
    ).toBeTruthy();
    await user.click(screen.getByRole("button", { name: "Finish" }));
    await waitFor(() => {
      expect(calls("put", "/settings")[0]?.[2]?.body).toEqual({
        onboarded: true,
      });
    });
    await waitFor(() => {
      expect(useUi.getState().screen).toBe("dashboard");
    });
  });

  it("offline path offers import and opens it after finishing", async () => {
    const user = userEvent.setup();
    await toStep(user, 5);
    const button = await screen.findByRole("button", { name: "Import a file" });
    expect(screen.queryByRole("combobox")).toBeNull();
    await user.click(button);
    expect(button.getAttribute("aria-pressed")).toBe("true");
    await user.click(screen.getByRole("button", { name: "Finish" }));
    await waitFor(() => {
      expect(useUi.getState().screen).toBe("data");
    });
    expect(useDataTab.getState().tab).toBe("import");
  });

  it("sync path adds a symbol, can sync 1D and opens Asset on it", async () => {
    current.network_mode = "sync";
    const user = userEvent.setup();
    await toStep(user, 5);
    const box = await screen.findByRole("combobox", { name: "Search symbols" });
    await user.type(box, "btc");
    const option = await screen.findByRole("option", { name: /BTCUSDT/ });
    await user.click(option);
    await waitFor(() => {
      expect(calls("post", "/instruments")[0]?.[2]?.body).toEqual({
        provider: "binance",
        provider_symbol: "BTCUSDT",
      });
    });
    await user.click(
      await screen.findByRole("button", { name: "Sync 1D now" }),
    );
    await waitFor(() => {
      expect(calls("post", "/sync")[0]?.[2]?.body).toEqual({
        instrument_ids: [42],
        timeframes: ["1D"],
      });
    });
    await user.click(screen.getByRole("button", { name: "Finish" }));
    await waitFor(() => {
      expect(useUi.getState().screen).toBe("asset");
    });
    expect(useUi.getState().assetInstrumentId).toBe(42);
  });

  it("a failed finish shows the engine's message and hint", async () => {
    const { EngineApiError } = await import("../../engine/errors");
    const user = userEvent.setup();
    await toStep(user, 5);
    const base = apiCall.getMockImplementation();
    apiCall.mockImplementation((method, path, raw) =>
      method === "put" && path === "/settings"
        ? Promise.reject(
            new EngineApiError(
              500,
              "engine.internal",
              "Could not save.",
              "Check the disk.",
            ),
          )
        : (base?.(method, path, raw) ?? Promise.resolve({})),
    );
    await user.click(await screen.findByRole("button", { name: "Finish" }));
    expect(await screen.findByText("Could not save.")).toBeTruthy();
    expect(screen.getByText("Check the disk.")).toBeTruthy();
    expect(useUi.getState().screen).toBe("dashboard");
  });

  it("Back returns to the earlier step; Esc does nothing", async () => {
    const user = userEvent.setup();
    await toStep(user, 2);
    await user.keyboard("{Escape}");
    expect(
      screen.getByRole("heading", { level: 2, name: "Network mode" }),
    ).toBeTruthy();
    await user.click(screen.getByRole("button", { name: "Back" }));
    const welcome = await screen.findByRole("heading", {
      level: 2,
      name: "Welcome",
    });
    await waitFor(() => {
      expect(document.activeElement).toBe(welcome);
    });
  });

  it("every step operable by keyboard", async () => {
    const user = userEvent.setup();
    show();
    await screen.findByRole("heading", { level: 2, name: "Welcome" });
    const press = async (name: string) => {
      const target = screen.getByRole("button", { name });
      for (let i = 0; i < 30 && document.activeElement !== target; i++)
        await user.tab();
      expect(document.activeElement).toBe(target);
      await user.keyboard("{Enter}");
    };
    await press("Next");
    // Mode: arrow keys move the choice.
    const group = await screen.findByRole("radiogroup", {
      name: "Network mode",
    });
    within(group)
      .getByRole("radio", { name: /Offline/ })
      .focus();
    await user.keyboard("{ArrowDown}");
    await waitFor(() => {
      expect(
        within(group).getByRole<HTMLInputElement>("radio", { name: /Sync/ })
          .checked,
      ).toBe(true);
    });
    await press("Next");
    await press("Skip for now");
    await screen.findByRole("heading", { level: 2, name: "Profile" });
    await press("Next");
    await screen.findByRole("heading", { level: 2, name: "First symbol" });
    const box = await screen.findByRole("combobox", { name: "Search symbols" });
    await user.type(box, "eth");
    await screen.findByRole("option", { name: /ETHUSDT/ });
    await user.keyboard("{ArrowDown}{Enter}");
    await waitFor(() => {
      expect(screen.getByRole("status").textContent).toMatch(/ETHUSDT/);
    });
    await press("Finish");
    await waitFor(() => {
      expect(useUi.getState().screen).toBe("asset");
    });
    expect(useUi.getState().assetInstrumentId).toBe(7);
  });
});
