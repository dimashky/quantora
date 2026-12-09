// @vitest-environment jsdom
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import type { Settings } from "../../shared/settings";
import { useEngineStatus } from "../../state/engineStatus";
import { AiSection } from "./AiSection";

const apiCall = vi.hoisted(() =>
  vi.fn<(method: string, path: string) => Promise<unknown>>(),
);
vi.mock("../../engine/client", () => ({ api: apiCall }));

afterEach(() => {
  cleanup();
  useEngineStatus.getState().reset();
  apiCall.mockReset();
});

function mount() {
  useEngineStatus.getState().applyShellState({ kind: "ready", port: 7 });
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  return render(
    <QueryClientProvider client={client}>
      <AiSection data={{ llm_backend: "chatgpt" } as Settings} />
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
