/**
 * The System monitor's engine reads and writes, and its number formats.
 *
 * Live values (metrics, pressure state) come from the event stream through the system
 * store; these queries cover what the stream does not carry: hardware, the profile, the
 * pressure signals (published only when the state changes, so polled here while the screen
 * is open), tasks and the egress log.
 */

import {
  keepPreviousData,
  useMutation,
  useQuery,
  useQueryClient,
} from "@tanstack/react-query";

import { api } from "../../engine/client";
import { queryKeys, type TaskRecord } from "../../engine/queries";
import type { components } from "../../engine/schema";
import { useEngineStatus } from "../../state/engineStatus";
import { useSystem } from "../../state/system";

export type Hardware = components["schemas"]["Hardware"];
export type SystemStatus = components["schemas"]["SystemStatus"];
export type Metrics = components["schemas"]["Metrics"];
export type Pressure = components["schemas"]["Pressure"];
export type ProfileStatus = components["schemas"]["ProfileStatus"];
export type AuditRow = components["schemas"]["AuditRow"];
export type ProfileName = "economy" | "balanced" | "performance";

export const PROFILES: readonly ProfileName[] = [
  "economy",
  "balanced",
  "performance",
];

export const TASK_PAGE_SIZE = 8;
export const EGRESS_ROWS = 20;
/** The egress log refreshes this often while its section is on screen. */
export const EGRESS_POLL_MS = 5000;
/** The pressure signals are not streamed; refresh them this often while the screen is open. */
export const STATUS_POLL_MS = 4000;

function useReady(): boolean {
  return useEngineStatus((s) => s.status.kind === "ready");
}

export function useHardware() {
  const ready = useReady();
  return useQuery({
    queryKey: queryKeys.hardware(),
    queryFn: ({ signal }) => api("get", "/system/hardware", { signal }),
    enabled: ready,
    staleTime: Infinity,
  });
}

/**
 * `/system/status`, narrowed by `select`: each section subscribes to its own slice, so a
 * poll re-renders only the sections whose slice changed (the observers share one poll).
 */
export function useSystemStatus<T>(select: (status: SystemStatus) => T) {
  const ready = useReady();
  return useQuery({
    queryKey: queryKeys.systemStatus(),
    queryFn: ({ signal }) => api("get", "/system/status", { signal }),
    enabled: ready,
    refetchInterval: STATUS_POLL_MS,
    select,
  });
}

export function useTaskPage(page: number) {
  const ready = useReady();
  const query = { limit: TASK_PAGE_SIZE, offset: page * TASK_PAGE_SIZE };
  return useQuery({
    queryKey: queryKeys.tasks.list(query),
    queryFn: ({ signal }) => api("get", "/tasks", { query, signal }),
    enabled: ready,
    placeholderData: keepPreviousData,
  });
}

/**
 * The latest egress attempts, sent and refused alike. The audit log files them under two
 * kinds, so both are read and merged, newest first. The engine records only method, host,
 * path and outcome: never query values or headers.
 */
export function useEgressLog(visible = true) {
  const ready = useReady();
  return useQuery({
    queryKey: queryKeys.audit({ egress: EGRESS_ROWS }),
    queryFn: async ({ signal }) => {
      const [sent, refused] = await Promise.all([
        api("get", "/audit", {
          query: { kind: "egress", limit: EGRESS_ROWS },
          signal,
        }),
        api("get", "/audit", {
          query: { kind: "egress_blocked", limit: EGRESS_ROWS },
          signal,
        }),
      ]);
      return [...sent, ...refused]
        .sort((a, b) => b.ts - a.ts || b.id - a.id)
        .slice(0, EGRESS_ROWS);
    },
    enabled: ready,
    // Polled only while the Network section is on screen; `engine.notice` refetches too.
    refetchInterval: visible ? EGRESS_POLL_MS : false,
    refetchIntervalInBackground: false,
  });
}

export type TaskAction = "pause" | "resume" | "cancel";

/** The actions the engine accepts for a task in this state. */
export function taskActions(state: TaskRecord["state"]): TaskAction[] {
  switch (state) {
    case "queued":
    case "waiting_resources":
    case "running":
      return ["pause", "cancel"];
    case "paused":
    case "interrupted":
      return ["resume", "cancel"];
    case "awaiting_confirmation":
      return ["cancel"];
    default:
      return [];
  }
}

export function useTaskAction() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: ({ id, action }: { id: string; action: TaskAction }) => {
      const path = { task_id: id };
      switch (action) {
        case "pause":
          return api("post", "/tasks/{task_id}/pause", { path });
        case "resume":
          return api("post", "/tasks/{task_id}/resume", { path });
        case "cancel":
          return api("post", "/tasks/{task_id}/cancel", { path });
      }
    },
    onSettled: () => qc.invalidateQueries({ queryKey: queryKeys.tasks.all() }),
  });
}

// ---- Formats ----

const GIB = 1024 ** 3;
const MIB = 1024 ** 2;
const TIME = new Intl.DateTimeFormat("en-GB", {
  hour: "2-digit",
  minute: "2-digit",
  second: "2-digit",
  hourCycle: "h23",
});
const DAY_TIME = new Intl.DateTimeFormat("en-GB", {
  day: "numeric",
  month: "short",
  hour: "2-digit",
  minute: "2-digit",
  hourCycle: "h23",
});

/** Memory and disk sizes as macOS shows them (1,024-based): "212 MB", "3.41 GB". */
export function formatBytes(n: number): string {
  const abs = Math.abs(n);
  if (abs >= 100 * GIB) return `${(n / GIB).toFixed(0)} GB`;
  if (abs >= GIB) return `${(n / GIB).toFixed(2)} GB`;
  return `${Math.round(n / MIB).toLocaleString("en-US")} MB`;
}

/** A change, signed: "+48 MB", "−12 MB", "0 MB". */
export function formatDelta(n: number): string {
  const text = formatBytes(Math.abs(n));
  if (Math.round(n / MIB) === 0) return text;
  return `${n > 0 ? "+" : "−"}${text}`;
}

export function formatPct(n: number): string {
  return `${n.toFixed(1)}%`;
}

/** Local clock time with seconds, for the last few minutes. */
export function formatClock(ms: number): string {
  return TIME.format(ms);
}

/** Local day and time, for tasks and requests. */
export function formatWhen(ms: number): string {
  return DAY_TIME.format(ms);
}

// ---- Live values ----

/** The chart is fed at most this often. */
export const FEED_INTERVAL_MS = 1000;

/** Calls `run` now, or once `interval` has passed since the last call (latest wins). */
export function throttle(run: () => void, interval: number) {
  let last = Number.NEGATIVE_INFINITY;
  let timer: ReturnType<typeof setTimeout> | undefined;
  const fire = () => {
    timer = undefined;
    last = Date.now();
    run();
  };
  return {
    request() {
      if (timer !== undefined) return;
      const wait = last + interval - Date.now();
      if (wait <= 0) fire();
      else timer = setTimeout(fire, wait);
    },
    cancel() {
      clearTimeout(timer);
      timer = undefined;
    },
  };
}

/** Why a value is missing, in the user's terms. */
export const NA_REASONS = {
  app: "The engine could not read the app's footprint.",
  appPreview:
    "This is the browser preview, which has no Quantora app process. The desktop app shows its footprint here.",
  webkit:
    "The page renderer runs as a separate system service that the engine cannot link to the app, so its footprint is not readable in Phase 1.",
  gpu: "GPU utilisation could not be read on this Mac.",
  gpuCores: "The GPU core count could not be read on this Mac.",
  dataDir:
    "The data folder size has not been measured yet. It is measured once a minute.",
  engine: "The engine could not read its own footprint.",
  signals: "Measured once the engine has taken its first samples.",
  metrics:
    "Waiting for the engine's first sample. Samples arrive every 2 seconds.",
} as const;

/**
 * The live metrics, falling back to the last sample `/system/status` carried until the
 * first event arrives. Only the components that show metric values call this.
 */
export function useLiveMetrics(): Metrics | null {
  const live = useSystem((s) => s.metrics) as Metrics | null;
  const fallback = useSystemStatus(selectMetrics).data;
  return live ?? fallback ?? null;
}

const selectMetrics = (s: SystemStatus) => s.metrics;
export const selectPressure = (s: SystemStatus) => s.pressure;
export const selectProfile = (s: SystemStatus) => s.profile;
export const selectResources = (s: SystemStatus) => s.resources;
