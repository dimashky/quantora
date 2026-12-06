// @vitest-environment jsdom
import { act, cleanup, renderHook, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import {
  type RelationshipsResponse,
  type UseRelationshipsArgs,
  useRelationships,
} from "./useRelationships";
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

const answer = (n: number): RelationshipsResponse =>
  ({ n, matrix: [], notes: [] }) as unknown as RelationshipsResponse;

interface Call {
  path: string;
  body: Record<string, unknown>;
  signal: AbortSignal;
  resolve: (s: RelationshipsResponse) => void;
}

function deferred() {
  const calls: Call[] = [];
  api.mockImplementation(
    (
      _m: string,
      path: string,
      o: { body: Call["body"]; signal: AbortSignal },
    ) =>
      new Promise<RelationshipsResponse>((resolve) => {
        calls.push({ path, body: o.body, signal: o.signal, resolve });
      }),
  );
  return calls;
}

const args = (
  over: Partial<UseRelationshipsArgs> = {},
): UseRelationshipsArgs => ({
  win: win(10),
  sessions: "all",
  compareIds: [5],
  enabled: true,
  ...over,
});

const setup = (initial: Partial<UseRelationshipsArgs> = {}) =>
  renderHook((p: UseRelationshipsArgs) => useRelationships(p), {
    initialProps: args(initial),
  });

const nOf = (r: { current: unknown }) =>
  (r.current as { data?: RelationshipsResponse }).data?.n;

beforeEach(() => {
  api.mockReset();
  listeners.clear();
});
afterEach(cleanup);

describe("useRelationships", () => {
  it("is idle until enabled, then asks for the base and its comparisons over the window", async () => {
    const calls = deferred();
    const { result, rerender } = setup({ enabled: false });
    expect(result.current.state).toBe("idle");
    expect(calls).toHaveLength(0);
    rerender(args({ compareIds: [5, 7] }));
    expect(result.current.state).toBe("loading");
    expect(calls).toHaveLength(1);
    expect(calls[0]?.path).toBe("/analysis/correlation");
    expect(calls[0]?.body).toEqual({
      instrument_ids: [2, 5, 7],
      tf: "1h",
      adjust: "split",
      sessions: "all",
      start: T0,
      end: T0 + 9 * HOUR,
      window: 60,
      benchmark_id: 5,
      sources: { "2": "binance" },
    });
    act(() => calls[0]?.resolve(answer(4)));
    await waitFor(() => {
      expect(result.current.state).toBe("ready");
    });
    expect(nOf(result)).toBe(4);
  });

  it("asks for nothing while no comparison is chosen", () => {
    const calls = deferred();
    const { result } = setup({ compareIds: [] });
    expect(result.current.state).toBe("idle");
    expect(calls).toHaveLength(0);
  });

  it("useRelationships ignores stale responses", async () => {
    const calls = deferred();
    const { result, rerender } = setup();
    rerender(args({ compareIds: [5, 7] }));
    expect(calls).toHaveLength(2);
    expect(calls[0]?.signal.aborted).toBe(true);
    // Back on the first key: a new request, waiting for its own answer.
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
    // So is the answer of the request for the other comparison set.
    await act(async () => {
      calls[1]?.resolve(answer(5));
      await Promise.resolve();
    });
    expect(result.current.state).toBe("loading");
    act(() => calls[2]?.resolve(answer(3)));
    await waitFor(() => {
      expect(result.current.state).toBe("ready");
    });
    expect(nOf(result)).toBe(3);
  });

  it("drops an answer that lands under another key", async () => {
    const calls = deferred();
    const { result, rerender } = setup();
    rerender(args({ win: win(20, T0, "k2") }));
    await act(async () => {
      calls[0]?.resolve(answer(1));
      await Promise.resolve();
    });
    expect(result.current.state).toBe("loading");
    act(() => calls[1]?.resolve(answer(2)));
    await waitFor(() => {
      expect(result.current.state).toBe("ready");
    });
    expect(nOf(result)).toBe(2);
  });

  it("never shows an answer against another key", async () => {
    const calls = deferred();
    const { result, rerender } = setup();
    act(() => calls[0]?.resolve(answer(4)));
    await waitFor(() => {
      expect(result.current.state).toBe("ready");
    });
    rerender(args({ compareIds: [5, 7] }));
    expect(result.current.state).toBe("loading");
  });

  it("asks again when the sessions change", () => {
    const calls = deferred();
    const { rerender } = setup();
    rerender(args({ sessions: "regular" }));
    expect(calls).toHaveLength(2);
    expect(calls[1]?.body.sessions).toBe("regular");
  });

  it("asks again when one of its instruments has new bars, and ignores others", () => {
    const calls = deferred();
    setup({ compareIds: [5] });
    expect(calls).toHaveLength(1);
    act(() => {
      for (const l of listeners)
        l({ instrument_id: 99, tf: "1h", source: "binance" });
    });
    expect(calls).toHaveLength(1);
    act(() => {
      for (const l of listeners)
        l({ instrument_id: 5, tf: "1h", source: "binance" });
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
