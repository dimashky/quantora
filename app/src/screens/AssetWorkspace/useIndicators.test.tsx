// @vitest-environment jsdom
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, cleanup, renderHook, waitFor } from "@testing-library/react";
import type { ReactNode } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import type { BarsDisplay } from "../../engine/bars";
import { EngineApiError } from "../../engine/errors";
import { applyEvent } from "../../engine/events";
import type {
  FetchIndicatorsArgs,
  IndicatorResult,
  IndicatorSpec,
  SeriesOutcome,
} from "../../engine/indicators";
import { queryKeys } from "../../engine/queries";
import { type UseIndicatorsArgs, useIndicators } from "./useIndicators";
import type { BarWindow } from "./window";

const fetchIndicators = vi.hoisted(() =>
  vi.fn<(args: FetchIndicatorsArgs) => Promise<SeriesOutcome>>(),
);
vi.mock("../../engine/indicators", async (importActual) => ({
  ...(await importActual<typeof import("../../engine/indicators")>()),
  fetchIndicators,
}));

const HOUR = 3_600_000;
const T0 = Date.UTC(2026, 10, 1);
const SMA: IndicatorSpec = { id: "sma", params: { n: 20 } };
const DISPLAY: BarsDisplay = {
  tz: "utc",
  assetClass: "crypto",
  instrumentTz: undefined,
};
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

function resultFor(w: BarWindow, shift = 0): IndicatorResult {
  const ts = Float64Array.from(w.ts, (t) => t + shift);
  return {
    ts,
    tsDisplay: ts,
    flags: new Uint8Array(ts.length),
    columns: [],
    evidence: {} as IndicatorResult["evidence"],
    provisional: false,
  };
}

const ready = (r: IndicatorResult): SeriesOutcome => ({
  kind: "ready",
  result: r,
});

/** A promise per call, settled by the test in any order. */
function deferred() {
  const calls: {
    args: FetchIndicatorsArgs;
    resolve: (o: SeriesOutcome) => void;
    reject: (e: unknown) => void;
  }[] = [];
  fetchIndicators.mockImplementation(
    (args) =>
      new Promise<SeriesOutcome>((resolve, reject) => {
        calls.push({ args, resolve, reject });
      }),
  );
  return calls;
}

let qc: QueryClient;
function wrapper({ children }: { children: ReactNode }) {
  return <QueryClientProvider client={qc}>{children}</QueryClientProvider>;
}

function setup(initial: Partial<UseIndicatorsArgs> = {}) {
  const base: UseIndicatorsArgs = {
    dataset: DATASET,
    sessions: "all",
    display: DISPLAY,
    win: win(10),
    selection: [SMA],
    ready: true,
    ...initial,
  };
  return renderHook((props: UseIndicatorsArgs) => useIndicators(props), {
    initialProps: base,
    wrapper,
  });
}

const analysisUpdated = () => {
  act(() => {
    applyEvent(qc, {
      type: "analysis.updated",
      data: {
        instrument_id: 2,
        tf: "1h",
        source: "binance",
        start_ts: null,
        end_ts: null,
      },
    });
  });
};

beforeEach(() => {
  qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  fetchIndicators.mockReset();
});
afterEach(cleanup);

describe("useIndicators", () => {
  it("requests the window's range with the sessions it was read under", async () => {
    const w = win(10);
    fetchIndicators.mockResolvedValue(ready(resultFor(w)));
    const { result } = setup({ win: w });
    await waitFor(() => {
      expect(result.current.result).not.toBeNull();
    });
    expect(result.current.status).toBe("idle");
    expect(fetchIndicators.mock.calls[0]?.[0]).toMatchObject({
      instrumentId: 2,
      tf: "1h",
      source: "binance",
      sessions: "all",
      start: T0,
      end: T0 + 9 * HOUR,
      specs: [SMA],
    });
    expect(result.current.items).toEqual([
      { spec: SMA, key: "sma(n=20)", label: "SMA (20)", colorIndex: 0 },
    ]);
  });

  it("stays idle without a selection, a window or readiness", () => {
    const { result } = setup({ selection: [] });
    expect(result.current.status).toBe("idle");
    expect(result.current.items).toEqual([]);
    expect(fetchIndicators).not.toHaveBeenCalled();
    const off = setup({ ready: false });
    expect(off.result.current.status).toBe("idle");
    expect(fetchIndicators).not.toHaveBeenCalled();
  });

  it("ignores_response_for_a_previous_key", async () => {
    const calls = deferred();
    const first = win(10, T0, "k1");
    const second = win(10, T0 + 100 * HOUR, "k2");
    const { result, rerender } = setup({ win: first });
    await waitFor(() => {
      expect(calls).toHaveLength(1);
    });
    rerender({
      dataset: DATASET,
      sessions: "all",
      display: DISPLAY,
      win: second,
      selection: [SMA],
      ready: true,
    });
    await waitFor(() => {
      expect(calls).toHaveLength(2);
    });
    // The first answer arrives late: nothing is shown for the second window from it.
    await act(async () => {
      calls[0]?.resolve(ready(resultFor(first)));
      await Promise.resolve();
    });
    expect(result.current.result).toBeNull();
    expect(result.current.status).toBe("loading");
    await act(async () => {
      calls[1]?.resolve(ready(resultFor(second)));
      await Promise.resolve();
    });
    expect(result.current.result?.ts[0]).toBe(T0 + 100 * HOUR);
  });

  it("aborts_on_key_change", async () => {
    const calls = deferred();
    const { rerender, unmount } = setup({ win: win(10, T0, "k1") });
    await waitFor(() => {
      expect(calls).toHaveLength(1);
    });
    const signal = calls[0]?.args.signal;
    expect(signal?.aborted).toBe(false);
    rerender({
      dataset: DATASET,
      sessions: "all",
      display: DISPLAY,
      win: win(10, T0 + HOUR, "k2"),
      selection: [SMA],
      ready: true,
    });
    expect(signal?.aborted).toBe(true);
    await waitFor(() => {
      expect(calls).toHaveLength(2);
    });
    const second = calls[1]?.args.signal;
    unmount();
    expect(second?.aborted).toBe(true);
  });

  it("queued_then_analysis_updated_refetches_once", async () => {
    const w = win(10);
    fetchIndicators
      .mockResolvedValueOnce({ kind: "queued", taskId: "t1" })
      .mockResolvedValue(ready(resultFor(w)));
    const { result } = setup({ win: w });
    await waitFor(() => {
      expect(result.current.status).toBe("calculating");
    });
    expect(result.current.result).toBeNull();
    expect(fetchIndicators).toHaveBeenCalledTimes(1);

    analysisUpdated();
    await waitFor(() => {
      expect(result.current.status).toBe("idle");
    });
    expect(result.current.result).not.toBeNull();
    expect(fetchIndicators).toHaveBeenCalledTimes(2);
  });

  it("keeps the previous result visible while a refetch is queued", async () => {
    const w = win(10);
    fetchIndicators
      .mockResolvedValueOnce(ready(resultFor(w)))
      .mockResolvedValueOnce({ kind: "queued", taskId: "t9" });
    const { result } = setup({ win: w });
    await waitFor(() => {
      expect(result.current.result).not.toBeNull();
    });
    const before = result.current.result;
    act(() => {
      result.current.refetch();
    });
    await waitFor(() => {
      expect(result.current.status).toBe("calculating");
    });
    expect(result.current.result).toBe(before);
  });

  it("refetches when the queued task completes", async () => {
    const w = win(10);
    fetchIndicators
      .mockResolvedValueOnce({ kind: "queued", taskId: "t1" })
      .mockResolvedValue(ready(resultFor(w)));
    const { result } = setup({ win: w });
    await waitFor(() => {
      expect(result.current.status).toBe("calculating");
    });
    act(() => {
      qc.setQueryData(queryKeys.tasks.detail("t1"), {
        id: "t1",
        state: "completed",
      });
    });
    await waitFor(() => {
      expect(result.current.status).toBe("idle");
    });
    expect(fetchIndicators).toHaveBeenCalledTimes(2);
  });

  it("stays idle while the same dataset loads another range", async () => {
    const w = win(10);
    const calls = deferred();
    const { result, rerender } = setup({ win: w });
    await waitFor(() => {
      expect(calls).toHaveLength(1);
    });
    expect(result.current.status).toBe("loading");
    await act(async () => {
      calls[0]?.resolve(ready(resultFor(w)));
      await Promise.resolve();
    });
    await waitFor(() => {
      expect(result.current.status).toBe("idle");
    });
    // Older bars arrive: a new range, the same dataset.
    const longer = win(13, T0 - 3 * HOUR);
    rerender({
      dataset: DATASET,
      sessions: "all",
      display: DISPLAY,
      win: longer,
      selection: [SMA],
      ready: true,
    });
    expect(result.current.status).toBe("idle");
    await waitFor(() => {
      expect(calls).toHaveLength(2);
    });
    expect(result.current.status).toBe("idle");
    expect(result.current.result).toBeNull();
  });

  it("asks again once if a calculation's end is never heard of", async () => {
    vi.useFakeTimers();
    try {
      const w = win(10);
      fetchIndicators
        .mockResolvedValueOnce({ kind: "queued", taskId: "t1" })
        .mockResolvedValue(ready(resultFor(w)));
      const { result } = setup({ win: w });
      await act(async () => {
        await vi.advanceTimersByTimeAsync(0);
      });
      expect(result.current.status).toBe("calculating");
      expect(fetchIndicators).toHaveBeenCalledTimes(1);
      await act(async () => {
        await vi.advanceTimersByTimeAsync(60_000);
      });
      expect(fetchIndicators).toHaveBeenCalledTimes(2);
      expect(result.current.status).toBe("idle");
    } finally {
      vi.useRealTimers();
    }
  });

  it("shows an error when the queued task fails", async () => {
    fetchIndicators.mockResolvedValue({ kind: "queued", taskId: "t1" });
    const { result } = setup();
    await waitFor(() => {
      expect(result.current.status).toBe("calculating");
    });
    act(() => {
      qc.setQueryData(queryKeys.tasks.detail("t1"), {
        id: "t1",
        state: "failed",
      });
    });
    await waitFor(() => {
      expect(result.current.status).toBe("error");
    });
    expect(result.current.error?.message).toMatch(/did not finish/i);
  });

  it("data_updated_refetches", async () => {
    const w = win(10);
    fetchIndicators.mockResolvedValue(ready(resultFor(w)));
    const { result } = setup({ win: w });
    await waitFor(() => {
      expect(result.current.result).not.toBeNull();
    });
    act(() => {
      applyEvent(qc, {
        type: "data.updated",
        data: {
          instrument_id: 2,
          tf: "1h",
          source: "binance",
          start_ts: null,
          end_ts: null,
        },
      });
    });
    await waitFor(() => {
      expect(fetchIndicators).toHaveBeenCalledTimes(2);
    });
    // Another dataset's update is not ours.
    act(() => {
      applyEvent(qc, {
        type: "data.updated",
        data: {
          instrument_id: 9,
          tf: "1h",
          source: "binance",
          start_ts: null,
          end_ts: null,
        },
      });
    });
    expect(fetchIndicators).toHaveBeenCalledTimes(2);
  });

  it("keeps one request in flight and runs one more for the events meanwhile", async () => {
    const w = win(10);
    const calls = deferred();
    setup({ win: w });
    await waitFor(() => {
      expect(calls).toHaveLength(1);
    });
    analysisUpdated();
    analysisUpdated();
    analysisUpdated();
    expect(calls).toHaveLength(1);
    await act(async () => {
      calls[0]?.resolve(ready(resultFor(w)));
      await Promise.resolve();
    });
    await waitFor(() => {
      expect(calls).toHaveLength(2);
    });
    await act(async () => {
      calls[1]?.resolve(ready(resultFor(w)));
      await Promise.resolve();
    });
    expect(calls).toHaveLength(2);
  });

  it("out_of_step_refetches_once_then_errors", async () => {
    const w = win(10);
    // Rows that do not match the window's bars.
    fetchIndicators.mockImplementation(() =>
      Promise.resolve(ready(resultFor(w, 1000))),
    );
    const { result } = setup({ win: w });
    await waitFor(() => {
      expect(result.current.status).toBe("out_of_step");
    });
    expect(fetchIndicators).toHaveBeenCalledTimes(2);
    expect(result.current.result).toBeNull();
    expect(result.current.error?.message).toMatch(/out of step/i);
    // The chart reporting it (a second view of the same fault) does not loop.
    act(() => {
      result.current.onMisaligned();
    });
    expect(fetchIndicators).toHaveBeenCalledTimes(2);
  });

  it("shows the engine's message and hint when a request is refused", async () => {
    const refusal = new EngineApiError(
      422,
      "analysis.bad_params",
      "That setting is not allowed.",
      "Choose a smaller period.",
    );
    fetchIndicators.mockRejectedValue(refusal);
    const { result } = setup();
    await waitFor(() => {
      expect(result.current.status).toBe("error");
    });
    expect(result.current.error).toBe(refusal);
    expect(result.current.result).toBeNull();

    // Try again.
    fetchIndicators.mockResolvedValue(ready(resultFor(win(10))));
    act(() => {
      result.current.refetch();
    });
    await waitFor(() => {
      expect(result.current.status).toBe("idle");
    });
    expect(result.current.error).toBeNull();
  });

  it("does not report a cancelled request as an error", async () => {
    fetchIndicators.mockRejectedValue(new DOMException("x", "AbortError"));
    const { result } = setup();
    await waitFor(() => {
      expect(fetchIndicators).toHaveBeenCalled();
    });
    expect(result.current.status).not.toBe("error");
  });
});
