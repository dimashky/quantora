import { QueryClient } from "@tanstack/react-query";
import {
  afterEach,
  beforeEach,
  describe,
  expect,
  it,
  type Mock,
  vi,
} from "vitest";

type Listener = (event: { payload: unknown }) => void;

const tauri = vi.hoisted(() => {
  const listeners = new Map<string, Listener>();
  return {
    listeners,
    isTauri: vi.fn(() => true),
    invoke: vi.fn(),
    unlisten: vi.fn(),
    listen: vi.fn((name: string, cb: Listener) => {
      listeners.set(name, cb);
      return Promise.resolve(tauri.unlisten);
    }),
  };
});
vi.mock("@tauri-apps/api/core", () => ({
  isTauri: tauri.isTauri,
  invoke: tauri.invoke,
}));
vi.mock("@tauri-apps/api/event", () => ({ listen: tauri.listen }));

import { useEngineStatus } from "../state/engineStatus";
import { useSystem } from "../state/system";
import { getConnection, invalidateConnection } from "./connection";
import { EventStream } from "./events";
import { MockWebSocket } from "./testing";
import { startEngineLifecycle, type StreamControl } from "./lifecycle";

function emit(payload: unknown): void {
  const cb = tauri.listeners.get("engine://state");
  if (!cb) throw new Error("not listening");
  cb({ payload });
}

let stream: StreamControl & {
  connect: Mock<() => void>;
  disconnect: Mock<() => void>;
};

beforeEach(() => {
  tauri.listeners.clear();
  tauri.isTauri.mockReturnValue(true);
  tauri.invoke.mockReset();
  tauri.unlisten.mockReset();
  invalidateConnection();
  useEngineStatus.getState().reset();
  useSystem.getState().reset();
  stream = { connect: vi.fn<() => void>(), disconnect: vi.fn<() => void>() };
});

afterEach(() => {
  vi.unstubAllEnvs();
});

describe("engine lifecycle in Tauri", () => {
  it("re-resolves the connection on every Ready (new port and token after a restart)", async () => {
    let n = 0;
    tauri.invoke.mockImplementation((cmd: string) => {
      if (cmd === "engine_state")
        return Promise.resolve({ state: "ready", port: 1000 });
      if (cmd === "engine_connection") {
        n += 1;
        return Promise.resolve({ port: 1000 + n, token: `t${String(n)}` });
      }
      return Promise.reject(new Error("unexpected"));
    });
    const stop = await startEngineLifecycle({ stream });
    expect(useEngineStatus.getState().status).toEqual({
      kind: "ready",
      port: 1000,
    });
    expect(stream.connect).toHaveBeenCalledTimes(1);

    emit({ state: "restarting", attempt: 1, in_ms: 250 });
    expect(useEngineStatus.getState().status.kind).toBe("restarting");
    expect(stream.disconnect).toHaveBeenCalledTimes(1);

    const { getConnection } = await import("./connection");
    const before = await getConnection();
    emit({ state: "starting" });
    emit({ state: "ready", port: 2000 });
    expect(stream.connect).toHaveBeenCalledTimes(2);
    const after = await getConnection();
    expect(after.token).not.toBe(before.token);

    stop();
    expect(tauri.unlisten).toHaveBeenCalled();
    expect(stream.disconnect).toHaveBeenCalled();
  });

  it("a second Ready on the same port reconnects the stream with the new token", async () => {
    let n = 0;
    tauri.invoke.mockImplementation((cmd: string) => {
      if (cmd === "engine_state")
        return Promise.resolve({ state: "ready", port: 1000 });
      n += 1;
      return Promise.resolve({ port: 1000, token: `token-${String(n)}` });
    });
    MockWebSocket.reset();
    const realStream = new EventStream({
      queryClient: new QueryClient(),
      getConnection,
      WebSocketImpl: MockWebSocket,
      requestFrame: () => 0,
      cancelFrame: () => undefined,
    });
    const stop = await startEngineLifecycle({ stream: realStream });
    await vi.waitFor(() => {
      expect(MockWebSocket.instances).toHaveLength(1);
    });
    expect(MockWebSocket.last().protocols).toEqual([
      "quantora.v1",
      "token.token-1",
    ]);
    emit({ state: "ready", port: 1000 });
    await vi.waitFor(() => {
      expect(MockWebSocket.instances).toHaveLength(2);
    });
    expect(MockWebSocket.instances[0]?.closedByClient).toBe(true);
    expect(MockWebSocket.last().protocols).toEqual([
      "quantora.v1",
      "token.token-2",
    ]);
    stop();
  });

  it("a restart clears telemetry that came from the old engine's live events", async () => {
    tauri.invoke.mockResolvedValue({ state: "ready", port: 1000 });
    const stop = await startEngineLifecycle({ stream });
    const system = useSystem.getState();
    system.setPressure({ state: "critical" });
    system.setMetrics({ cpu_pct: 90 });
    system.setTaskMessage("t1", "Syncing AAPL");
    system.addNotice({
      code: "x",
      level: "info",
      message: "Old engine",
      receivedAt: 1,
    });

    // The engine publishes `system.pressure` only on change: a dead engine's "critical"
    // must not outlive it.
    emit({ state: "restarting", attempt: 1, in_ms: 250 });
    expect(useSystem.getState()).toMatchObject({
      pressure: null,
      metrics: null,
      notices: [],
      taskMessages: {},
    });

    // And again for every other non-ready state.
    for (const state of [
      { state: "starting" },
      { state: "failed", error: null },
      { state: "stopped" },
    ]) {
      useSystem.getState().setPressure({ state: "elevated" });
      emit(state);
      expect(useSystem.getState().pressure).toBeNull();
    }
    stop();
  });

  it("a state event that lands before the initial engine_state reply wins over it", async () => {
    // The shell read Starting for the invoke, then emitted Ready; the event arrives first.
    let reply: (value: unknown) => void = () => undefined;
    tauri.invoke.mockImplementation(
      () =>
        new Promise((resolve) => {
          reply = resolve;
        }),
    );
    const started = startEngineLifecycle({ stream });
    await vi.waitFor(() => {
      expect(tauri.invoke).toHaveBeenCalledWith("engine_state");
    });
    emit({ state: "ready", port: 1000 });
    reply({ state: "starting" });
    const stop = await started;
    expect(useEngineStatus.getState().status).toEqual({
      kind: "ready",
      port: 1000,
    });
    expect(stream.connect).toHaveBeenCalledTimes(1);
    expect(stream.disconnect).not.toHaveBeenCalled();
    stop();
  });

  it("the initial engine_state reply applies when no event came first", async () => {
    tauri.invoke.mockResolvedValue({ state: "ready", port: 1000 });
    const stop = await startEngineLifecycle({ stream });
    expect(useEngineStatus.getState().status).toEqual({
      kind: "ready",
      port: 1000,
    });
    expect(stream.connect).toHaveBeenCalledTimes(1);
    stop();
  });

  it("ignores a malformed shell event", async () => {
    tauri.invoke.mockResolvedValue({ state: "starting" });
    const stop = await startEngineLifecycle({ stream });
    emit({ state: "nonsense" });
    expect(useEngineStatus.getState().status).toEqual({ kind: "starting" });
    expect(stream.connect).not.toHaveBeenCalled();
    stop();
  });
});

describe("engine lifecycle in the dev-web harness", () => {
  it("is ready at once and connects the stream", async () => {
    tauri.isTauri.mockReturnValue(false);
    vi.stubEnv(
      "VITE_QUANTORA_DEV_CONNECTION",
      JSON.stringify({
        baseUrl: "http://127.0.0.1:9",
        wsUrl: "ws://127.0.0.1:9/events",
        token: "x",
      }),
    );
    const stop = await startEngineLifecycle({ stream });
    expect(useEngineStatus.getState().status).toEqual({
      kind: "ready",
      port: 9,
    });
    expect(stream.connect).toHaveBeenCalledTimes(1);
    expect(tauri.listen).not.toHaveBeenCalled();
    stop();
  });

  it("a bad harness connection is fatal, with a plain message", async () => {
    tauri.isTauri.mockReturnValue(false);
    vi.stubEnv("VITE_QUANTORA_DEV_CONNECTION", "{nope");
    const stop = await startEngineLifecycle({ stream });
    const status = useEngineStatus.getState().status;
    expect(status.kind).toBe("fatal");
    expect(stream.connect).not.toHaveBeenCalled();
    stop();
  });
});
