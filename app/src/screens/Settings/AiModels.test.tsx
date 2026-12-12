// @vitest-environment jsdom
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import {
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import type { Settings } from "../../shared/settings";
import { useEngineStatus } from "../../state/engineStatus";
import { AiSection } from "./AiSection";

const apiCall = vi.hoisted(() =>
  vi.fn<
    (
      method: string,
      path: string,
      opts?: { body?: unknown },
    ) => Promise<unknown>
  >(),
);
vi.mock("../../engine/client", () => ({ api: apiCall }));

afterEach(() => {
  cleanup();
  useEngineStatus.getState().reset();
  apiCall.mockReset();
});

function mount(data: Partial<Settings> = {}) {
  useEngineStatus.getState().applyShellState({ kind: "ready", port: 7 });
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  return render(
    <QueryClientProvider client={client}>
      <AiSection data={{ llm_backend: "chatgpt", ...data } as Settings} />
    </QueryClientProvider>,
  );
}

describe("Fetch models from ChatGPT", () => {
  it("puts the fetched ids in the model lists", async () => {
    apiCall.mockImplementation((_m, path) =>
      Promise.resolve(
        path === "/llm/chatgpt/models"
          ? { models: ["gpt-live-1", "gpt-live-2"] }
          : {},
      ),
    );
    mount();
    fireEvent.click(
      screen.getByRole("button", { name: "Fetch models from ChatGPT" }),
    );
    expect(await screen.findByText("2 models found.")).toBeTruthy();
    expect(screen.getAllByRole("option", { name: "gpt-live-1" }).length).toBe(
      2,
    );
  });

  it("shows the engine's message when the list cannot be fetched", async () => {
    apiCall.mockImplementation((_m, path) =>
      path === "/llm/chatgpt/models"
        ? Promise.reject(
            new Error("The list of ChatGPT models could not be fetched."),
          )
        : Promise.resolve({}),
    );
    mount();
    fireEvent.click(
      screen.getByRole("button", { name: "Fetch models from ChatGPT" }),
    );
    expect(await screen.findByText(/could not be fetched/)).toBeTruthy();
  });
});

describe("AI settings writes", () => {
  it("keeps both spending edits when a save is still in flight", async () => {
    let finishFirst: (next: unknown) => void = () => undefined;
    const firstResponse = new Promise((resolve) => {
      finishFirst = resolve;
    });
    const writes: unknown[] = [];
    apiCall.mockImplementation((method, path, opts) => {
      if (method !== "put" || path !== "/settings") return Promise.resolve({});
      writes.push(opts?.body);
      return writes.length === 1 ? firstResponse : Promise.resolve(opts?.body);
    });
    mount();
    const monthly = screen.getByRole("spinbutton", { name: "Cap per month" });
    const daily = screen.getByRole("spinbutton", { name: "Cap per day" });
    fireEvent.blur(monthly, { target: { value: "30" } });
    fireEvent.blur(daily, { target: { value: "3" } });
    await waitFor(() => {
      expect(writes).toHaveLength(1);
    });
    finishFirst(writes[0]);
    await waitFor(() => {
      expect(writes).toHaveLength(2);
    });
    expect(writes[1]).toMatchObject({ budget: { month_usd: 30, day_usd: 3 } });
  });

  it("previews the cost and waits for confirmation before sending a connection test", async () => {
    apiCall.mockImplementation((_method, path, opts) =>
      Promise.resolve(
        path === "/llm/test"
          ? {
              ...(opts?.body as { confirm: boolean }),
              model: "example-model",
              estimated_cost_usd_micros: 25,
            }
          : {},
      ),
    );
    mount({ network_mode: "hybrid" });
    fireEvent.click(screen.getByRole("button", { name: "Test connection" }));
    const dialog = await screen.findByRole("alertdialog", {
      name: "Test the AI connection?",
    });
    expect(dialog.textContent).toContain("$0.000025");
    expect(
      apiCall.mock.calls.filter(([, path]) => path === "/llm/test"),
    ).toHaveLength(1);
    fireEvent.click(
      within(dialog).getByRole("button", { name: "Send test request" }),
    );
    expect(
      await screen.findByText("Connection verified with example-model."),
    ).toBeTruthy();
    expect(apiCall).toHaveBeenCalledWith("post", "/llm/test", {
      body: { confirm: true },
    });
  });

  it("rejects an empty cap instead of silently saving zero", async () => {
    apiCall.mockResolvedValue({});
    mount();
    const daily = screen.getByRole<HTMLInputElement>("spinbutton", {
      name: "Cap per day",
    });
    fireEvent.blur(daily, { target: { value: "" } });
    expect(await screen.findByText(/Daily spending cap/)).toBeTruthy();
    expect(daily.value).toBe("");
    expect(apiCall.mock.calls.some(([method]) => method === "put")).toBe(false);
  });
});
