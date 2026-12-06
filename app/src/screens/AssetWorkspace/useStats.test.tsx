// @vitest-environment jsdom
import { act, cleanup, renderHook, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import type { StatsResponse } from "./useStats";
import { type UseStatsArgs, useStats } from "./useStats";
import type { BarWindow } from "./window";

const api = vi.hoisted(() => vi.fn());
vi.mock("../../engine/client", () => ({ api }));

const HOUR = 3_600_000;
const T0 = Date.UTC(2026, 10, 1);
const DATASET = { instrumentId: 2, tf: "1h" as const, source: "binance" };

function win(n: number, start = T0, key = "k1"): BarWindow {
  const ts = Float64Array.from({ length: n }, (_, i) => start + i * HOUR);
  const f = new Float64Array(n);
  return {
    key,
    instrumentId: 2,
    tf: "1h",
    source: "binance",
    zone: "UTC",
    ts,
    tsDisplay: ts,
    o: f,
    h: f,
    l: f,
    c: f,
    v: f,
    flags: new Uint8Array(n),
    session: new Uint8Array(n),
    meta: {
      volumeScope: "single_venue",
      evidenceKind: "observed",
      adjust: "split",
    },
    hasMoreBefore: false,
    hasMoreAfter: false,
  };
}

const stats = (count: number): StatsResponse =>
  ({ returns: { count } }) as unknown as StatsResponse;

function deferred() {
  const calls: {
    body: { start: number; end: number };
    signal: AbortSignal;
    resolve: (s: StatsResponse) => void;
  }[] = [];
  api.mockImplementation(
    (_m: string, _p: string, o: { body: never; signal: AbortSignal }) =>
      new Promise<StatsResponse>((resolve) => {
        calls.push({ body: o.body, signal: o.signal, resolve });
      }),
  );
  return calls;
}

function setup(initial: Partial<UseStatsArgs> = {}) {
  const base: UseStatsArgs = {
    dataset: DATASET,
    sessions: "all",
    win: win(10),
    enabled: true,
    ...initial,
  };
  return renderHook((p: UseStatsArgs) => useStats(p), { initialProps: base });
}

beforeEach(() => {
  api.mockReset();
});
afterEach(cleanup);

describe("useStats", () => {
  it("is idle until enabled, then asks for the window's range", async () => {
    const calls = deferred();
    const { result, rerender } = setup({ enabled: false });
    expect(result.current.state).toBe("idle");
    expect(calls).toHaveLength(0);
    rerender({
      dataset: DATASET,
      sessions: "all",
      win: win(10),
      enabled: true,
    });
    expect(result.current.state).toBe("loading");
    expect(calls).toHaveLength(1);
    expect(calls[0]?.body.start).toBe(T0);
    expect(calls[0]?.body.end).toBe(T0 + 9 * HOUR);
    act(() => calls[0]?.resolve(stats(9)));
    await waitFor(() => {
      expect(result.current.state).toBe("ready");
    });
  });

  it("ignores stale responses", async () => {
    const calls = deferred();
    const { result, rerender } = setup();
    rerender({
      dataset: DATASET,
      sessions: "all",
      win: win(20, T0, "k2"),
      enabled: true,
    });
    expect(calls).toHaveLength(2);
    expect(calls[0]?.signal.aborted).toBe(true);
    // The old answer arrives after the key changed: dropped.
    act(() => calls[0]?.resolve(stats(1)));
    expect(result.current.state).toBe("loading");
    act(() => calls[1]?.resolve(stats(2)));
    await waitFor(() => {
      expect(result.current.state).toBe("ready");
    });
    expect(
      (result.current as { data?: StatsResponse }).data?.returns.count,
    ).toBe(2);
  });

  it("does not keep a stale answer for a key it comes back to", async () => {
    const calls = deferred();
    const { result, rerender } = setup();
    rerender({
      dataset: DATASET,
      sessions: "all",
      win: win(20, T0, "k2"),
      enabled: true,
    });
    // The first window's answer arrives while another window is shown: dropped, not held.
    await act(async () => {
      calls[0]?.resolve(stats(1));
      await Promise.resolve();
    });
    rerender({
      dataset: DATASET,
      sessions: "all",
      win: win(10),
      enabled: true,
    });
    expect(calls).toHaveLength(3);
    // Back on the first window: waiting for its own new answer, not the stale one.
    expect(result.current.state).toBe("loading");
  });

  it("refetches on range change", async () => {
    const calls = deferred();
    const { result, rerender } = setup();
    act(() => calls[0]?.resolve(stats(9)));
    await waitFor(() => {
      expect(result.current.state).toBe("ready");
    });
    rerender({
      dataset: DATASET,
      sessions: "all",
      win: win(10, T0 + 5 * HOUR),
      enabled: true,
    });
    expect(result.current.state).toBe("loading");
    expect(calls).toHaveLength(2);
    expect(calls[1]?.body.start).toBe(T0 + 5 * HOUR);
  });

  it("reports an error with a retry", async () => {
    api.mockRejectedValueOnce(new Error("boom"));
    const { result } = setup();
    await waitFor(() => {
      expect(result.current.state).toBe("error");
    });
    api.mockResolvedValueOnce(stats(3));
    act(() => {
      if (result.current.state === "error") result.current.retry();
    });
    await waitFor(() => {
      expect(result.current.state).toBe("ready");
    });
  });
});
