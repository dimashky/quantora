// @vitest-environment jsdom
import { act, cleanup, renderHook, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { type MtfResponse, type UseMtfArgs, useMtf } from "./useMtf";

const api = vi.hoisted(() => vi.fn());
vi.mock("../../engine/client", () => ({ api }));

const DATASET = { instrumentId: 2, tf: "1h" as const, source: "binance" };

const mtf = (n: number): MtfResponse =>
  ({
    timeframes: Array.from({ length: n }, (_, i) => ({ tf: `t${String(i)}` })),
  }) as unknown as MtfResponse;

function deferred() {
  const calls: {
    body: Record<string, unknown>;
    signal: AbortSignal;
    resolve: (s: MtfResponse) => void;
  }[] = [];
  api.mockImplementation(
    (
      _m: string,
      _p: string,
      o: { body: Record<string, unknown>; signal: AbortSignal },
    ) =>
      new Promise<MtfResponse>((resolve) => {
        calls.push({ body: o.body, signal: o.signal, resolve });
      }),
  );
  return calls;
}

const args = (over: Partial<UseMtfArgs> = {}): UseMtfArgs => ({
  dataset: DATASET,
  sessions: "all",
  enabled: true,
  ...over,
});

beforeEach(() => {
  api.mockReset();
});
afterEach(cleanup);

describe("useMtf", () => {
  it("is idle until enabled, then asks for the instrument", async () => {
    const calls = deferred();
    const { result, rerender } = renderHook((p: UseMtfArgs) => useMtf(p), {
      initialProps: args({ enabled: false }),
    });
    expect(result.current.state).toBe("idle");
    expect(calls).toHaveLength(0);
    rerender(args());
    expect(result.current.state).toBe("loading");
    expect(calls).toHaveLength(1);
    expect(calls[0]?.body).toMatchObject({
      instrument_id: 2,
      sessions: "all",
      adjust: "split",
    });
    act(() => calls[0]?.resolve(mtf(2)));
    await waitFor(() => {
      expect(result.current.state).toBe("ready");
    });
  });

  it("useMtf ignores stale responses", async () => {
    const calls = deferred();
    const { result, rerender } = renderHook((p: UseMtfArgs) => useMtf(p), {
      initialProps: args(),
    });
    rerender(args({ dataset: { ...DATASET, source: "other" } }));
    expect(calls).toHaveLength(2);
    expect(calls[0]?.signal.aborted).toBe(true);
    // The old answer arrives after the key changed: dropped, not held.
    await act(async () => {
      calls[0]?.resolve(mtf(1));
      await Promise.resolve();
    });
    expect(result.current.state).toBe("loading");
    // Back on the first key: waiting for its own new answer, not the stale one.
    rerender(args());
    expect(calls).toHaveLength(3);
    expect(result.current.state).toBe("loading");
    act(() => calls[2]?.resolve(mtf(3)));
    await waitFor(() => {
      expect(result.current.state).toBe("ready");
    });
    expect(
      (result.current as { data?: MtfResponse }).data?.timeframes,
    ).toHaveLength(3);
  });

  it("asks again when sessions change", () => {
    const calls = deferred();
    const { rerender } = renderHook((p: UseMtfArgs) => useMtf(p), {
      initialProps: args(),
    });
    rerender(args({ sessions: "regular" }));
    expect(calls).toHaveLength(2);
    expect(calls[1]?.body.sessions).toBe("regular");
  });

  it("reports an error with a retry", async () => {
    api.mockRejectedValueOnce(new Error("boom"));
    const { result } = renderHook((p: UseMtfArgs) => useMtf(p), {
      initialProps: args(),
    });
    await waitFor(() => {
      expect(result.current.state).toBe("error");
    });
    api.mockResolvedValueOnce(mtf(3));
    act(() => {
      if (result.current.state === "error") result.current.retry();
    });
    await waitFor(() => {
      expect(result.current.state).toBe("ready");
    });
  });
});
