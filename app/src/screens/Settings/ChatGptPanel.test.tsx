// @vitest-environment jsdom
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import {
  cleanup,
  fireEvent,
  render,
  screen,
  within,
} from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { useEngineStatus } from "../../state/engineStatus";
import { ChatGptPanel } from "./ChatGptPanel";

const apiCall = vi.hoisted(() =>
  vi.fn<(method: string, path: string) => Promise<unknown>>(),
);
vi.mock("../../engine/client", () => ({ api: apiCall }));

const OUT = {
  signed_in: false,
  signing_in: false,
  email: null,
  plan: null,
  expires_at_ms: null,
  error: null,
};

function mount() {
  useEngineStatus.getState().applyShellState({ kind: "ready", port: 7 });
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  return render(
    <QueryClientProvider client={client}>
      <ChatGptPanel />
    </QueryClientProvider>,
  );
}

afterEach(() => {
  cleanup();
  useEngineStatus.getState().reset();
  apiCall.mockReset();
});

describe("ChatGptPanel", () => {
  it("starts a sign-in and shows the address outside the desktop app", async () => {
    const calls: string[] = [];
    apiCall.mockImplementation((_m, path) => {
      calls.push(path);
      if (path === "/llm/chatgpt/status") return Promise.resolve(OUT);
      if (path === "/llm/chatgpt/login")
        return Promise.resolve({
          authorize_url: "https://auth.openai.com/oauth/authorize?x=1",
        });
      return Promise.resolve({});
    });
    mount();
    expect(await screen.findByText("Not signed in")).toBeTruthy();
    fireEvent.click(
      screen.getByRole("button", { name: "Sign in with ChatGPT" }),
    );
    expect(
      await screen.findByText(/https:\/\/auth\.openai\.com\/oauth\/authorize/),
    ).toBeTruthy();
    expect(calls).toContain("/llm/chatgpt/login");
  });

  it("shows the account and signs out after a confirmation", async () => {
    const calls: string[] = [];
    apiCall.mockImplementation((_m, path) => {
      calls.push(path);
      if (path === "/llm/chatgpt/status")
        return Promise.resolve({
          ...OUT,
          signed_in: true,
          email: "me@example.test",
          plan: "plus",
        });
      return Promise.resolve(undefined);
    });
    mount();
    expect(
      await screen.findByText("Signed in as me@example.test (plus)"),
    ).toBeTruthy();
    expect(
      screen.queryByRole("button", { name: "Sign in with ChatGPT" }),
    ).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Sign out" }));
    const dialog = await screen.findByRole("alertdialog");
    fireEvent.click(within(dialog).getByRole("button", { name: "Sign out" }));
    await vi.waitFor(() => {
      expect(calls).toContain("/llm/chatgpt/logout");
    });
  });

  it("says why a sign-in failed", async () => {
    apiCall.mockImplementation((_m, path) =>
      Promise.resolve(
        path === "/llm/chatgpt/status"
          ? { ...OUT, error: "No sign-in arrived within 5 minutes." }
          : {},
      ),
    );
    mount();
    expect(await screen.findByRole("alert")).toBeTruthy();
    expect(screen.getByText(/within 5 minutes/)).toBeTruthy();
  });
});
