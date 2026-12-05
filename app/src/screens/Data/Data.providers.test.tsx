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
import type { TaskRecord } from "../../engine/queries";
import { useDataTab } from "../../state/dataTab";
import { useEngineStatus } from "../../state/engineStatus";
import { useSystem } from "../../state/system";
import { useUi } from "../../state/ui";
import { Data } from "./index";
import {
  alpacaRow,
  binanceRow,
  newClient,
  renderWith,
  stubLayout,
  task,
} from "./testing";

const apiCall = vi.hoisted(() =>
  vi.fn<(method: string, path: string, opts?: unknown) => Promise<unknown>>(),
);
const tauri = vi.hoisted(() => ({
  desktop: true,
  invoke: vi.fn<(cmd: string, args?: unknown) => Promise<unknown>>(),
}));

vi.mock("../../engine/client", () => ({ api: apiCall }));
vi.mock("@tauri-apps/api/core", () => ({
  invoke: tauri.invoke,
  isTauri: () => tauri.desktop,
}));

// Obvious dummies: nothing here looks like a real Alpaca key.
const DUMMY_KEY_ID = "DUMMY-KEY-ID-0000";
const DUMMY_SECRET = "dummy-secret-for-tests";

interface Engine {
  keyPresent: boolean;
  testErrors: Record<string, EngineApiError | undefined>;
  /** Symbol-list fetches queued or running, as GET /tasks lists them. */
  refreshes: TaskRecord[];
  refreshError?: EngineApiError;
}
let engine: Engine;

type Call = [method: string, path: string, opts?: unknown];
const calls = (method: string, path: string) =>
  (apiCall.mock.calls as Call[]).filter(([m, p]) => m === method && p === path);
const invokes = (cmd: string) =>
  tauri.invoke.mock.calls.filter(([c]) => c === cmd);

function installEngine(extra: Partial<Engine> = {}) {
  engine = { keyPresent: false, testErrors: {}, refreshes: [], ...extra };
  apiCall.mockImplementation((method, path, raw) => {
    const opts = (raw ?? {}) as { path?: { provider_id?: string } };
    switch (`${method} ${path}`) {
      case "get /providers":
        return Promise.resolve([
          alpacaRow(
            engine.keyPresent ? { key_present: true, key_type: "paper" } : {},
          ),
          binanceRow(),
        ]);
      case "post /providers/{provider_id}/test": {
        const err = engine.testErrors[opts.path?.provider_id ?? ""];
        return err
          ? Promise.reject(err)
          : Promise.resolve({ ok: true, latency_ms: 142 });
      }
      case "post /symbols/refresh/{provider}": {
        if (engine.refreshError) return Promise.reject(engine.refreshError);
        const provider = (raw as { path: { provider: string } }).path.provider;
        const record = refreshTask(`r-${provider}`, provider, "queued");
        engine.refreshes.push(record);
        return Promise.resolve(record);
      }
      case "get /tasks":
        return Promise.resolve({
          items: engine.refreshes,
          total: engine.refreshes.length,
        });
      case "get /instruments":
        return Promise.resolve([]);
      case "get /settings":
        return Promise.resolve({ network_mode: "offline" });
      case "put /settings/network-mode":
        return Promise.resolve({ network_mode: "sync" });
      default:
        return Promise.reject(new Error(`unexpected ${method} ${path}`));
    }
  });
  tauri.invoke.mockImplementation((cmd) => {
    switch (cmd) {
      case "alpaca_key_status":
        return Promise.resolve(
          engine.keyPresent
            ? { present: true, key_type: "paper" }
            : { present: false, key_type: null },
        );
      case "set_alpaca_key":
        engine.keyPresent = true;
        return Promise.resolve({ present: true, key_type: "paper" });
      case "remove_alpaca_key":
        engine.keyPresent = false;
        return Promise.resolve({ present: false, key_type: null });
      default:
        return Promise.reject(new Error(`unexpected command ${cmd}`));
    }
  });
}

function refreshTask(
  id: string,
  provider: string,
  state: TaskRecord["state"],
): TaskRecord {
  return task(id, {
    type: "refresh_symbol_universe",
    params: { provider },
    state,
    priority: "maintenance",
    progress: 0,
  });
}

beforeAll(stubLayout);

beforeEach(() => {
  tauri.desktop = true;
  tauri.invoke.mockReset();
  apiCall.mockReset();
  useUi.getState().reset();
  useSystem.getState().reset();
  useDataTab.setState({ tab: "providers", preset: undefined });
  useEngineStatus.getState().reset();
  act(() => {
    useEngineStatus.getState().applyShellState({ kind: "ready", port: 7 });
  });
  installEngine();
});

afterEach(() => {
  cleanup();
});

function inputValue(el: HTMLElement): string {
  return (el as HTMLInputElement).value;
}

function isDisabled(el: HTMLElement): boolean {
  // A disabled fieldset disables its controls without setting their own property.
  return el.matches(":disabled");
}

function keyForm() {
  return screen.getByRole("form", { name: "Alpaca key" });
}

async function fillAndSave(user: ReturnType<typeof userEvent.setup>) {
  const form = keyForm();
  await user.type(within(form).getByLabelText("Key ID"), DUMMY_KEY_ID);
  await user.type(within(form).getByLabelText("Secret key"), DUMMY_SECRET);
  await user.click(within(form).getByRole("radio", { name: "Paper" }));
  await user.click(within(form).getByRole("button", { name: "Save key" }));
}

describe("Data screen tabs", () => {
  it("follows useDataTab and leaves slots for the tabs still to come", async () => {
    const user = userEvent.setup();
    renderWith(newClient(), <Data />);
    expect(
      screen
        .getByRole("tab", { name: "Providers" })
        .getAttribute("aria-selected"),
    ).toBe("true");
    await user.click(screen.getByRole("tab", { name: "Sync jobs" }));
    expect(useDataTab.getState().tab).toBe("sync");
    act(() => {
      useDataTab.getState().open("import", { instrumentId: 2 });
    });
    expect(
      screen.getByRole("tab", { name: "Import" }).getAttribute("aria-selected"),
    ).toBe("true");
    expect(screen.getByRole("heading", { name: "Choose a file" })).toBeTruthy();
    act(() => {
      useDataTab.getState().open("coverage");
    });
    expect(
      screen.getByRole("heading", { level: 2, name: "Coverage" }),
    ).toBeTruthy();
  });
});

describe("Providers tab", () => {
  it("shows each provider's key presence, capabilities, last error and rate", async () => {
    installEngine({ keyPresent: true });
    renderWith(newClient(), <Data />);
    const alpaca = await screen.findByRole("region", { name: "Alpaca" });
    expect(within(alpaca).getByText("Key saved, paper")).toBeTruthy();
    expect(within(alpaca).getByText("Consolidated (SIP)")).toBeTruthy();
    expect(within(alpaca).getByText("0 of 200")).toBeTruthy();
    const binance = screen.getByRole("region", { name: "Binance" });
    expect(within(binance).getByText("Single venue")).toBeTruthy();
    expect(
      within(binance).getByText("Binance asked Quantora to slow down."),
    ).toBeTruthy();
    expect(within(binance).getByText(/provider\.rate_limited/)).toBeTruthy();
    expect(within(binance).getByText("120 of 6,000")).toBeTruthy();
  });

  it("test connection offline shows OfflineBlocked; 409 shows hint", async () => {
    const user = userEvent.setup();
    installEngine({
      testErrors: {
        binance: new EngineApiError(
          409,
          "network.blocked",
          "Offline mode is on, so Quantora did not contact Binance.",
          "Switch to Sync mode to let Quantora fetch data.",
        ),
        alpaca: new EngineApiError(
          409,
          "provider.missing_credentials",
          "Quantora needs your Alpaca key before it can test the connection.",
          "Add your Alpaca key in Settings, then try again.",
        ),
      },
    });
    renderWith(newClient(), <Data />);
    const binance = await screen.findByRole("region", { name: "Binance" });
    await user.click(
      within(binance).getByRole("button", { name: "Test connection" }),
    );
    expect(
      await within(binance).findByRole("button", {
        name: "Switch to Sync mode",
      }),
    ).toBeTruthy();
    expect(
      within(binance).getByText(
        "Offline mode is on, so Quantora did not contact Binance.",
      ),
    ).toBeTruthy();

    const alpaca = screen.getByRole("region", { name: "Alpaca" });
    await user.click(
      within(alpaca).getByRole("button", { name: "Test connection" }),
    );
    expect(
      await within(alpaca).findByText(
        "Add your Alpaca key in Settings, then try again.",
      ),
    ).toBeTruthy();
    expect(
      within(alpaca).queryByRole("button", { name: "Switch to Sync mode" }),
    ).toBeNull();
    await user.click(
      within(alpaca).getByRole("button", { name: "Go to the key form" }),
    );
    expect(document.activeElement).toBe(keyForm());
  });

  it("a passing test shows the round trip", async () => {
    const user = userEvent.setup();
    renderWith(newClient(), <Data />);
    const binance = await screen.findByRole("region", { name: "Binance" });
    await user.click(
      within(binance).getByRole("button", { name: "Test connection" }),
    );
    expect(await within(binance).findByText("Connected, 142 ms")).toBeTruthy();
  });
});

describe("AlpacaKeyForm", () => {
  it("key form never stores the secret in state after save", async () => {
    const user = userEvent.setup();
    const qc = newClient();
    renderWith(qc, <Data />);
    await screen.findByRole("region", { name: "Alpaca" });
    await fillAndSave(user);

    await waitFor(() => {
      expect(invokes("set_alpaca_key")).toHaveLength(1);
    });
    expect(invokes("set_alpaca_key")[0]?.[1]).toEqual({
      keyId: DUMMY_KEY_ID,
      secret: DUMMY_SECRET,
      keyType: "paper",
    });
    // Both inputs are cleared at once.
    const form = keyForm();
    expect(inputValue(within(form).getByLabelText("Key ID"))).toBe("");
    expect(inputValue(within(form).getByLabelText("Secret key"))).toBe("");

    // Presence is re-read from the shell and the engine.
    await waitFor(() => {
      expect(invokes("alpaca_key_status").length).toBeGreaterThanOrEqual(2);
    });
    await waitFor(() => {
      expect(calls("get", "/providers").length).toBeGreaterThanOrEqual(2);
    });
    expect(
      await within(form).findByText("A paper key is saved in the Keychain"),
    ).toBeTruthy();

    // Nowhere in the stores, the query or mutation caches, or the page.
    const stores = JSON.stringify([
      useUi.getState(),
      useDataTab.getState(),
      useSystem.getState(),
      useEngineStatus.getState(),
    ]);
    const queries = JSON.stringify(
      qc
        .getQueryCache()
        .getAll()
        .map((q) => [q.queryKey, q.state.data, q.state.error]),
    );
    const mutations = JSON.stringify(
      qc
        .getMutationCache()
        .getAll()
        .map((m) => [m.state.variables, m.state.data, m.state.error]),
    );
    for (const snapshot of [stores, queries, mutations]) {
      expect(snapshot).not.toContain(DUMMY_SECRET);
      expect(snapshot).not.toContain(DUMMY_KEY_ID);
    }
    expect(document.body.innerHTML).not.toContain(DUMMY_SECRET);
  });

  it("failed save re-queries key status", async () => {
    const user = userEvent.setup();
    renderWith(newClient(), <Data />);
    await screen.findByRole("region", { name: "Alpaca" });
    await waitFor(() => {
      expect(invokes("alpaca_key_status")).toHaveLength(1);
    });
    // The shell rejects with a plain sentence, never the values.
    tauri.invoke.mockImplementation((cmd) =>
      cmd === "set_alpaca_key"
        ? // Tauri rejects with the command's error value: here, a string.
          // eslint-disable-next-line @typescript-eslint/prefer-promise-reject-errors
          Promise.reject("The key could not be saved in the Keychain.")
        : Promise.resolve({ present: false, key_type: null }),
    );
    await fillAndSave(user);
    const form = keyForm();
    expect(
      await within(form).findByText(
        "The key could not be saved in the Keychain.",
      ),
    ).toBeTruthy();
    expect(inputValue(within(form).getByLabelText("Key ID"))).toBe("");
    expect(inputValue(within(form).getByLabelText("Secret key"))).toBe("");
    await waitFor(() => {
      expect(invokes("alpaca_key_status").length).toBeGreaterThanOrEqual(2);
    });
    expect(document.body.innerHTML).not.toContain(DUMMY_SECRET);
  });

  it("asks for a key ID before calling the shell", async () => {
    const user = userEvent.setup();
    renderWith(newClient(), <Data />);
    const form = await screen.findByRole("form", { name: "Alpaca key" });
    await user.type(within(form).getByLabelText("Secret key"), DUMMY_SECRET);
    await user.click(within(form).getByRole("button", { name: "Save key" }));
    expect(await within(form).findByText("Enter the key ID.")).toBeTruthy();
    expect(invokes("set_alpaca_key")).toHaveLength(0);
    expect(inputValue(within(form).getByLabelText("Secret key"))).toBe("");
  });

  it("remove key asks first, then calls remove_alpaca_key", async () => {
    const user = userEvent.setup();
    installEngine({ keyPresent: true });
    renderWith(newClient(), <Data />);
    const form = await screen.findByRole("form", { name: "Alpaca key" });
    await user.click(
      await within(form).findByRole("button", { name: "Remove key" }),
    );
    const dialog = await screen.findByRole("alertdialog");
    expect(invokes("remove_alpaca_key")).toHaveLength(0);
    await user.click(
      within(dialog).getByRole("button", { name: "Remove the key" }),
    );
    await waitFor(() => {
      expect(invokes("remove_alpaca_key")).toHaveLength(1);
    });
    expect(await within(form).findByText("No key saved")).toBeTruthy();
  });

  it("a failed removal shows the shell's own words in the dialog", async () => {
    const user = userEvent.setup();
    installEngine({ keyPresent: true });
    const base = tauri.invoke.getMockImplementation();
    tauri.invoke.mockImplementation((cmd, args) =>
      cmd === "remove_alpaca_key"
        ? // Tauri rejects a failed command with the shell's plain string.
          // eslint-disable-next-line @typescript-eslint/prefer-promise-reject-errors
          Promise.reject("The Keychain refused to delete the key.")
        : (base?.(cmd, args) ?? Promise.resolve(undefined)),
    );
    renderWith(newClient(), <Data />);
    const form = await screen.findByRole("form", { name: "Alpaca key" });
    await user.click(
      await within(form).findByRole("button", { name: "Remove key" }),
    );
    const dialog = await screen.findByRole("alertdialog");
    await user.click(
      within(dialog).getByRole("button", { name: "Remove the key" }),
    );
    expect(
      await within(dialog).findByText(
        "The Keychain refused to delete the key.",
      ),
    ).toBeTruthy();
    expect(
      within(dialog).queryByText("The action did not complete."),
    ).toBeNull();
  });

  it("is disabled in the browser harness, with the reason", async () => {
    tauri.desktop = false;
    renderWith(newClient(), <Data />);
    const form = await screen.findByRole("form", { name: "Alpaca key" });
    expect(
      within(form).getByText("Keys are saved by the desktop app"),
    ).toBeTruthy();
    expect(isDisabled(within(form).getByLabelText("Key ID"))).toBe(true);
    expect(isDisabled(within(form).getByLabelText("Secret key"))).toBe(true);
    expect(
      isDisabled(within(form).getByRole("button", { name: "Save key" })),
    ).toBe(true);
    expect(invokes("alpaca_key_status")).toHaveLength(0);
  });
});

describe("Symbol lists", () => {
  it("Fetch queues the provider's symbol list and shows it in progress", async () => {
    const user = userEvent.setup();
    installEngine({ keyPresent: true });
    renderWith(newClient(), <Data />);
    const alpaca = await screen.findByRole("region", { name: "Alpaca" });
    expect(within(alpaca).getByText("Not fetched yet")).toBeTruthy();
    await user.click(
      within(alpaca).getByRole("button", { name: "Fetch symbol list" }),
    );
    expect(calls("post", "/symbols/refresh/{provider}")).toEqual([
      ["post", "/symbols/refresh/{provider}", { path: { provider: "alpaca" } }],
    ]);
    expect(
      await within(alpaca).findByText("Fetching the symbol list"),
    ).toBeTruthy();
    await waitFor(() => {
      expect(
        isDisabled(
          within(alpaca).getByRole("button", { name: "Fetch symbol list" }),
        ),
      ).toBe(true);
    });
  });

  it("a fetched list offers Refresh", async () => {
    renderWith(newClient(), <Data />);
    const binance = await screen.findByRole("region", { name: "Binance" });
    expect(
      within(binance).getByRole("button", { name: "Refresh symbol list" }),
    ).toBeTruthy();
  });

  it("a fetch the engine started on its own shows as in progress", async () => {
    installEngine({
      refreshes: [refreshTask("auto", "binance", "running")],
    });
    renderWith(newClient(), <Data />);
    const binance = await screen.findByRole("region", { name: "Binance" });
    expect(
      await within(binance).findByText("Fetching the symbol list"),
    ).toBeTruthy();
    expect(
      isDisabled(
        within(binance).getByRole("button", { name: "Refresh symbol list" }),
      ),
    ).toBe(true);
  });

  it("Alpaca without a key can't fetch and says why", async () => {
    renderWith(newClient(), <Data />);
    const alpaca = await screen.findByRole("region", { name: "Alpaca" });
    expect(
      isDisabled(
        within(alpaca).getByRole("button", { name: "Fetch symbol list" }),
      ),
    ).toBe(true);
    expect(
      within(alpaca).getByText("Save your Alpaca key to fetch its symbols."),
    ).toBeTruthy();
  });

  it("offline, Fetch offers to switch to Sync", async () => {
    const user = userEvent.setup();
    installEngine({
      refreshError: new EngineApiError(
        409,
        "network.blocked",
        "Quantora is offline, so the symbol list wasn't fetched.",
        "Switch the network mode to Sync in Settings to fetch data.",
      ),
    });
    renderWith(newClient(), <Data />);
    const binance = await screen.findByRole("region", { name: "Binance" });
    await user.click(
      within(binance).getByRole("button", { name: "Refresh symbol list" }),
    );
    expect(
      await within(binance).findByRole("button", {
        name: "Switch to Sync mode",
      }),
    ).toBeTruthy();
  });
});
