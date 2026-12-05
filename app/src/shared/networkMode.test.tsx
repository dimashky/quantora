// @vitest-environment jsdom
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, cleanup, renderHook, waitFor } from "@testing-library/react";
import type { ReactNode } from "react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { useSwitchNetworkMode } from "./networkMode";

const apiCall = vi.hoisted(() =>
  vi.fn<(method: string, path: string, opts?: unknown) => Promise<unknown>>(),
);
vi.mock("../engine/client", () => ({ api: apiCall }));

afterEach(() => {
  cleanup();
  apiCall.mockReset();
});

describe("useSwitchNetworkMode", () => {
  it("puts the mode, then refreshes settings and system status", async () => {
    apiCall.mockResolvedValue({ network_mode: "hybrid" });
    const qc = new QueryClient();
    const spy = vi.spyOn(qc, "invalidateQueries");
    const wrapper = ({ children }: { children: ReactNode }) => (
      <QueryClientProvider client={qc}>{children}</QueryClientProvider>
    );
    const { result } = renderHook(() => useSwitchNetworkMode(), { wrapper });
    act(() => {
      result.current.mutate("hybrid");
    });
    await waitFor(() => {
      expect(result.current.isSuccess).toBe(true);
    });
    expect(apiCall).toHaveBeenCalledWith("put", "/settings/network-mode", {
      body: { mode: "hybrid" },
    });
    const keys = spy.mock.calls.map((c) => c[0]?.queryKey);
    expect(keys).toContainEqual(["settings"]);
    expect(keys).toContainEqual(["system", "status"]);
  });
});
