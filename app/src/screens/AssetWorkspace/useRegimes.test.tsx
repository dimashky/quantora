// @vitest-environment jsdom
import { act, cleanup, renderHook, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import {
  type RegimesResponse,
  type UseRegimesArgs,
  useRegimes,
} from "./useRegimes";
import type { BarWindow } from "./window";

const api = vi.hoisted(() => vi.fn());
vi.mock("../../engine/client", () => ({ api }));
type Listener = (e: {
  instrument_id: number;
  tf: string;
  source: string;
}) => void;
const listeners = vi.hoisted(() => new Set<Listener>());
vi.mock("../../engine/events", () => ({
  onDataUpdated: (l: Listener) => {
    listeners.add(l);
    return () => {
      listeners.delete(l);
    };
  },
}));

const HOUR = 3_600_000;
const T0 = Date.UTC(2026, 10, 1);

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

const answer = (minHistory: number): RegimesResponse =>
  ({ min_history: minHistory, notes: [] }) as unknown as RegimesResponse;

interface Call {
  path: string;
  body: Record<string, unknown>;
  signal: AbortSignal;
  resolve: (s: RegimesResponse) => void;
}

function deferred() {
  const calls: Call[] = [];
  api.mockImplementation(
    (
      _m: string,
      path: string,
      o: { body: Call["body"]; signal: AbortSignal },
    ) =>
      new Promise<RegimesResponse>((resolve) => {
        calls.push({ path, body: o.body, signal: o.signal, resolve });
      }),
  );
  return calls;
}

const args = (over: Partial<UseRegimesArgs> = {}): UseRegimesArgs => ({
  win: win(10),
  sessions: "all",
  enabled: true,
  ...over,
});

const setup = (initial: Partial<UseRegimesArgs> = {}) =>
  renderHook((p: UseRegimesArgs) => useRegimes(p), {
    initialProps: args(initial),
  });

const minOf = (r: { current: unknown }) =>
  (r.current as { data?: RegimesResponse }).data?.min_history;

beforeEach(() => {
  api.mockReset();
  listeners.clear();
});
afterEach(cleanup);

describe("useRegimes", () => {
  it("is idle until enabled, then asks for the dataset's range", async () => {
    const calls = deferred();
    const { result, rerender } = setup({ enabled: false });
    expect(result.current.state).toBe("idle");
    expect(calls).toHaveLength(0);
    rerender(args());
    expect(result.current.state).toBe("loading");
    expect(calls).toHaveLength(1);
    expect(calls[0]?.path).toBe("/analysis/regimes");
    expect(calls[0]?.body).toEqual({
      instrument_id: 2,
      tf: "1h",
      source: "binance",
      adjust: "split",
      sessions: "all",
      start: T0,
      end: T0 + 9 * HOUR,
    });
    act(() => calls[0]?.resolve(answer(60)));
    await waitFor(() => {
      expect(result.current.state).toBe("ready");
    });
    expect(minOf(result)).toBe(60);
  });

  it("useRegimes ignores stale responses", async () => {
    const calls = deferred();
    const { result, rerender } = setup();
    rerender(args({ win: win(20, T0, "k2") }));
    expect(calls).toHaveLength(2);
    expect(calls[0]?.signal.aborted).toBe(true);
    // Back on the first window: a new request, waiting for its own answer.
    rerender(args());
    expect(calls).toHaveLength(3);
    expect(calls[1]?.signal.aborted).toBe(true);
    expect(result.current.state).toBe("loading");
    // The first request's answer lands now that the key is the first key again: it is not
    // this request's answer, so it is dropped.
    await act(async () => {
      calls[0]?.resolve(answer(9));
      await Promise.resolve();
    });
    expect(result.current.state).toBe("loading");
    // So is the answer of the request for the other window.
    await act(async () => {
      calls[1]?.resolve(answer(5));
      await Promise.resolve();
    });
    expect(result.current.state).toBe("loading");
    act(() => calls[2]?.resolve(answer(3)));
    await waitFor(() => {
      expect(result.current.state).toBe("ready");
    });
    expect(minOf(result)).toBe(3);
  });

  it("never shows an answer against another key", async () => {
    const calls = deferred();
    const { result, rerender } = setup();
    act(() => calls[0]?.resolve(answer(4)));
    await waitFor(() => {
      expect(result.current.state).toBe("ready");
    });
    rerender(args({ sessions: "regular" }));
    expect(result.current.state).toBe("loading");
    expect(calls[1]?.body.sessions).toBe("regular");
  });

  it("asks again when its instrument has new bars at this timeframe", () => {
    const calls = deferred();
    setup();
    expect(calls).toHaveLength(1);
    act(() => {
      for (const l of listeners)
        l({ instrument_id: 3, tf: "1h", source: "binance" });
    });
    expect(calls).toHaveLength(1);
    act(() => {
      for (const l of listeners)
        l({ instrument_id: 2, tf: "1h", source: "binance" });
    });
    expect(calls).toHaveLength(2);
  });

  it("reports an error with a retry", async () => {
    api.mockRejectedValueOnce(new Error("boom"));
    const { result } = setup();
    await waitFor(() => {
      expect(result.current.state).toBe("error");
    });
    api.mockResolvedValueOnce(answer(3));
    act(() => {
      if (result.current.state === "error") result.current.retry();
    });
    await waitFor(() => {
      expect(result.current.state).toBe("ready");
    });
  });
});
