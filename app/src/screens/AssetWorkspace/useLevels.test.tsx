// @vitest-environment jsdom
import { act, cleanup, renderHook, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import {
  type UseLevelsArgs,
  type LevelsResponse,
  useLevels,
} from "./useLevels";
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

const levels = (count: number): LevelsResponse =>
  ({
    levels: Array.from({ length: count }, (_, i) => ({ price: 100 + i })),
  }) as unknown as LevelsResponse;

function deferred() {
  const calls: {
    path: string;
    body: { start: number; end: number; k: number };
    signal: AbortSignal;
    resolve: (s: LevelsResponse) => void;
  }[] = [];
  api.mockImplementation(
    (
      _m: string,
      path: string,
      o: {
        body: { start: number; end: number; k: number };
        signal: AbortSignal;
      },
    ) =>
      new Promise<LevelsResponse>((resolve) => {
        calls.push({ path, body: o.body, signal: o.signal, resolve });
      }),
  );
  return calls;
}

function setup(initial: Partial<UseLevelsArgs> = {}) {
  const base: UseLevelsArgs = {
    dataset: DATASET,
    sessions: "all",
    win: win(10),
    enabled: true,
    k: 5,
    ...initial,
  };
  return renderHook((p: UseLevelsArgs) => useLevels(p), { initialProps: base });
}

const args = (over: Partial<UseLevelsArgs> = {}): UseLevelsArgs => ({
  dataset: DATASET,
  sessions: "all",
  win: win(10),
  enabled: true,
  k: 5,
  ...over,
});

beforeEach(() => {
  api.mockReset();
});
afterEach(cleanup);

describe("useLevels", () => {
  it("is idle until enabled, then asks for the window's range with k", async () => {
    const calls = deferred();
    const { result, rerender } = setup({ enabled: false });
    expect(result.current.state).toBe("idle");
    expect(calls).toHaveLength(0);
    rerender(args({ k: 7 }));
    expect(result.current.state).toBe("loading");
    expect(calls).toHaveLength(1);
    expect(calls[0]?.path).toBe("/analysis/levels");
    expect(calls[0]?.body.start).toBe(T0);
    expect(calls[0]?.body.end).toBe(T0 + 9 * HOUR);
    expect(calls[0]?.body.k).toBe(7);
    act(() => calls[0]?.resolve(levels(2)));
    await waitFor(() => {
      expect(result.current.state).toBe("ready");
    });
  });

  it("useLevels ignores stale responses", async () => {
    const calls = deferred();
    const { result, rerender } = setup();
    rerender(args({ win: win(20, T0, "k2") }));
    expect(calls).toHaveLength(2);
    expect(calls[0]?.signal.aborted).toBe(true);
    // The old answer arrives after the key changed: dropped, not held.
    await act(async () => {
      calls[0]?.resolve(levels(1));
      await Promise.resolve();
    });
    expect(result.current.state).toBe("loading");
    // Back on the first window: waiting for its own new answer, not the stale one.
    rerender(args());
    expect(calls).toHaveLength(3);
    expect(result.current.state).toBe("loading");
    act(() => calls[2]?.resolve(levels(3)));
    await waitFor(() => {
      expect(result.current.state).toBe("ready");
    });
    expect(
      (result.current as { data?: LevelsResponse }).data?.levels,
    ).toHaveLength(3);
  });

  it("asks again when k changes", () => {
    const calls = deferred();
    const { rerender } = setup();
    rerender(args({ k: 8 }));
    expect(calls).toHaveLength(2);
    expect(calls[1]?.body.k).toBe(8);
  });

  it("reports an error with a retry", async () => {
    api.mockRejectedValueOnce(new Error("boom"));
    const { result } = setup();
    await waitFor(() => {
      expect(result.current.state).toBe("error");
    });
    api.mockResolvedValueOnce(levels(3));
    act(() => {
      if (result.current.state === "error") result.current.retry();
    });
    await waitFor(() => {
      expect(result.current.state).toBe("ready");
    });
  });
});
