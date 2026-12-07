// @vitest-environment jsdom
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, cleanup, renderHook, waitFor } from "@testing-library/react";
import type { ReactNode } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { queryKeys } from "../../engine/queries";
import { useEngineStatus } from "../../state/engineStatus";
import { CONFIG, detail, task } from "./fixtures";
import type { ScanRunDetail } from "./fixtures";
import { useScan } from "./useScan";

const api = vi.hoisted(() => vi.fn());
vi.mock("../../engine/client", () => ({ api }));

interface Pending {
  runId: number;
  signal: AbortSignal;
  resolve: (d: ScanRunDetail) => void;
}

/** Run-detail requests wait for the test to answer them; everything else is quiet. */
function deferredRuns() {
  const pending: Pending[] = [];
  api.mockImplementation(
    (
      _m: string,
      path: string,
      o: { path?: { run_id: number }; signal: AbortSignal },
    ) => {
      if (path === "/analysis/scan/runs/{run_id}")
        return new Promise<ScanRunDetail>((resolve) => {
          pending.push({
            runId: o.path?.run_id ?? 0,
            signal: o.signal,
            resolve,
          });
        });
      if (path === "/tasks") return Promise.resolve({ items: [], total: 0 });
      return Promise.resolve([]);
    },
  );
  return pending;
}

function wrapper() {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const Wrapper = ({ children }: { children: ReactNode }) => (
    <QueryClientProvider client={qc}>{children}</QueryClientProvider>
  );
  return { qc, Wrapper };
}

beforeEach(() => {
  api.mockReset();
  useEngineStatus.getState().reset();
  act(() => {
    useEngineStatus.getState().applyShellState({ kind: "ready", port: 7 });
  });
});
afterEach(cleanup);

const noteOf = (r: { current: ReturnType<typeof useScan> }) =>
  r.current.view.state === "ready" ? r.current.view.detail.notes[0] : null;

describe("useScan", () => {
  it("useScan ignores stale responses", async () => {
    const pending = deferredRuns();
    const { Wrapper } = wrapper();
    const { result } = renderHook(() => useScan(), { wrapper: Wrapper });
    act(() => {
      result.current.open(1);
    });
    act(() => {
      result.current.open(2);
    });
    // Back to the first run: a new request, waiting for its own answer.
    act(() => {
      result.current.open(1);
    });
    expect(pending).toHaveLength(3);
    expect(pending[0]?.signal.aborted).toBe(true);
    expect(pending[1]?.signal.aborted).toBe(true);
    expect(result.current.view).toEqual({ state: "loading", runId: 1 });
    // The first request's answer lands now that the key is the first key again: it is
    // not this request's answer, so it is dropped.
    await act(async () => {
      pending[0]?.resolve(detail(1, { notes: ["first request"] }));
      await Promise.resolve();
    });
    expect(result.current.view.state).toBe("loading");
    // So is the answer for the other run.
    await act(async () => {
      pending[1]?.resolve(detail(2, { notes: ["other run"] }));
      await Promise.resolve();
    });
    expect(result.current.view.state).toBe("loading");
    act(() => pending[2]?.resolve(detail(1, { notes: ["current request"] })));
    await waitFor(() => {
      expect(result.current.view.state).toBe("ready");
    });
    expect(noteOf(result)).toBe("current request");
  });

  it("starts a scan, follows its task and opens the run when it completes", async () => {
    api.mockImplementation((m: string, path: string) => {
      if (m === "post" && path === "/analysis/scan")
        return Promise.resolve({
          task_id: "t1",
          reused: false,
          resumed: false,
        });
      if (path === "/tasks/{task_id}") return Promise.resolve(task());
      if (path === "/tasks") return Promise.resolve({ items: [], total: 0 });
      if (path === "/analysis/scan/runs/{run_id}")
        return Promise.resolve(detail(7, { notes: ["run seven"] }));
      return Promise.resolve([]);
    });
    const { qc, Wrapper } = wrapper();
    const { result } = renderHook(() => useScan(), { wrapper: Wrapper });
    act(() => {
      result.current.start(CONFIG);
    });
    await waitFor(() => {
      expect(result.current.active).toBe(true);
    });
    expect(api).toHaveBeenCalledWith(
      "post",
      "/analysis/scan",
      expect.objectContaining({ body: CONFIG }),
    );
    // The engine's task.state event lands in the cache, as `applyEvent` does it.
    act(() => {
      qc.setQueryData(
        queryKeys.tasks.detail("t1"),
        task({ state: "completed", result: { run_id: 7 } }),
      );
    });
    await waitFor(() => {
      expect(noteOf(result)).toBe("run seven");
    });
    expect(result.current.active).toBe(false);
  });
});
