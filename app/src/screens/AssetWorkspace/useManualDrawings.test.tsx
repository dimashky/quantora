// @vitest-environment jsdom
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, renderHook, waitFor } from "@testing-library/react";
import type { ReactNode } from "react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { type ManualDrawing, useManualDrawings } from "./useManualDrawings";

const api = vi.hoisted(() => vi.fn());
vi.mock("../../engine/client", () => ({ api }));

const level: ManualDrawing = {
  id: "level-1",
  shape: "level",
  color: "cyan",
  label: "",
  anchors: [{ price: 42 }],
};

function setup() {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  const wrapper = ({ children }: { children: ReactNode }) => (
    <QueryClientProvider client={client}>{children}</QueryClientProvider>
  );
  return renderHook(
    ({ asset, ready }) => useManualDrawings(asset, "1h", String(asset), ready),
    {
      initialProps: { asset: 1, ready: true },
      wrapper,
    },
  );
}

beforeEach(() => {
  api.mockReset();
  api.mockResolvedValue([]);
});

describe("manual drawing scope", () => {
  it("clears the armed tool on a temporary chart switch and retains each visibility choice", async () => {
    const { result, rerender } = setup();
    await waitFor(() => {
      expect(result.current.canWrite).toBe(true);
    });
    act(() => {
      result.current.choose("trend");
    });
    expect(result.current.tool).toBe("trend");
    rerender({ asset: 1, ready: false });
    rerender({ asset: 1, ready: true });
    expect(result.current.tool).toBeNull();

    act(() => {
      result.current.toggleHidden();
    });
    rerender({ asset: 2, ready: true });
    expect(result.current.hidden).toBe(false);
    act(() => {
      result.current.toggleHidden();
    });
    rerender({ asset: 1, ready: true });
    expect(result.current.hidden).toBe(true);
  });

  it("retains a failed save while another asset saves, and retries the same drawing", async () => {
    api.mockImplementation(
      (
        method: string,
        _path: string,
        options: { path: { instrument_id: number } },
      ) => {
        if (method === "get") return Promise.resolve([]);
        if (options.path.instrument_id === 1)
          return Promise.reject(new Error("Save failed"));
        return Promise.resolve(level);
      },
    );
    const { result, rerender } = setup();
    await waitFor(() => {
      expect(result.current.canWrite).toBe(true);
    });
    act(() => {
      result.current.save(level, level.id);
    });
    await waitFor(() => {
      expect(result.current.error).toMatch(/could not be saved/);
    });
    expect(result.current.canWrite).toBe(false);

    rerender({ asset: 2, ready: true });
    await waitFor(() => {
      expect(result.current.canWrite).toBe(true);
    });
    act(() => {
      result.current.save(level, level.id);
    });
    await waitFor(() => {
      expect(result.current.items).toEqual([level]);
    });

    rerender({ asset: 1, ready: true });
    expect(result.current.error).toMatch(/could not be saved/);
    api.mockResolvedValueOnce(level);
    act(() => {
      result.current.retry();
    });
    await waitFor(() => {
      expect(result.current.items).toEqual([level]);
    });
    expect(api).toHaveBeenLastCalledWith(
      "put",
      expect.any(String),
      expect.objectContaining({
        path: { instrument_id: 1, drawing_id: level.id },
      }),
    );
    expect(result.current.error).toBeNull();
  });

  it("reloads the saved state when the result of a write is uncertain", async () => {
    let saved: ManualDrawing[] = [];
    api.mockImplementation((method: string) => {
      if (method === "get") return Promise.resolve(saved);
      saved = [level];
      return Promise.reject(new Error("Response lost"));
    });
    const { result } = setup();
    await waitFor(() => {
      expect(result.current.canWrite).toBe(true);
    });
    act(() => {
      result.current.save(level, level.id);
    });
    await waitFor(() => {
      expect(result.current.error).toMatch(/could not be saved/);
    });
    expect(result.current.items).toEqual([]);
    act(() => {
      result.current.dismissFailure?.();
    });
    await waitFor(() => {
      expect(result.current.error).toBeNull();
    });
    expect(result.current.items).toEqual([level]);
    expect(result.current.undo).toBeUndefined();
  });
});

describe("drawing edit history", () => {
  it("replays earlier geometry, retries a failed undo, and drops redo after a new edit", async () => {
    let stored: ManualDrawing | null = null;
    api.mockImplementation(
      (
        method: string,
        _path: string,
        options: { body: Omit<ManualDrawing, "id"> },
      ) => {
        if (method === "get") return Promise.resolve(stored ? [stored] : []);
        stored = method === "put" ? { id: level.id, ...options.body } : null;
        return Promise.resolve(stored);
      },
    );
    const { result } = setup();
    const moved = { ...level, anchors: [{ price: 75 }] };
    const labeled = { ...moved, label: "Retest" };
    const recolored = { ...moved, color: "purple" } as const;
    const expectDrawing = async (snapshot: ManualDrawing | null) => {
      await waitFor(() => {
        expect(result.current.canWrite).toBe(true);
        expect(result.current.items).toEqual(snapshot ? [snapshot] : []);
      });
    };

    await expectDrawing(null);
    act(() => {
      result.current.save(level, level.id);
    });
    await expectDrawing(level);
    act(() => {
      result.current.save(moved, level.id);
    });
    await expectDrawing(moved);
    act(() => {
      result.current.save(labeled, level.id);
    });
    await expectDrawing(labeled);

    api.mockRejectedValueOnce(new Error("Undo failed"));
    act(() => {
      result.current.undo?.();
    });
    await waitFor(() => {
      expect(result.current.error).toMatch(/could not be saved/);
    });
    expect(result.current.items).toEqual([labeled]);
    act(() => {
      result.current.retry();
    });
    await expectDrawing(moved);
    act(() => {
      result.current.undo?.();
    });
    await expectDrawing(level);
    act(() => {
      result.current.redo?.();
    });
    await expectDrawing(moved);

    act(() => {
      result.current.save(recolored, level.id);
    });
    await expectDrawing(recolored);
    expect(result.current.redo).toBeUndefined();
    act(() => {
      result.current.undo?.();
    });
    await expectDrawing(moved);
    act(() => {
      result.current.undo?.();
    });
    await expectDrawing(level);
    act(() => {
      result.current.undo?.();
    });
    await expectDrawing(null);
    expect(result.current.undo).toBeUndefined();
    act(() => {
      result.current.redo?.();
    });
    await expectDrawing(level);
  });
});
