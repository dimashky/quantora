/**
 * The engine's `/events` WebSocket. Events (`{type, data}`) are queued and applied once per
 * animation frame. The token travels only as the `token.<t>` subprotocol.
 *
 * Close codes:
 * - 4401 (bad token) and 4403 (bad Origin) are final: no reconnect, `engineStatus.fatal`.
 * - 1013 (the engine asks us to reconnect) or any other close: reconnect after a jittered
 *   backoff (250 ms to 5 s) and, once open again, invalidate every query, since events may
 *   have been missed in between. Live pressure and metrics are cleared on every close, so
 *   the refetched `/system/status` takes over until the new socket sends its own.
 */

import type { QueryClient, QueryKey } from "@tanstack/react-query";

import { useEngineStatus } from "../state/engineStatus";
import { type Payload, useSystem } from "../state/system";
import type { EngineConnection } from "./connection";
import {
  type DatasetRef,
  isAnalysisQueryFor,
  isBarQueryFor,
  queryKeys,
  type TaskPage,
  type TaskRecord,
} from "./queries";

export const WS_PROTOCOL = "quantora.v1";
const CLOSE_UNAUTHORIZED = 4401;
const CLOSE_FORBIDDEN_ORIGIN = 4403;
const MIN_DELAY_MS = 250;
const MAX_DELAY_MS = 5000;

const FATAL_MESSAGES: Record<number, string> = {
  [CLOSE_UNAUTHORIZED]:
    "The Quantora engine did not accept this window's access token.",
  [CLOSE_FORBIDDEN_ORIGIN]:
    "The Quantora engine does not accept connections from this window.",
};

export interface EngineEvent {
  type: string;
  data: Payload;
}

/** The subset of the WebSocket API the stream uses. */
export interface SocketLike {
  onopen: ((ev: Event) => void) | null;
  onmessage: ((ev: MessageEvent) => void) | null;
  onclose: ((ev: Pick<CloseEvent, "code">) => void) | null;
  onerror: ((ev: Event) => void) | null;
  close: () => void;
}

export type SocketFactory = new (
  url: string,
  protocols: string[],
) => SocketLike;

export interface EventStreamDeps {
  queryClient: QueryClient;
  getConnection: () => Promise<EngineConnection>;
  WebSocketImpl?: SocketFactory;
  requestFrame?: (cb: FrameRequestCallback) => number;
  cancelFrame?: (id: number) => void;
  random?: () => number;
}

/** Backoff for reconnect `attempt` (0-based): doubles from 250 ms, capped at 5 s, jittered. */
export function reconnectDelay(attempt: number, random: () => number): number {
  const ceiling = Math.min(
    MAX_DELAY_MS,
    MIN_DELAY_MS * 2 ** Math.min(attempt, 16),
  );
  return Math.round(Math.max(MIN_DELAY_MS, ceiling * (0.5 + 0.5 * random())));
}

/** How often a hidden window (no animation frames) still applies queued events. */
export const FALLBACK_FLUSH_MS = 250;
/** An open socket that lasts this long resets the reconnect backoff. */
export const STABLE_OPEN_MS = 5000;
/**
 * Queued events beyond this (after coalescing) are dropped and every query refetched.
 * Engine notices are kept (up to `MAX_KEPT_NOTICES`, the store's own bound): no refetch can
 * bring a notice back.
 */
export const MAX_PENDING = 500;
const MAX_KEPT_NOTICES = 20;
const NOTICE = "engine.notice";

/** Last-value-wins events: only the newest per key is worth applying. */
function coalesceKey(event: EngineEvent): string | null {
  switch (event.type) {
    case "system.metrics":
    case "system.pressure":
      return event.type;
    case "task.progress":
      return typeof event.data.id === "string"
        ? `task.progress:${event.data.id}`
        : null;
    default:
      return null;
  }
}

export class EventStream {
  private readonly qc: QueryClient;
  private readonly getConnection: () => Promise<EngineConnection>;
  private readonly Socket: SocketFactory;
  private readonly requestFrame: (cb: FrameRequestCallback) => number;
  private readonly cancelFrame: (id: number) => void;
  private readonly random: () => number;

  private socket: SocketLike | null = null;
  /** Bumped on every connect/disconnect, so stale callbacks do nothing. */
  private generation = 0;
  /** Bumped for every socket; queued events carry it and die with their socket. */
  private socketSeq = 0;
  /** The seq of the socket that is open now, or null between sockets. */
  private openSeq: number | null = null;
  private active = false;
  /**
   * When `connect()` was last called (the engine just became Ready), until the first
   * socket of that connect has opened; null for reconnects after a dropped socket.
   */
  private readyAt: number | null = null;
  private attempt = 0;
  private timer: ReturnType<typeof setTimeout> | null = null;
  private stableTimer: ReturnType<typeof setTimeout> | null = null;
  /** Queued events in arrival order; coalesced ones keep only their newest value. */
  private pending = new Map<string, { seq: number; event: EngineEvent }>();
  private uniqueId = 0;
  private frameId: number | null = null;
  private fallbackTimer: ReturnType<typeof setTimeout> | null = null;

  constructor(deps: EventStreamDeps) {
    this.qc = deps.queryClient;
    this.getConnection = deps.getConnection;
    this.Socket = deps.WebSocketImpl ?? (WebSocket as unknown as SocketFactory);
    this.requestFrame =
      deps.requestFrame ?? ((cb) => requestAnimationFrame(cb));
    this.cancelFrame =
      deps.cancelFrame ??
      ((id) => {
        cancelAnimationFrame(id);
      });
    this.random = deps.random ?? Math.random;
  }

  /** Events waiting for the next flush (for tests and diagnostics). */
  get pendingCount(): number {
    return this.pending.size;
  }

  /** (Re)connect now, dropping any current socket and backoff. */
  connect(): void {
    this.teardown();
    this.active = true;
    this.attempt = 0;
    this.readyAt = Date.now();
    void this.open(this.generation);
  }

  /** Close and stay closed until `connect()`. */
  disconnect(): void {
    this.teardown();
    this.active = false;
    useEngineStatus.getState().setStream("idle");
  }

  private teardown(): void {
    this.generation += 1;
    this.readyAt = null;
    if (this.timer !== null) clearTimeout(this.timer);
    this.timer = null;
    this.clearStableTimer();
    this.dropPending();
    this.openSeq = null;
    useSystem.getState().clearLive();
    const socket = this.socket;
    this.socket = null;
    if (socket) {
      socket.onopen = socket.onmessage = socket.onclose = socket.onerror = null;
      socket.close();
    }
  }

  private dropPending(): void {
    this.pending.clear();
    this.cancelScheduledFlush();
  }

  /** Cancel both the frame and the fallback timer, whichever has not run. */
  private cancelScheduledFlush(): void {
    if (this.frameId !== null) this.cancelFrame(this.frameId);
    this.frameId = null;
    if (this.fallbackTimer !== null) clearTimeout(this.fallbackTimer);
    this.fallbackTimer = null;
  }

  private clearStableTimer(): void {
    if (this.stableTimer !== null) clearTimeout(this.stableTimer);
    this.stableTimer = null;
  }

  private async open(gen: number): Promise<void> {
    useEngineStatus.getState().setStream("connecting");
    let conn: EngineConnection;
    try {
      conn = await this.getConnection();
    } catch {
      if (gen === this.generation) this.scheduleReconnect();
      return;
    }
    if (gen !== this.generation) return;
    let socket: SocketLike;
    try {
      socket = new this.Socket(conn.wsUrl, [
        WS_PROTOCOL,
        `token.${conn.token}`,
      ]);
    } catch {
      this.scheduleReconnect();
      return;
    }
    this.socketSeq += 1;
    const seq = this.socketSeq;
    this.socket = socket;
    socket.onopen = () => {
      if (gen !== this.generation) return;
      this.openSeq = seq;
      useEngineStatus.getState().setStream("open");
      // Only a connection that stays up resets the backoff: repeated 1013s back off.
      this.clearStableTimer();
      this.stableTimer = setTimeout(() => {
        this.stableTimer = null;
        this.attempt = 0;
      }, STABLE_OPEN_MS);
      this.refreshAfterOpen();
    };
    socket.onmessage = (ev) => {
      if (gen === this.generation) this.receive(seq, ev.data);
    };
    socket.onclose = (ev) => {
      if (gen === this.generation) this.closed(ev.code);
    };
    socket.onerror = () => undefined; // a close event follows
  }

  /**
   * Events may have been missed before this socket opened, so cached data is refetched. On
   * the first open after Ready, queries that were fetched since Ready (or are being
   * fetched for the first time) are current already: refetching them would double every
   * start-up read. After a dropped socket everything is refetched.
   */
  private refreshAfterOpen(): void {
    const readyAt = this.readyAt;
    this.readyAt = null;
    if (readyAt === null) {
      void this.qc.invalidateQueries();
      return;
    }
    void this.qc.invalidateQueries({
      predicate: (query) => {
        const { dataUpdatedAt, fetchStatus } = query.state;
        if (dataUpdatedAt >= readyAt) return false;
        // Queries are enabled by Ready, so a first fetch in flight started after it.
        return !(dataUpdatedAt === 0 && fetchStatus === "fetching");
      },
    });
  }

  private closed(code: number): void {
    this.socket = null;
    this.openSeq = null;
    // Live values hold only while their socket is open: `/system/status` (refetched on
    // the next open) takes over until the next event.
    useSystem.getState().clearLive();
    this.clearStableTimer();
    const fatal = FATAL_MESSAGES[code];
    if (fatal !== undefined) {
      this.generation += 1;
      this.active = false;
      this.dropPending();
      useEngineStatus.getState().setStream("closed");
      useEngineStatus.getState().setFatal(fatal);
      return;
    }
    useEngineStatus.getState().setStream("closed");
    this.scheduleReconnect();
  }

  private scheduleReconnect(): void {
    if (!this.active) return;
    const gen = this.generation;
    const delay = reconnectDelay(this.attempt, this.random);
    this.attempt += 1;
    this.timer = setTimeout(() => {
      this.timer = null;
      if (gen === this.generation) void this.open(gen);
    }, delay);
  }

  private receive(seq: number, raw: unknown): void {
    const event = parseEvent(raw);
    if (event === null) return; // not ours to interpret; never logged (it could be anything)
    const key = coalesceKey(event);
    if (key === null) {
      this.uniqueId += 1;
      this.pending.set(`#${String(this.uniqueId)}`, { seq, event });
    } else {
      this.pending.delete(key); // re-insert: the newest value takes the newest position
      this.pending.set(key, { seq, event });
    }
    if (this.pending.size > MAX_PENDING) {
      // Far behind (a frozen window): what is queued is no longer worth replaying, and a
      // refetch recovers it. Notices are the exception: nothing else brings them back.
      const notices = [...this.pending].filter(
        ([, p]) => p.event.type === NOTICE,
      );
      this.pending = new Map(notices.slice(-MAX_KEPT_NOTICES));
      void this.qc.invalidateQueries();
      if (this.pending.size === 0) {
        this.cancelScheduledFlush();
        return;
      }
    }
    if (this.frameId === null) {
      this.frameId = this.requestFrame(() => {
        this.frameId = null;
        this.flush();
      });
      // A hidden or minimised window gets no frames: flush on a timer instead.
      this.fallbackTimer = setTimeout(() => {
        this.fallbackTimer = null;
        this.flush();
      }, FALLBACK_FLUSH_MS);
    }
  }

  private flush(): void {
    this.cancelScheduledFlush();
    const batch = [...this.pending.values()];
    this.pending.clear();
    for (const { seq, event } of batch) {
      // An event from a socket that has since closed predates the refetch the next open
      // triggers (and live values from it would outlive the socket). Notices are kept:
      // they are messages, not state, and nothing else brings them back.
      if (seq === this.openSeq || event.type === NOTICE)
        applyEvent(this.qc, event);
    }
  }
}

function parseEvent(raw: unknown): EngineEvent | null {
  if (typeof raw !== "string") return null;
  let value: unknown;
  try {
    value = JSON.parse(raw);
  } catch {
    return null;
  }
  if (typeof value !== "object" || value === null) return null;
  const { type, data } = value as Record<string, unknown>;
  if (typeof type !== "string" || typeof data !== "object" || data === null)
    return null;
  return { type, data: data as Payload };
}

/** Apply one event to the caches and stores. Exported for the frame flush and tests. */
export function applyEvent(qc: QueryClient, { type, data }: EngineEvent): void {
  const system = useSystem.getState();
  switch (type) {
    case "task.state":
      if (typeof data.id === "string")
        applyTaskState(qc, data as unknown as TaskRecord);
      return;
    case "task.progress":
      if (typeof data.id === "string" && typeof data.progress === "number") {
        patchTask(qc, data.id, { progress: data.progress });
        system.setTaskMessage(
          data.id,
          typeof data.message === "string" ? data.message : null,
        );
      }
      return;
    case "data.updated":
      if (
        typeof data.instrument_id === "number" &&
        typeof data.tf === "string" &&
        typeof data.source === "string"
      ) {
        applyDataUpdated(qc, {
          instrument_id: data.instrument_id,
          tf: data.tf,
          source: data.source,
          start_ts: typeof data.start_ts === "number" ? data.start_ts : null,
          end_ts: typeof data.end_ts === "number" ? data.end_ts : null,
        });
      }
      return;
    case "analysis.updated":
      if (
        typeof data.instrument_id === "number" &&
        typeof data.tf === "string" &&
        typeof data.source === "string"
      ) {
        applyAnalysisUpdated(qc, {
          instrument_id: data.instrument_id,
          tf: data.tf,
          source: data.source,
          start_ts: typeof data.start_ts === "number" ? data.start_ts : null,
          end_ts: typeof data.end_ts === "number" ? data.end_ts : null,
        });
      }
      return;
    case "system.metrics":
      system.setMetrics(data);
      return;
    case "system.pressure":
      system.setPressure(data);
      return;
    case "model.state":
      void qc.invalidateQueries({ queryKey: queryKeys.models() });
      return;
    case "engine.notice":
      if (typeof data.message === "string") {
        system.addNotice({
          code: typeof data.code === "string" ? data.code : "engine.notice",
          level: typeof data.level === "string" ? data.level : "info",
          message: data.message,
          receivedAt: Date.now(),
        });
      }
      return;
    default:
      return; // a newer engine's event type: ignore
  }
}

/** A `data.updated` event: bars of one dataset changed in [start_ts, end_ts] (epoch ms). */
export interface DataUpdated extends DatasetRef {
  start_ts: number | null;
  end_ts: number | null;
}

const dataListeners = new Set<(event: DataUpdated) => void>();

/**
 * Hear `data.updated` events (after the caches are invalidated). The open chart refreshes
 * the changed range of its own window; returns the unsubscribe.
 */
export function onDataUpdated(
  listener: (event: DataUpdated) => void,
): () => void {
  dataListeners.add(listener);
  return () => {
    dataListeners.delete(listener);
  };
}

/** An `analysis.updated` event: indicator values of one dataset changed in [start_ts, end_ts]. */
export type AnalysisUpdated = DataUpdated;

const analysisListeners = new Set<(event: AnalysisUpdated) => void>();

/** Hear `analysis.updated` events (after cached series are invalidated); returns the unsubscribe. */
export function onAnalysisUpdated(
  listener: (event: AnalysisUpdated) => void,
): () => void {
  analysisListeners.add(listener);
  return () => {
    analysisListeners.delete(listener);
  };
}

function applyAnalysisUpdated(qc: QueryClient, event: AnalysisUpdated): void {
  const dataset = {
    instrument_id: event.instrument_id,
    tf: event.tf,
    source: event.source,
  };
  // The open chart re-reads the changed range itself (the listeners), as for bars.
  void qc.invalidateQueries({
    predicate: (q) => isAnalysisQueryFor(q.queryKey, dataset),
    refetchType: "none",
  });
  for (const listener of [...analysisListeners]) listener(event);
}

/** A query filter field that is absent (or empty) matches any value. */
function matches(value: unknown, expected: string | number): boolean {
  return (
    value === undefined || value === null || value === "" || value === expected
  );
}

function applyDataUpdated(qc: QueryClient, event: DataUpdated): void {
  const dataset = {
    instrument_id: event.instrument_id,
    tf: event.tf,
    source: event.source,
  };
  // Cached bar pages are stale, but an open chart is not refetched wholesale: its window
  // reads just the changed range (the listeners below).
  void qc.invalidateQueries({
    predicate: (q) => isBarQueryFor(q.queryKey, dataset),
    refetchType: "none",
  });
  // Coverage (counts, span) and issues of this dataset, for the Evidence drawer and Data.
  void qc.invalidateQueries({ queryKey: queryKeys.coverage(), exact: true });
  void qc.invalidateQueries({ queryKey: ["coverage", "list"] });
  void qc.invalidateQueries({
    queryKey: queryKeys.coverage(event.instrument_id),
    exact: true,
  });
  void qc.invalidateQueries({
    predicate: (q) => {
      const [head, query] = q.queryKey;
      if (head !== "issues") return false;
      const f = (query ?? {}) as Record<string, unknown>;
      return (
        matches(f.instrument_id, event.instrument_id) &&
        matches(f.tf, event.tf) &&
        matches(f.source, event.source)
      );
    },
  });
  for (const listener of [...dataListeners]) listener(event);
}

function applyTaskState(qc: QueryClient, task: TaskRecord): void {
  qc.setQueryData<TaskRecord>(queryKeys.tasks.detail(task.id), task);
  if (task.state !== "running")
    useSystem.getState().setTaskMessage(task.id, null);
  if (task.type === "refresh_symbol_universe" && task.state === "completed")
    // A new symbol list: Data -> Providers shows its count and when it was fetched.
    void qc.invalidateQueries({ queryKey: queryKeys.providers() });
  if (task.type === "model_install" && task.state === "completed")
    void qc.invalidateQueries({ queryKey: queryKeys.models() });
  if (task.type === "forecast_run" && task.state === "completed")
    void qc.invalidateQueries({ queryKey: queryKeys.forecasts() });
  if (task.type === "forecast_eval" && task.state === "completed")
    void qc.invalidateQueries({ queryKey: queryKeys.evaluations() });
  for (const [key, page] of taskLists(qc)) {
    const filtered =
      typeof key[2] === "object" && key[2] !== null && "state" in key[2];
    const index = page.items.findIndex((t) => t.id === task.id);
    if (index < 0 || filtered) {
      // A new task, or one whose state may have left this filtered list: refetch it.
      void qc.invalidateQueries({ queryKey: key, exact: true });
    } else {
      const items = page.items.slice();
      items[index] = task;
      qc.setQueryData<TaskPage>(key, { ...page, items });
    }
  }
}

function patchTask(
  qc: QueryClient,
  id: string,
  patch: Partial<TaskRecord>,
): void {
  qc.setQueryData<TaskRecord>(queryKeys.tasks.detail(id), (old) =>
    old ? { ...old, ...patch } : old,
  );
  for (const [key, page] of taskLists(qc)) {
    if (!page.items.some((t) => t.id === id)) continue;
    const items = page.items.map((t) => (t.id === id ? { ...t, ...patch } : t));
    qc.setQueryData<TaskPage>(key, { ...page, items });
  }
}

/**
 * Cached task lists that are still current. An invalidated list is skipped: writing to it
 * would mark it fresh again and cancel the refetch it is waiting for.
 */
function taskLists(qc: QueryClient): [QueryKey, TaskPage][] {
  return qc
    .getQueriesData<TaskPage>({ queryKey: queryKeys.tasks.lists() })
    .filter(
      (entry): entry is [QueryKey, TaskPage] =>
        entry[1] !== undefined &&
        qc.getQueryState(entry[0])?.isInvalidated !== true,
    );
}
