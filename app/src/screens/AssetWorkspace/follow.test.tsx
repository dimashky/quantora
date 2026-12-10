// @vitest-environment jsdom
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, cleanup, renderHook } from "@testing-library/react";
import type { ReactNode } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import type { DatasetSel } from "./data";
import {
  FOLLOW_GRACE_MS,
  followable,
  nextFollowCheck,
  useFollowChart,
} from "./follow";

const apiCall = vi.hoisted(() =>
  vi.fn<(method: string, path: string, opts?: unknown) => Promise<unknown>>(
    () => Promise.resolve({ task_ids: ["t"], skipped: [] }),
  ),
);
vi.mock("../../engine/client", () => ({ api: apiCall }));

const MIN = 60_000;
// 10:00:00 UTC on a weekday.
const T = Date.UTC(2026, 11, 4, 10, 0, 0);

describe("nextFollowCheck", () => {
  it("checks a 1m chart just after each minute closes", () => {
    expect(nextFollowCheck(T + 20_000, "1m")).toBe(T + MIN + FOLLOW_GRACE_MS);
  });

  it("inside the grace after a close, the check is still to come", () => {
    expect(nextFollowCheck(T + 1_000, "1m")).toBe(T + FOLLOW_GRACE_MS);
  });

  it("intraday timeframes of 5m and longer check every 5 minutes", () => {
    for (const tf of ["5m", "15m", "30m", "1h", "4h"] as const)
      expect(nextFollowCheck(T + MIN, tf)).toBe(T + 5 * MIN + FOLLOW_GRACE_MS);
  });

  it("daily and longer timeframes check every 15 minutes", () => {
    for (const tf of ["1D", "1W", "1M"] as const)
      expect(nextFollowCheck(T + MIN, tf)).toBe(T + 15 * MIN + FOLLOW_GRACE_MS);
  });
});

describe("followable", () => {
  it("provider datasets are followed, imported ones are not", () => {
    expect(followable("binance")).toBe(true);
    expect(followable("alpaca")).toBe(true);
    expect(followable("derived:alpaca-30m")).toBe(true);
    expect(followable("import:btc.csv")).toBe(false);
    expect(followable("derived:import:btc.csv-30m")).toBe(false);
  });
});

function wrapper({ children }: { children: ReactNode }) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return <QueryClientProvider client={qc}>{children}</QueryClientProvider>;
}

const followCalls = () =>
  apiCall.mock.calls.filter(
    ([method, path]) => method === "post" && path === "/sync",
  );

describe("useFollowChart", () => {
  beforeEach(() => {
    vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout", "Date"] });
    vi.setSystemTime(T + 20_000);
    apiCall.mockClear();
  });
  afterEach(() => {
    cleanup();
    vi.useRealTimers();
  });

  const BTC_1M: DatasetSel = { instrumentId: 2, tf: "1m", source: "binance" };

  it("catches a close that arrived before the first live frame and syncs it only once", async () => {
    const { rerender } = renderHook<boolean, { closed: number | null }>(
      ({ closed }) => useFollowChart(BTC_1M, "sync", closed, T - MIN),
      { wrapper, initialProps: { closed: null } },
    );
    expect(followCalls()).toHaveLength(1);
    await act(async () => {
      rerender({ closed: T });
      await Promise.resolve();
    });
    expect(followCalls()).toHaveLength(2);
    rerender({ closed: null });
    rerender({ closed: T });
    expect(followCalls()).toHaveLength(2);
  });

  it("syncs the open chart at once, then after each candle closes", async () => {
    const { result } = renderHook(() => useFollowChart(BTC_1M, "sync"), {
      wrapper,
    });
    await act(async () => {
      await Promise.resolve();
    });
    expect(followCalls()).toEqual([
      [
        "post",
        "/sync",
        { body: { instrument_ids: [2], timeframes: ["1m"], follow: true } },
      ],
    ]);
    expect(result.current).toBe(true);
    await act(async () => {
      await vi.advanceTimersByTimeAsync(MIN - 20_000 + FOLLOW_GRACE_MS);
    });
    expect(followCalls()).toHaveLength(2);
    await act(async () => {
      await vi.advanceTimersByTimeAsync(MIN);
    });
    expect(followCalls()).toHaveLength(3);
  });

  it("does nothing while offline", async () => {
    const { result } = renderHook(() => useFollowChart(BTC_1M, "offline"), {
      wrapper,
    });
    await act(async () => {
      await vi.advanceTimersByTimeAsync(3 * MIN);
    });
    expect(followCalls()).toEqual([]);
    expect(result.current).toBe(false);
  });

  it("does nothing for an imported dataset", async () => {
    renderHook(
      () => useFollowChart({ ...BTC_1M, source: "import:btc.csv" }, "sync"),
      { wrapper },
    );
    await act(async () => {
      await vi.advanceTimersByTimeAsync(3 * MIN);
    });
    expect(followCalls()).toEqual([]);
  });

  it("stops after the engine refuses, until the dataset changes", async () => {
    apiCall.mockImplementationOnce(() =>
      Promise.reject(new Error("no provider")),
    );
    const { result, rerender } = renderHook(
      ({ ds }) => useFollowChart(ds, "sync"),
      { wrapper, initialProps: { ds: BTC_1M } },
    );
    await act(async () => {
      await vi.advanceTimersByTimeAsync(3 * MIN);
    });
    expect(followCalls()).toHaveLength(1);
    expect(result.current).toBe(false);
    rerender({ ds: { ...BTC_1M, tf: "5m" } });
    await act(async () => {
      await Promise.resolve();
    });
    expect(followCalls()).toHaveLength(2);
  });

  it("pauses while the window is hidden and catches up when shown", async () => {
    renderHook(() => useFollowChart(BTC_1M, "sync"), { wrapper });
    await act(async () => {
      await Promise.resolve();
    });
    expect(followCalls()).toHaveLength(1);
    const hidden = vi
      .spyOn(document, "visibilityState", "get")
      .mockReturnValue("hidden");
    act(() => {
      document.dispatchEvent(new Event("visibilitychange"));
    });
    await act(async () => {
      await vi.advanceTimersByTimeAsync(3 * MIN);
    });
    expect(followCalls()).toHaveLength(1);
    hidden.mockReturnValue("visible");
    await act(async () => {
      document.dispatchEvent(new Event("visibilitychange"));
      await Promise.resolve();
    });
    expect(followCalls()).toHaveLength(2);
    hidden.mockRestore();
  });
});
