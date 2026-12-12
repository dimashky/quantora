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

import { EngineApiError } from "../../engine/errors";
import type { components } from "../../engine/schema";
import { saveColor } from "../../shared/appearance";
import { useEngineStatus } from "../../state/engineStatus";
import { newClient, renderWith, task } from "../Data/testing";
import { Settings } from "./index";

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
let running: ReturnType<typeof task>[];
let failWith: EngineApiError | null;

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
  window.matchMedia = (query: string) =>
    ({ matches: false, media: query }) as MediaQueryList;
});

beforeEach(() => {
  useEngineStatus.setState({ status: { kind: "ready" } } as never);
  document.documentElement.dataset.theme = "dark";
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
  failWith = null;
  apiCall.mockReset();
  apiCall.mockImplementation((method, path, raw) => {
    const o = (raw ?? {}) as { body?: Record<string, unknown> };
    if (method === "get" && path === "/settings")
      return Promise.resolve({ ...current });
    if (method === "get" && path === "/tasks")
      return Promise.resolve({ items: running, total: running.length });
    if (method === "get" && path === "/providers") return Promise.resolve([]);
    if (method === "get" && path === "/system/status")
      return Promise.resolve({
        profile: profileStatus("economy", false),
        resources: { used_mb: 0, active: [] },
        pressure: {},
        metrics: null,
      });
    if (method === "get" && path === "/system/hardware")
      return Promise.resolve({ suggested_profile: "economy" });
    if (method === "put" && path === "/settings") {
      if (failWith) return Promise.reject(failWith);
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
  saveColor("accent", "default");
  saveColor("rise", "default");
});

function show() {
  return renderWith(newClient(), <Settings />);
}

describe("Settings", () => {
  it("remembers independent preset and custom colours and can restore the defaults", async () => {
    const user = userEvent.setup();
    const { unmount } = show();
    const accent = await screen.findByLabelText("Accent colour");
    const rise = screen.getByLabelText("Upward move colour");
    const root = document.documentElement;

    await user.selectOptions(accent, "violet");
    expect(root.dataset.accentColor).toBe("#ad85ed");
    await user.selectOptions(rise, "custom");
    const hex = screen.getByRole("textbox", {
      name: "Upward move colour hex code",
    });
    await user.clear(hex);
    await user.type(hex, "wrong");
    await user.click(screen.getByRole("button", { name: /^Apply$/ }));
    expect(
      screen.getByText("Enter a hex colour such as #5795ee."),
    ).toBeTruthy();
    expect(root.dataset.riseColor).toBeUndefined();

    await user.clear(hex);
    await user.type(hex, "#38D{Enter}");
    expect(root.dataset.riseColor).toBe("#3388dd");
    expect(root.dataset.accentColor).toBe("#ad85ed");
    unmount();

    show();
    const restoredAccent =
      await screen.findByLabelText<HTMLSelectElement>("Accent colour");
    const restoredRise =
      screen.getByLabelText<HTMLSelectElement>("Upward move colour");
    expect(restoredAccent.value).toBe("violet");
    expect(restoredRise.value).toBe("custom");
    await user.selectOptions(restoredRise, "default");
    expect(root.dataset.riseColor).toBeUndefined();
    expect(root.dataset.accentColor).toBe("#ad85ed");
  });

  it("theme change applies immediately and persists", async () => {
    const user = userEvent.setup();
    show();
    const group = await screen.findByRole("radiogroup", { name: "Theme" });
    await user.click(within(group).getByRole("radio", { name: "Daylight" }));
    expect(document.documentElement.dataset.theme).toBe("daylight");
    await waitFor(() => {
      expect(calls("put", "/settings")[0]?.[2]?.body).toEqual({
        theme: "daylight",
      });
    });
    await waitFor(() => {
      expect(
        within(group)
          .getByRole("radio", { name: "Daylight" })
          .getAttribute("aria-checked"),
      ).toBe("true");
    });
  });

  it("two quick appearance changes both end up applied and sent", async () => {
    const user = userEvent.setup();
    show();
    const theme = await screen.findByRole("radiogroup", { name: "Theme" });
    const colours = screen.getByRole("radiogroup", {
      name: "Up and down colours",
    });
    await user.click(within(theme).getByRole("radio", { name: "Daylight" }));
    await user.click(
      within(colours).getByRole("radio", { name: "Colour-blind safe" }),
    );
    await waitFor(() => {
      expect(calls("put", "/settings")).toHaveLength(2);
    });
    expect(document.documentElement.dataset.theme).toBe("daylight");
    expect(document.documentElement.dataset.updown).toBe("cb");
    expect(calls("put", "/settings").map((c) => c[2]?.body)).toEqual([
      { theme: "daylight" },
      { updown: "colorblind" },
    ]);
  });

  it("puts the engine's message and hint inline when a save fails, and reverts the theme", async () => {
    failWith = new EngineApiError(
      422,
      "settings.invalid",
      "That setting was refused.",
      "Pick another value.",
    );
    const user = userEvent.setup();
    show();
    const group = await screen.findByRole("radiogroup", { name: "Theme" });
    await user.click(within(group).getByRole("radio", { name: "Daylight" }));
    expect(await screen.findByText("That setting was refused.")).toBeTruthy();
    expect(screen.getByText("Pick another value.")).toBeTruthy();
    expect(document.documentElement.dataset.theme).toBe("dark");
  });

  it("going offline with running tasks asks first", async () => {
    running = [task("t1", { state: "running" })];
    const user = userEvent.setup();
    show();
    const group = await screen.findByRole("radiogroup", { name: "Network" });
    await user.click(within(group).getByRole("radio", { name: /Offline/ }));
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

  it("going offline with no tasks running does not ask", async () => {
    const user = userEvent.setup();
    show();
    const group = await screen.findByRole("radiogroup", { name: "Network" });
    await user.click(within(group).getByRole("radio", { name: /Offline/ }));
    await waitFor(() => {
      expect(calls("put", "/settings/network-mode")).toHaveLength(1);
    });
    expect(screen.queryByRole("alertdialog")).toBeNull();
  });

  it("retention outside 7-365 is refused before sending", async () => {
    const user = userEvent.setup();
    show();
    const input = await screen.findByLabelText("Keep the audit log for (days)");
    await user.clear(input);
    await user.type(input, "5");
    await user.click(screen.getByRole("button", { name: "Save retention" }));
    expect(
      await screen.findByText("Enter a whole number of days from 7 to 365."),
    ).toBeTruthy();
    expect(calls("put", "/settings")).toHaveLength(0);

    await user.clear(input);
    await user.type(input, "90");
    await user.click(screen.getByRole("button", { name: "Save retention" }));
    await waitFor(() => {
      expect(calls("put", "/settings")[0]?.[2]?.body).toEqual({
        audit_retention_days: 90,
      });
    });
  });

  it("profile override calls PUT /settings/profile", async () => {
    const user = userEvent.setup();
    show();
    await user.click(
      await screen.findByRole("button", { name: "Profile: Economy" }),
    );
    await user.click(
      await screen.findByRole("menuitemradio", { name: "Performance" }),
    );
    await waitFor(() => {
      expect(calls("put", "/settings/profile")[0]?.[2]?.body).toEqual({
        profile: "performance",
      });
    });
  });

  it("saves the display timezone, timeframe and sessions", async () => {
    const user = userEvent.setup();
    show();
    const tz = await screen.findByRole("radiogroup", {
      name: "Display time zone",
    });
    await user.click(within(tz).getByRole("radio", { name: "UTC" }));
    await waitFor(() => {
      expect(calls("put", "/settings")[0]?.[2]?.body).toEqual({
        display_tz: "utc",
      });
    });
    const sessions = screen.getByRole("radiogroup", { name: "Sessions" });
    await user.click(within(sessions).getByRole("radio", { name: "Extended" }));
    await waitFor(() => {
      expect(calls("put", "/settings")[1]?.[2]?.body).toEqual({
        sessions: "all",
      });
    });
    await user.selectOptions(screen.getByLabelText("Default timeframe"), "1h");
    await waitFor(() => {
      expect(calls("put", "/settings")[2]?.[2]?.body).toEqual({
        default_tf: "1h",
      });
    });
  });

  it("choice groups are one tab stop; arrows, Home and End move and select", async () => {
    const user = userEvent.setup();
    show();
    const tz = await screen.findByRole("radiogroup", {
      name: "Display time zone",
    });
    const radio = (name: string) => within(tz).getByRole("radio", { name });
    expect(radio("Exchange time").tabIndex).toBe(0);
    expect(radio("Local").tabIndex).toBe(-1);
    expect(radio("UTC").tabIndex).toBe(-1);
    radio("Exchange time").focus();
    await user.keyboard("{ArrowRight}");
    expect(document.activeElement).toBe(radio("Local"));
    await waitFor(() => {
      expect(calls("put", "/settings").at(-1)?.[2]?.body).toEqual({
        display_tz: "local",
      });
    });
    await user.keyboard("{End}");
    expect(document.activeElement).toBe(radio("UTC"));
    await user.keyboard("{ArrowDown}");
    expect(document.activeElement).toBe(radio("Exchange time"));
    await user.keyboard("{ArrowUp}");
    expect(document.activeElement).toBe(radio("UTC"));
    await user.keyboard("{Home}");
    expect(document.activeElement).toBe(radio("Exchange time"));
    await waitFor(() => {
      expect(calls("put", "/settings").at(-1)?.[2]?.body).toEqual({
        display_tz: "exchange",
      });
    });
  });
});
