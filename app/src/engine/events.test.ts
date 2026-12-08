import { QueryClient } from "@tanstack/react-query";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { useEngineStatus } from "../state/engineStatus";
import { useSystem } from "../state/system";
import type { EngineConnection } from "./connection";
import { EngineUnavailable } from "./errors";
import {
  EventStream,
  FALLBACK_FLUSH_MS,
  MAX_PENDING,
  applyEvent,
  onDataUpdated,
  reconnectDelay,
} from "./events";
import { queryKeys, type TaskRecord } from "./queries";
import { ManualFrames, MockWebSocket } from "./testing";

const TOKEN = "tok-SECRET-feedface";
const CONN: EngineConnection = {
  baseUrl: "http://127.0.0.1:4000",
  wsUrl: "ws://127.0.0.1:4000/events",
  token: TOKEN,
};

function task(
  id: string,
  state: TaskRecord["state"],
  progress = 0,
): TaskRecord {
  return {
    id,
    state,
    progress,
    type: "sync_bars",
    priority: "background",
    params: {},
    notes: [],
    error: null,
    created_at: 1,
    started_at: null,
    finished_at: null,
  };
}

let frames: ManualFrames;
let queryClient: QueryClient;
let getConnection: ReturnType<typeof vi.fn<() => Promise<EngineConnection>>>;

function makeStream(random = () => 0): EventStream {
  return new EventStream({
    queryClient,
    getConnection,
    WebSocketImpl: MockWebSocket,
    requestFrame: frames.request,
    cancelFrame: frames.cancel,
    random,
  });
}

/** Let the connection promise resolve so the socket gets created. */
async function settle(): Promise<void> {
  await vi.advanceTimersByTimeAsync(0);
}

beforeEach(() => {
  vi.useFakeTimers();
  MockWebSocket.reset();
  frames = new ManualFrames();
  queryClient = new QueryClient();
  getConnection = vi.fn(() => Promise.resolve(CONN));
  useEngineStatus.getState().reset();
  useSystem.getState().reset();
});

afterEach(() => {
  vi.useRealTimers();
  vi.restoreAllMocks();
});

describe("EventStream", () => {
  it("connects with the quantora.v1 and token protocols, never the token in the URL", async () => {
    const stream = makeStream();
    stream.connect();
    await settle();
    const ws = MockWebSocket.last();
    expect(ws.url).toBe("ws://127.0.0.1:4000/events");
    expect(ws.url).not.toContain(TOKEN);
    expect(ws.protocols).toEqual(["quantora.v1", `token.${TOKEN}`]);
    expect(useEngineStatus.getState().stream).toBe("connecting");
    ws.open();
    expect(useEngineStatus.getState().stream).toBe("open");
    stream.disconnect();
  });

  it("events batched per frame", async () => {
    const stream = makeStream();
    stream.connect();
    await settle();
    const ws = MockWebSocket.last();
    ws.open();
    const metrics = (n: number) => ({
      type: "system.metrics",
      data: { footprint_bytes: n },
    });
    ws.send(metrics(1));
    ws.send(metrics(2));
    ws.send({ type: "system.pressure", data: { state: "elevated" } });
    ws.sendRaw("not json");
    expect(frames.requested).toBe(1);
    expect(useSystem.getState().metrics).toBeNull();
    frames.flush();
    expect(useSystem.getState().metrics).toEqual({ footprint_bytes: 2 });
    expect(useSystem.getState().pressure).toEqual({ state: "elevated" });
    ws.send(metrics(3));
    expect(frames.requested).toBe(2);
    frames.flush();
    expect(useSystem.getState().metrics).toEqual({ footprint_bytes: 3 });
    stream.disconnect();
  });

  it("4401 does not reconnect", async () => {
    const stream = makeStream();
    stream.connect();
    await settle();
    MockWebSocket.last().serverClose(4401);
    await vi.advanceTimersByTimeAsync(60_000);
    expect(MockWebSocket.instances).toHaveLength(1);
    const status = useEngineStatus.getState().status;
    expect(status.kind).toBe("fatal");
    expect(status.kind === "fatal" && status.message).toMatch(/\w/);
    expect(JSON.stringify(status)).not.toContain(TOKEN);
  });

  it("4403 does not reconnect either", async () => {
    const stream = makeStream();
    stream.connect();
    await settle();
    MockWebSocket.last().serverClose(4403);
    await vi.advanceTimersByTimeAsync(60_000);
    expect(MockWebSocket.instances).toHaveLength(1);
    expect(useEngineStatus.getState().status.kind).toBe("fatal");
  });

  it("1013 reconnects and invalidates all queries", async () => {
    const invalidate = vi.spyOn(queryClient, "invalidateQueries");
    queryClient.setQueryData(queryKeys.settings(), { theme: "dark" });
    const stream = makeStream();
    stream.connect();
    await settle();
    MockWebSocket.last().open();
    // The first open refetches too: events may have been missed before it.
    expect(invalidate).toHaveBeenCalledTimes(1);
    queryClient.setQueryData(queryKeys.settings(), { theme: "dark" });

    MockWebSocket.last().serverClose(1013);
    expect(useEngineStatus.getState().stream).toBe("closed");
    await vi.advanceTimersByTimeAsync(249);
    expect(MockWebSocket.instances).toHaveLength(1);
    await vi.advanceTimersByTimeAsync(1);
    expect(MockWebSocket.instances).toHaveLength(2);
    MockWebSocket.last().open();
    expect(invalidate).toHaveBeenCalledTimes(2);
    expect(invalidate).toHaveBeenLastCalledWith();
    expect(queryClient.getQueryState(queryKeys.settings())?.isInvalidated).toBe(
      true,
    );
    stream.disconnect();
  });

  it("first socket open after Ready does not refetch fresh queries", async () => {
    vi.setSystemTime(10_000);
    queryClient.setQueryData(queryKeys.hardware(), { stale: true });
    vi.setSystemTime(12_000);
    const stream = makeStream();
    stream.connect(); // the Ready moment
    await settle();
    vi.setSystemTime(12_500);
    queryClient.setQueryData(queryKeys.settings(), { theme: "dark" });
    MockWebSocket.last().open();
    expect(queryClient.getQueryState(queryKeys.settings())?.isInvalidated).toBe(
      false,
    );
    expect(queryClient.getQueryState(queryKeys.hardware())?.isInvalidated).toBe(
      true,
    );

    // A reconnect after a dropped socket refetches everything.
    MockWebSocket.last().serverClose(1013);
    await vi.advanceTimersByTimeAsync(250);
    MockWebSocket.last().open();
    expect(queryClient.getQueryState(queryKeys.settings())?.isInvalidated).toBe(
      true,
    );
    stream.disconnect();
  });

  it("a close clears live pressure and metrics so /system/status takes over", async () => {
    vi.setSystemTime(10_000);
    const stream = makeStream();
    stream.connect();
    await settle();
    const ws = MockWebSocket.last();
    ws.open();
    expect(useEngineStatus.getState().openedAt).toBe(10_000);
    ws.send({ type: "system.pressure", data: { state: "elevated" } });
    ws.send({ type: "system.metrics", data: { cpu_pct: 50 } });
    ws.send({
      type: "engine.notice",
      data: { code: "x", level: "info", message: "Kept" },
    });
    frames.flush();
    expect(useSystem.getState().pressure).toEqual({ state: "elevated" });

    // The engine publishes pressure only on change: a change missed while the socket is
    // down must not leave the dropped socket's "elevated" showing as live.
    ws.serverClose(1013);
    expect(useSystem.getState()).toMatchObject({
      pressure: null,
      metrics: null,
    });
    expect(useSystem.getState().notices).toHaveLength(1);
    expect(useEngineStatus.getState().openedAt).toBeNull();

    vi.setSystemTime(20_000);
    await vi.advanceTimersByTimeAsync(250);
    MockWebSocket.last().open();
    expect(useEngineStatus.getState().openedAt).toBe(20_250);
    useSystem.getState().setPressure({ state: "normal" });
    stream.disconnect();
    expect(useSystem.getState().pressure).toBeNull();
  });

  it("an unexpected close (1006) reconnects too", async () => {
    const stream = makeStream();
    stream.connect();
    await settle();
    MockWebSocket.last().serverClose(1006);
    await vi.advanceTimersByTimeAsync(250);
    expect(MockWebSocket.instances).toHaveLength(2);
    stream.disconnect();
  });

  it("keeps retrying with backoff while the engine is unreachable", async () => {
    getConnection.mockImplementation(() =>
      Promise.reject(new EngineUnavailable()),
    );
    const stream = makeStream();
    stream.connect();
    await settle();
    expect(getConnection).toHaveBeenCalledTimes(1);
    await vi.advanceTimersByTimeAsync(250);
    expect(getConnection).toHaveBeenCalledTimes(2);
    getConnection.mockImplementation(() => Promise.resolve(CONN));
    await vi.advanceTimersByTimeAsync(500);
    expect(MockWebSocket.instances).toHaveLength(1);
    stream.disconnect();
  });

  it("disconnect() stops reconnecting and closes the socket", async () => {
    const stream = makeStream();
    stream.connect();
    await settle();
    const ws = MockWebSocket.last();
    stream.disconnect();
    expect(ws.closedByClient).toBe(true);
    ws.serverClose(1006);
    await vi.advanceTimersByTimeAsync(60_000);
    expect(MockWebSocket.instances).toHaveLength(1);
  });

  it("data.updated invalidates coverage and issues for that dataset", async () => {
    const keys = {
      match: queryKeys.bars({ instrument_id: 1, tf: "1m", source: "binance" }),
      matchWindow: queryKeys.bars({
        instrument_id: 1,
        tf: "1m",
        source: "binance",
        before: 5,
      }),
      primary: queryKeys.bars({ instrument_id: 1, tf: "1m" }),
      otherSource: queryKeys.bars({
        instrument_id: 1,
        tf: "1m",
        source: "import:a.csv",
      }),
      otherTf: queryKeys.bars({
        instrument_id: 1,
        tf: "5m",
        source: "binance",
      }),
      otherInstrument: queryKeys.bars({
        instrument_id: 2,
        tf: "1m",
        source: "binance",
      }),
      tasks: queryKeys.tasks.list(),
      coverage: queryKeys.coverage(1),
      coverageAll: queryKeys.coverage(),
      otherCoverage: queryKeys.coverage(2),
      coverageList: queryKeys.coverageList({ limit: 500, offset: 0 }),
      issues: queryKeys.issues({
        instrument_id: 1,
        tf: "1m",
        source: "binance",
        limit: 50,
      }),
      issuesAll: queryKeys.issues({ limit: 100 }),
      issuesInstrument: queryKeys.issues({ instrument_id: 1 }),
      otherIssues: queryKeys.issues({
        instrument_id: 1,
        tf: "5m",
        source: "binance",
      }),
    };
    const heard: unknown[] = [];
    const stop = onDataUpdated((e) => heard.push(e));
    const stream = makeStream();
    stream.connect();
    await settle();
    MockWebSocket.last().open();
    for (const key of Object.values(keys))
      queryClient.setQueryData(key, "cached");
    MockWebSocket.last().send({
      type: "data.updated",
      data: {
        instrument_id: 1,
        tf: "1m",
        source: "binance",
        start_ts: 0,
        end_ts: 10,
      },
    });
    frames.flush();
    const invalidated = Object.fromEntries(
      Object.entries(keys).map(([name, key]) => [
        name,
        queryClient.getQueryState(key)?.isInvalidated ?? false,
      ]),
    );
    expect(invalidated).toEqual({
      match: true,
      matchWindow: true,
      // A read without a source uses the primary dataset, which may be this one.
      primary: true,
      otherSource: false,
      otherTf: false,
      otherInstrument: false,
      tasks: false,
      coverage: true,
      coverageAll: true,
      otherCoverage: false,
      // Data's coverage table: any dataset's counts and span may have changed.
      coverageList: true,
      issues: true,
      issuesAll: true,
      issuesInstrument: true,
      otherIssues: false,
    });
    // The open chart refreshes the bars itself: no matching bar query is refetched.
    expect(
      queryClient
        .getQueryCache()
        .findAll({ queryKey: ["bars"] })
        .every((q) => q.state.fetchStatus === "idle"),
    ).toBe(true);
    expect(heard).toEqual([
      {
        instrument_id: 1,
        tf: "1m",
        source: "binance",
        start_ts: 0,
        end_ts: 10,
      },
    ]);
    stop();
    stream.disconnect();
  });

  it("task.state and task.progress update the task caches", async () => {
    const stream = makeStream();
    stream.connect();
    await settle();
    const ws = MockWebSocket.last();
    ws.open();
    queryClient.setQueryData(
      queryKeys.tasks.detail("t1"),
      task("t1", "queued"),
    );
    queryClient.setQueryData(queryKeys.tasks.list(), {
      items: [task("t0", "completed"), task("t1", "queued")],
      total: 2,
    });
    queryClient.setQueryData(queryKeys.tasks.list({ state: ["queued"] }), {
      items: [task("t1", "queued")],
      total: 1,
    });
    ws.send({ type: "task.state", data: task("t1", "running", 0.1) });
    ws.send({
      type: "task.progress",
      data: { id: "t1", progress: 0.5, message: "Page 3" },
    });
    frames.flush();

    expect(
      queryClient.getQueryData<TaskRecord>(queryKeys.tasks.detail("t1")),
    ).toMatchObject({
      state: "running",
      progress: 0.5,
    });
    const all = queryClient.getQueryData<{ items: TaskRecord[] }>(
      queryKeys.tasks.list(),
    );
    expect(all?.items.map((t) => [t.id, t.state, t.progress])).toEqual([
      ["t0", "completed", 0],
      ["t1", "running", 0.5],
    ]);
    expect(
      queryClient.getQueryState(queryKeys.tasks.list())?.isInvalidated,
    ).toBe(false);
    // A filtered list may no longer hold the task: refetch it.
    expect(
      queryClient.getQueryState(queryKeys.tasks.list({ state: ["queued"] }))
        ?.isInvalidated,
    ).toBe(true);
    expect(useSystem.getState().taskMessages).toEqual({ t1: "Page 3" });

    ws.send({ type: "task.state", data: task("t9", "queued") });
    frames.flush();
    // A task no list holds yet: the lists refetch.
    expect(
      queryClient.getQueryState(queryKeys.tasks.list())?.isInvalidated,
    ).toBe(true);
    stream.disconnect();
  });

  it("a finished symbol-list fetch refreshes the providers' counts", async () => {
    const stream = makeStream();
    stream.connect();
    await settle();
    const ws = MockWebSocket.last();
    ws.open();
    queryClient.setQueryData(queryKeys.providers(), []);
    const fetch = (state: TaskRecord["state"]): TaskRecord => ({
      ...task("r1", state),
      type: "refresh_symbol_universe",
    });
    ws.send({ type: "task.state", data: fetch("running") });
    frames.flush();
    expect(
      queryClient.getQueryState(queryKeys.providers())?.isInvalidated,
    ).toBe(false);
    ws.send({ type: "task.state", data: fetch("completed") });
    frames.flush();
    expect(
      queryClient.getQueryState(queryKeys.providers())?.isInvalidated,
    ).toBe(true);
    stream.disconnect();
  });

  it("engine.notice is kept for the UI", async () => {
    const stream = makeStream();
    stream.connect();
    await settle();
    MockWebSocket.last().send({
      type: "engine.notice",
      data: {
        code: "network.mode_changed",
        level: "info",
        message: "Quantora is now offline.",
      },
    });
    frames.flush();
    expect(useSystem.getState().notices.map((n) => n.message)).toEqual([
      "Quantora is now offline.",
    ]);
    stream.disconnect();
  });

  it("an open socket resets the backoff only after it has stayed up 5 s", async () => {
    const stream = makeStream(() => 1); // no jitter: delays are the ceiling
    stream.connect();
    await settle();
    const reconnectAfter = async (ms: number) => {
      const before = MockWebSocket.instances.length;
      await vi.advanceTimersByTimeAsync(ms - 1);
      expect(MockWebSocket.instances).toHaveLength(before);
      await vi.advanceTimersByTimeAsync(1);
      expect(MockWebSocket.instances).toHaveLength(before + 1);
    };
    MockWebSocket.last().open();
    MockWebSocket.last().serverClose(1013);
    await reconnectAfter(250);
    MockWebSocket.last().open();
    MockWebSocket.last().serverClose(1013); // at once: keeps backing off
    await reconnectAfter(500);
    MockWebSocket.last().open();
    await vi.advanceTimersByTimeAsync(4999);
    MockWebSocket.last().serverClose(1013);
    await reconnectAfter(1000);
    MockWebSocket.last().open();
    await vi.advanceTimersByTimeAsync(5000); // stable: backoff resets
    MockWebSocket.last().serverClose(1013);
    await reconnectAfter(250);
    stream.disconnect();
  });

  it("teardown drops queued events", async () => {
    const stream = makeStream();
    stream.connect();
    await settle();
    MockWebSocket.last().open();
    MockWebSocket.last().send({
      type: "system.metrics",
      data: { footprint_bytes: 1 },
    });
    expect(stream.pendingCount).toBe(1);
    stream.disconnect();
    expect(stream.pendingCount).toBe(0);
    frames.flush();
    await vi.advanceTimersByTimeAsync(1000);
    expect(useSystem.getState().metrics).toBeNull();
  });

  it("an old socket's queued events never apply once it has closed, except notices", async () => {
    const stream = makeStream();
    stream.connect();
    await settle();
    const old = MockWebSocket.last();
    old.open();
    // Queued, but the window gets no frame before the socket drops.
    old.send({ type: "task.state", data: task("t1", "running", 0.4) });
    old.send({ type: "system.pressure", data: { state: "elevated" } });
    old.send({
      type: "engine.notice",
      data: { code: "x", level: "info", message: "Sync paused" },
    });
    old.serverClose(1013);
    // The fallback flush runs before the reconnect: the seq filter must drop the old
    // socket's replayable events (the reopen refetches them) but keep its notice.
    await vi.advanceTimersByTimeAsync(FALLBACK_FLUSH_MS);
    expect(stream.pendingCount).toBe(0);
    expect(
      queryClient.getQueryData<TaskRecord>(queryKeys.tasks.detail("t1")),
    ).toBeUndefined();
    expect(useSystem.getState().pressure).toBeNull();
    expect(useSystem.getState().notices.map((n) => n.message)).toEqual([
      "Sync paused",
    ]);

    const fresh = MockWebSocket.last();
    expect(fresh).not.toBe(old);
    fresh.open();
    // The post-reconnect refetch brings the truth; the old frame callback finds nothing.
    queryClient.setQueryData(
      queryKeys.tasks.detail("t1"),
      task("t1", "interrupted"),
    );
    frames.flush();
    await vi.advanceTimersByTimeAsync(1000);
    expect(
      queryClient.getQueryData<TaskRecord>(queryKeys.tasks.detail("t1"))?.state,
    ).toBe("interrupted");
    stream.disconnect();
  });

  it("without animation frames, events still flush and the queue stays bounded", async () => {
    const stream = new EventStream({
      queryClient,
      getConnection,
      WebSocketImpl: MockWebSocket,
      requestFrame: () => 0, // a hidden window: frames never come
      cancelFrame: () => undefined,
      random: () => 0,
    });
    stream.connect();
    await settle();
    const ws = MockWebSocket.last();
    ws.open();
    for (let i = 1; i <= 5000; i++) {
      ws.send({ type: "system.metrics", data: { footprint_bytes: i } });
      ws.send({ type: "system.pressure", data: { state: "normal", i } });
      ws.send({
        type: "task.progress",
        data: {
          id: `t${String(i % 3)}`,
          progress: i / 5000,
          message: `m${String(i)}`,
        },
      });
    }
    expect(stream.pendingCount).toBe(5); // metrics, pressure, one progress per task
    await vi.advanceTimersByTimeAsync(FALLBACK_FLUSH_MS);
    expect(stream.pendingCount).toBe(0);
    expect(useSystem.getState().metrics).toEqual({ footprint_bytes: 5000 });
    expect(useSystem.getState().taskMessages).toMatchObject({ t2: "m5000" });
    stream.disconnect();
  });

  it("a queue of distinct events past the cap is dropped and everything refetched", async () => {
    const stream = new EventStream({
      queryClient,
      getConnection,
      WebSocketImpl: MockWebSocket,
      requestFrame: () => 0,
      cancelFrame: () => undefined,
    });
    stream.connect();
    await settle();
    const ws = MockWebSocket.last();
    ws.open();
    const invalidate = vi.spyOn(queryClient, "invalidateQueries");
    for (let i = 0; i <= MAX_PENDING; i++) {
      ws.send({
        type: "data.updated",
        data: {
          instrument_id: i,
          tf: "1m",
          source: "x",
          start_ts: 0,
          end_ts: 1,
        },
      });
    }
    expect(stream.pendingCount).toBe(0);
    expect(invalidate).toHaveBeenCalledWith();
    stream.disconnect();
  });

  it("a queue overflow keeps engine notices, which no refetch can bring back", async () => {
    const stream = new EventStream({
      queryClient,
      getConnection,
      WebSocketImpl: MockWebSocket,
      requestFrame: () => 0,
      cancelFrame: () => undefined,
    });
    stream.connect();
    await settle();
    const ws = MockWebSocket.last();
    ws.open();
    const invalidate = vi.spyOn(queryClient, "invalidateQueries");
    ws.send({
      type: "engine.notice",
      data: { code: "sync.paused", level: "warning", message: "Sync paused" },
    });
    // The notice plus MAX_PENDING distinct events: one past the cap.
    for (let i = 0; i < MAX_PENDING; i++) {
      ws.send({
        type: "data.updated",
        data: {
          instrument_id: i,
          tf: "1m",
          source: "x",
          start_ts: 0,
          end_ts: 1,
        },
      });
    }
    expect(invalidate).toHaveBeenCalledWith();
    expect(stream.pendingCount).toBe(1);
    await vi.advanceTimersByTimeAsync(FALLBACK_FLUSH_MS);
    expect(useSystem.getState().notices.map((n) => n.message)).toEqual([
      "Sync paused",
    ]);
    stream.disconnect();
  });

  it("the fallback flush cancels the pending animation frame", async () => {
    const stream = makeStream();
    stream.connect();
    await settle();
    const ws = MockWebSocket.last();
    ws.open();
    ws.send({ type: "system.metrics", data: { footprint_bytes: 1 } });
    expect(frames.pending).toBe(1);
    await vi.advanceTimersByTimeAsync(FALLBACK_FLUSH_MS);
    expect(useSystem.getState().metrics).toEqual({ footprint_bytes: 1 });
    expect(frames.pending).toBe(0);
    stream.disconnect();
  });

  it("teardown cancels the pending frame and fallback timer", async () => {
    const stream = makeStream();
    stream.connect();
    await settle();
    MockWebSocket.last().open();
    MockWebSocket.last().send({
      type: "system.metrics",
      data: { footprint_bytes: 1 },
    });
    expect(frames.pending).toBe(1);
    expect(vi.getTimerCount()).toBeGreaterThan(0);
    stream.disconnect();
    expect(frames.pending).toBe(0);
    expect(vi.getTimerCount()).toBe(0);
  });
});

describe("applyEvent", () => {
  it("refetches models when a model changes state", () => {
    const spy = vi.spyOn(queryClient, "invalidateQueries");
    applyEvent(queryClient, {
      type: "model.state",
      data: { id: "kronos-base", state: "ready" },
    });
    expect(spy).toHaveBeenCalledWith({ queryKey: queryKeys.models() });
  });
});

describe("reconnectDelay", () => {
  it("grows from 250 ms and is capped at 5 s, with jitter", () => {
    const max = [0, 1, 2, 3, 4, 5, 6, 10].map((n) =>
      reconnectDelay(n, () => 1),
    );
    expect(max).toEqual([250, 500, 1000, 2000, 4000, 5000, 5000, 5000]);
    const min = [0, 1, 2, 6].map((n) => reconnectDelay(n, () => 0));
    expect(min).toEqual([250, 250, 500, 2500]);
    for (let n = 0; n < 12; n++) {
      const d = reconnectDelay(n, Math.random);
      expect(d).toBeGreaterThanOrEqual(250);
      expect(d).toBeLessThanOrEqual(5000);
    }
  });
});
