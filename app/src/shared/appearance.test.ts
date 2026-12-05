// @vitest-environment jsdom
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, cleanup, renderHook, waitFor } from "@testing-library/react";
import { createElement, type ReactNode } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { useEngineStatus } from "../state/engineStatus";
import { queryKeys } from "../engine/queries";

const apiCall = vi.hoisted(() =>
  vi.fn<(method: string, path: string, opts?: unknown) => Promise<unknown>>(),
);
vi.mock("../engine/client", () => ({ api: apiCall }));

import { THEME_KEY, UPDOWN_KEY, useAppearance } from "./appearance";
import { useUpdateSettings } from "./settings";

const root = document.documentElement;

function settings(theme: string, updown: string) {
  return { theme, updown, network_mode: "offline" };
}

function mockMatchMedia(light: boolean) {
  vi.stubGlobal(
    "matchMedia",
    vi.fn((query: string) => ({
      matches: light && query.includes("light"),
      media: query,
      addEventListener: () => undefined,
      removeEventListener: () => undefined,
    })),
  );
}

function wrapperFor(client: QueryClient) {
  return ({ children }: { children: ReactNode }) =>
    createElement(QueryClientProvider, { client }, children);
}

let client: QueryClient;

beforeEach(() => {
  localStorage.clear();
  root.removeAttribute("data-theme");
  root.removeAttribute("data-updown");
  apiCall.mockReset();
  client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  useEngineStatus.getState().reset();
  mockMatchMedia(false);
});

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  vi.resetModules();
});

describe("theme boot", () => {
  it("stored daylight theme applies before first render", async () => {
    localStorage.setItem(THEME_KEY, "daylight");
    localStorage.setItem(UPDOWN_KEY, "cb");
    await import("./themeBoot");
    expect(root.dataset.theme).toBe("daylight");
    expect(root.dataset.updown).toBe("cb");
  });
});

describe("useAppearance", () => {
  it("falls back to prefers-color-scheme before settings load", () => {
    mockMatchMedia(true);
    // Settings never load: the engine is not ready, so the query stays disabled.
    renderHook(
      () => {
        useAppearance();
      },
      { wrapper: wrapperFor(client) },
    );
    expect(root.dataset.theme).toBe("daylight");
    expect(root.dataset.updown).toBeUndefined();
  });

  it("prefers the stored theme to the system's before settings load", () => {
    mockMatchMedia(true);
    localStorage.setItem(THEME_KEY, "dark");
    renderHook(
      () => {
        useAppearance();
      },
      { wrapper: wrapperFor(client) },
    );
    expect(root.dataset.theme).toBe("dark");
  });

  it("follows settings.theme and updown without reload", async () => {
    useEngineStatus.getState().applyShellState({ kind: "ready", port: 1 });
    apiCall.mockResolvedValue(settings("dark", "standard"));
    renderHook(
      () => {
        useAppearance();
      },
      { wrapper: wrapperFor(client) },
    );
    await waitFor(() => {
      expect(root.dataset.theme).toBe("dark");
    });
    expect(root.dataset.updown).toBeUndefined();

    act(() => {
      client.setQueryData(
        queryKeys.settings(),
        settings("daylight", "colorblind"),
      );
    });
    await waitFor(() => {
      expect(root.dataset.theme).toBe("daylight");
    });
    expect(root.dataset.updown).toBe("cb");
    expect(localStorage.getItem(THEME_KEY)).toBe("daylight");
    expect(localStorage.getItem(UPDOWN_KEY)).toBe("cb");

    act(() => {
      client.setQueryData(
        queryKeys.settings(),
        settings("daylight", "standard"),
      );
    });
    await waitFor(() => {
      expect(root.dataset.updown).toBeUndefined();
    });
  });
});

describe("useUpdateSettings", () => {
  it("settings mutation invalidates settings and systemStatus", async () => {
    const invalidate = vi.spyOn(client, "invalidateQueries");
    apiCall.mockResolvedValue(settings("daylight", "standard"));
    const { result } = renderHook(() => useUpdateSettings(), {
      wrapper: wrapperFor(client),
    });
    await act(async () => {
      await result.current.mutateAsync({ theme: "daylight" });
    });
    expect(apiCall).toHaveBeenCalledWith("put", "/settings", {
      body: { theme: "daylight" },
    });
    expect(invalidate).toHaveBeenCalledWith({ queryKey: queryKeys.settings() });
    expect(invalidate).toHaveBeenCalledWith({
      queryKey: queryKeys.systemStatus(),
    });
  });
});
