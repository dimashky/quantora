// @vitest-environment jsdom
import { act, cleanup, renderHook, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import {
  PATTERN_HORIZON,
  type PatternsResponse,
  type UsePatternsArgs,
  usePatterns,
} from "./usePatterns";
import { PATTERN_KINDS } from "./patternLines";
import type { BarWindow } from "./window";

const ALL_KINDS = PATTERN_KINDS;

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

const answer = (count: number): PatternsResponse =>
  ({
    detections: Array.from({ length: count }, (_, i) => ({
      id: `d${String(i)}`,
      kind: "double_top",
    })),
    history: [],
    rules: {},
  }) as unknown as PatternsResponse;

interface Call {
  path: string;
  body: {
    start: number;
    end: number;
    k: number;
    horizon: number;
    kinds: string[];
  };
  signal: AbortSignal;
  resolve: (s: PatternsResponse) => void;
}

function deferred() {
  const calls: Call[] = [];
  api.mockImplementation(
    (
      _m: string,
      path: string,
      o: { body: Call["body"]; signal: AbortSignal },
    ) =>
      new Promise<PatternsResponse>((resolve) => {
        calls.push({ path, body: o.body, signal: o.signal, resolve });
      }),
  );
  return calls;
}

const args = (over: Partial<UsePatternsArgs> = {}): UsePatternsArgs => ({
  dataset: DATASET,
  sessions: "all",
  win: win(10),
  enabled: true,
  k: 5,
  kinds: ALL_KINDS,
  ...over,
});

const setup = (initial: Partial<UsePatternsArgs> = {}) =>
  renderHook((p: UsePatternsArgs) => usePatterns(p), {
    initialProps: args(initial),
  });

const dataOf = (r: { current: unknown }) =>
  (r.current as { data?: PatternsResponse }).data;

beforeEach(() => {
  api.mockReset();
});
afterEach(cleanup);

describe("usePatterns", () => {
  it("is idle until enabled, then asks for the window's range with k and the horizon", async () => {
    const calls = deferred();
    const { result, rerender } = setup({ enabled: false });
    expect(result.current.state).toBe("idle");
    expect(calls).toHaveLength(0);
    rerender(args({ k: 7 }));
    expect(result.current.state).toBe("loading");
    expect(calls).toHaveLength(1);
    expect(calls[0]?.path).toBe("/analysis/patterns");
    expect(calls[0]?.body.start).toBe(T0);
    expect(calls[0]?.body.end).toBe(T0 + 9 * HOUR);
    expect(calls[0]?.body.k).toBe(7);
    expect(calls[0]?.body.horizon).toBe(PATTERN_HORIZON);
    act(() => calls[0]?.resolve(answer(2)));
    await waitFor(() => {
      expect(result.current.state).toBe("ready");
    });
  });

  it("usePatterns ignores stale responses", async () => {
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
    // The first request was aborted, but its answer lands now that the key is the first
    // key again: it is not this request's answer, so it is dropped.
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
    expect(dataOf(result)?.detections).toHaveLength(3);
  });

  it("usePatterns drops an answer that lands under another key", async () => {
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
    expect(dataOf(result)?.detections).toHaveLength(2);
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
    api.mockResolvedValueOnce(answer(3));
    act(() => {
      if (result.current.state === "error") result.current.retry();
    });
    await waitFor(() => {
      expect(result.current.state).toBe("ready");
    });
  });

  describe("kinds", () => {
    const NO_FLAG = PATTERN_KINDS.filter((k) => k !== "flag");
    const ONLY_FLAG = ["flag" as const];

    it("asks the engine only for the kinds that are on, in the engine's order", () => {
      const calls = deferred();
      setup({ kinds: ["flag", "range"] });
      expect(calls).toHaveLength(1);
      expect(calls[0]?.body.kinds).toEqual(["flag", "range"]);
    });

    it("asks for nothing while no kind is on", () => {
      const calls = deferred();
      const { result, rerender } = setup({ kinds: [] });
      expect(result.current.state).toBe("idle");
      expect(calls).toHaveLength(0);
      rerender(args({ kinds: ONLY_FLAG }));
      expect(result.current.state).toBe("loading");
      expect(calls).toHaveLength(1);
      rerender(args({ kinds: [] }));
      expect(result.current.state).toBe("idle");
      expect(calls[0]?.signal.aborted).toBe(true);
    });

    it("asks again when the kinds change, and loads rather than showing the old kinds", async () => {
      const calls = deferred();
      const { result, rerender } = setup();
      act(() => calls[0]?.resolve(answer(3)));
      await waitFor(() => {
        expect(result.current.state).toBe("ready");
      });
      rerender(args({ kinds: NO_FLAG }));
      expect(calls).toHaveLength(2);
      expect(calls[1]?.body.kinds).toEqual(NO_FLAG);
      expect(result.current.state).toBe("loading");
    });

    it("ignores the answer for another set of kinds, including a return to the first set", async () => {
      const calls = deferred();
      const { result, rerender } = setup();
      rerender(args({ kinds: NO_FLAG }));
      expect(calls).toHaveLength(2);
      expect(calls[0]?.signal.aborted).toBe(true);
      // Back on the first set: a new request, waiting for its own answer.
      rerender(args());
      expect(calls).toHaveLength(3);
      expect(calls[1]?.signal.aborted).toBe(true);
      expect(result.current.state).toBe("loading");
      // The first request was aborted, but its answer lands now that the key is the first
      // key again: it is not this request's answer, so it is dropped.
      await act(async () => {
        calls[0]?.resolve(answer(9));
        await Promise.resolve();
      });
      expect(result.current.state).toBe("loading");
      // So is the answer for the set without the flag.
      await act(async () => {
        calls[1]?.resolve(answer(5));
        await Promise.resolve();
      });
      expect(result.current.state).toBe("loading");
      act(() => calls[2]?.resolve(answer(3)));
      await waitFor(() => {
        expect(result.current.state).toBe("ready");
      });
      expect(dataOf(result)?.detections).toHaveLength(3);
    });

    it("drops an answer that lands after the kinds changed", async () => {
      const calls = deferred();
      const { result, rerender } = setup();
      rerender(args({ kinds: NO_FLAG }));
      await act(async () => {
        calls[0]?.resolve(answer(1));
        await Promise.resolve();
      });
      expect(result.current.state).toBe("loading");
      act(() => calls[1]?.resolve(answer(2)));
      await waitFor(() => {
        expect(result.current.state).toBe("ready");
      });
      expect(dataOf(result)?.detections).toHaveLength(2);
    });

    it("never hands on a detection, history row or rule of a kind that is off", async () => {
      const calls = deferred();
      const { result } = setup({ kinds: ["flag"] });
      act(() =>
        calls[0]?.resolve({
          detections: [
            { id: "f", kind: "flag" },
            { id: "d", kind: "double_top" },
          ],
          history: [
            { kind: "flag", count: 1 },
            { kind: "double_top", count: 2 },
          ],
          rules: { flag: "a", double_top: "b" },
        } as unknown as PatternsResponse),
      );
      await waitFor(() => {
        expect(result.current.state).toBe("ready");
      });
      const data = dataOf(result);
      expect(data?.detections.map((d) => d.id)).toEqual(["f"]);
      expect(data?.history.map((h) => h.kind)).toEqual(["flag"]);
      expect(Object.keys(data?.rules ?? {})).toEqual(["flag"]);
    });
  });
});
