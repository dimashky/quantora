// @vitest-environment jsdom
import { act, cleanup, renderHook } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";

import { useEngineStatus } from "../../state/engineStatus";
import { useLiveCandle } from "./liveCandle";

vi.mock("../../engine/connection", () => ({
  getConnection: () =>
    Promise.resolve({
      wsUrl: "ws://127.0.0.1:3000/events",
      token: "test-token",
    }),
}));

const sockets: TestSocket[] = [];
class TestSocket {
  onmessage: ((event: { data: string }) => void) | null = null;
  onclose: ((event: { code: number }) => void) | null = null;
  close = vi.fn();
  constructor(
    public url: URL,
    public protocols: string[],
  ) {
    sockets.push(this);
  }
}

const time = Date.UTC(2026, 11, 10);
const frame = JSON.stringify({
  feed: "binance",
  status: "live",
  observed_at: time + 1000,
  price: 123,
  price_ts: null,
  closed_ts: time - 60_000,
  reason: null,
  candle: {
    ts: time,
    end_ts: time + 60_000,
    open: 122,
    high: 124,
    low: 121,
    close: 123,
  },
});

beforeEach(() => {
  sockets.length = 0;
  vi.stubGlobal("WebSocket", TestSocket);
  useEngineStatus.getState().applyShellState({ kind: "ready", port: 3000 });
});

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
  useEngineStatus.getState().reset();
});

it("closes and clears the feed while hidden and opens a fresh socket on return", async () => {
  const visibility = vi.spyOn(document, "visibilityState", "get");
  visibility.mockReturnValue("visible");
  const { result } = renderHook(() =>
    useLiveCandle(
      { instrumentId: 1, tf: "1m", source: "binance" },
      "all",
      "sync",
    ),
  );
  await act(() => Promise.resolve());
  act(() => {
    sockets[0]?.onmessage?.({ data: frame });
  });
  expect(result.current?.price).toBe(123);

  visibility.mockReturnValue("hidden");
  act(() => {
    document.dispatchEvent(new Event("visibilitychange"));
  });
  expect(result.current).toBeNull();
  expect(sockets[0]?.close).toHaveBeenCalledOnce();

  visibility.mockReturnValue("visible");
  await act(() => {
    document.dispatchEvent(new Event("visibilitychange"));
    return Promise.resolve();
  });
  expect(sockets).toHaveLength(2);
  expect(result.current).toBeNull();
});

it("clears the preview on selection change and ignores the departed socket", async () => {
  const { result, rerender } = renderHook(
    ({ id, mode }) =>
      useLiveCandle(
        { instrumentId: id, tf: "1m", source: "binance" },
        "all",
        mode,
      ),
    { initialProps: { id: 1, mode: "sync" } },
  );
  await act(() => Promise.resolve());
  const first = sockets[0];
  if (first === undefined) throw new Error("Expected the chart's live socket");
  expect(first.url.pathname).toBe("/live-candle");
  expect(first.protocols).toEqual(["quantora.v1", "token.test-token"]);
  const lateMessage = first.onmessage;
  act(() => lateMessage?.({ data: frame }));
  expect(result.current?.price).toBe(123);

  rerender({ id: 2, mode: "sync" });
  await act(() => Promise.resolve());
  expect(first.close).toHaveBeenCalledOnce();
  expect(sockets[1]?.url.searchParams.get("instrument_id")).toBe("2");
  act(() => lateMessage?.({ data: frame }));
  expect(result.current?.price ?? null).toBeNull();
  rerender({ id: 2, mode: "offline" });
  expect(sockets[1]?.close).toHaveBeenCalledOnce();
  expect(result.current).toBeNull();
});

it("accepts delayed SIP and IEX on the same stock subscription", async () => {
  const { result } = renderHook(() =>
    useLiveCandle(
      { instrumentId: 3, tf: "1m", source: "alpaca" },
      "all",
      "sync",
    ),
  );
  await act(() => Promise.resolve());
  const update = (feed: string) => {
    act(() => {
      sockets[0]?.onmessage?.({
        data: JSON.stringify({ ...(JSON.parse(frame) as object), feed }),
      });
    });
  };
  update("alpaca_delayed_sip");
  expect(result.current?.feed).toBe("alpaca_delayed_sip");
  update("alpaca_iex");
  expect(result.current?.feed).toBe("alpaca_iex");
  expect(sockets).toHaveLength(1);
});
