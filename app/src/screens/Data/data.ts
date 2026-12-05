/**
 * The Data screen's engine reads and writes for Providers and Sync jobs, and their words.
 *
 * Task state and progress arrive over the event stream, which patches the cached task
 * lists in place (see `engine/events.ts`); a new task makes the list refetch.
 */

import {
  keepPreviousData,
  useMutation,
  useQuery,
  useQueryClient,
} from "@tanstack/react-query";

import { api } from "../../engine/client";
import type { EngineApiError, EngineUnavailable } from "../../engine/errors";
import {
  queryKeys,
  type TaskListQuery,
  type TaskRecord,
} from "../../engine/queries";
import type { components } from "../../engine/schema";
import type { ProviderId, ProviderStatus } from "../../shared/providers";
import { useDataTab } from "../../state/dataTab";
import { useEngineStatus } from "../../state/engineStatus";

export type SyncRequest = components["schemas"]["SyncRequest"];
export type SyncSubmitted = components["schemas"]["SyncSubmitted"];
export type TestResult = components["schemas"]["TestResult"];

export type EngineFailure = EngineApiError | EngineUnavailable;

export const SYNC_PAGE_SIZE = 100;

/** Every timeframe, shortest first: the order the form offers them in. */
export const TF_ORDER = [
  "1m",
  "5m",
  "15m",
  "30m",
  "1h",
  "4h",
  "1D",
  "1W",
  "1M",
] as const;

export function useSyncTasks(page: number) {
  const ready = useEngineStatus((s) => s.status.kind === "ready");
  // Every kind (sync, import, export, symbol list): an interrupted import is found here.
  const query: TaskListQuery = {
    limit: SYNC_PAGE_SIZE,
    offset: page * SYNC_PAGE_SIZE,
  };
  return useQuery({
    queryKey: queryKeys.tasks.list(query),
    queryFn: ({ signal }) => api("get", "/tasks", { query, signal }),
    enabled: ready,
    placeholderData: keepPreviousData,
  });
}

export function useStartSync() {
  const qc = useQueryClient();
  return useMutation<SyncSubmitted, EngineFailure, SyncRequest>({
    mutationFn: (body) => api("post", "/sync", { body }),
    onSuccess: () => qc.invalidateQueries({ queryKey: queryKeys.tasks.all() }),
  });
}

export const REFRESH_SYMBOLS_TASK = "refresh_symbol_universe";

/** Symbol-list fetches still to finish: queued, held for resources, running or paused. */
const SYMBOL_FETCHES: TaskListQuery = {
  type: REFRESH_SYMBOLS_TASK,
  state: ["queued", "waiting_resources", "running", "paused"],
  limit: 10,
};

/**
 * The provider's symbol-list fetch in progress, if any, whoever started it (this screen,
 * or the engine on its own when going online or after a key is saved). Live: task events
 * refetch this filtered list.
 */
export function useSymbolFetch(provider: ProviderId): TaskRecord | undefined {
  const ready = useEngineStatus((s) => s.status.kind === "ready");
  const fetches = useQuery({
    queryKey: queryKeys.tasks.list(SYMBOL_FETCHES),
    queryFn: ({ signal }) =>
      api("get", "/tasks", { query: SYMBOL_FETCHES, signal }),
    enabled: ready,
  });
  return fetches.data?.items.find((t) => t.params.provider === provider);
}

export function useFetchSymbols(provider: ProviderId) {
  const qc = useQueryClient();
  return useMutation<TaskRecord, EngineFailure>({
    mutationFn: () =>
      api("post", "/symbols/refresh/{provider}", { path: { provider } }),
    onSuccess: (record) => {
      seedTask(qc, record);
    },
  });
}

export function useTestConnection(provider: ProviderId) {
  return useMutation<TestResult, EngineFailure>({
    mutationFn: () =>
      api("post", "/providers/{provider_id}/test", {
        path: { provider_id: provider },
      }),
  });
}

/**
 * The timeframes a sync can ask for: those every chosen instrument's provider serves, or,
 * with nothing chosen yet, those any provider serves.
 */
export function offeredTimeframes(
  providers: readonly ProviderStatus[],
  chosen: ReadonlySet<string>,
): string[] {
  const relevant =
    chosen.size === 0 ? providers : providers.filter((p) => chosen.has(p.id));
  const sets = relevant.map((p) => new Set(p.capabilities.timeframes));
  return TF_ORDER.filter((tf) =>
    chosen.size === 0
      ? sets.some((s) => s.has(tf))
      : sets.length > 0 && sets.every((s) => s.has(tf)),
  );
}

// ---- Words ----

const ASSET_CLASSES: Record<string, string> = {
  equity: "US equities",
  etf: "ETFs",
  crypto: "Crypto",
};

export function assetClasses(classes: readonly string[]): string {
  return classes.map((c) => ASSET_CLASSES[c] ?? c).join(", ");
}

export function volumeScope(scope: string): string {
  return scope === "consolidated" ? "Consolidated (SIP)" : "Single venue";
}

export function delay(ms: number): string {
  if (ms <= 0) return "None";
  const min = Math.round(ms / 60_000);
  return `The latest ${String(min)} min are held back`;
}

export function count(n: number): string {
  return n.toLocaleString("en-US");
}

const DATE = new Intl.DateTimeFormat("en-GB", {
  day: "numeric",
  month: "short",
  year: "numeric",
  timeZone: "UTC",
});

/** `YYYY-MM-DD` as "1 Jan 2016". */
export function formatDay(iso: string): string {
  const ms = Date.parse(`${iso}T00:00:00Z`);
  return Number.isNaN(ms) ? iso : DATE.format(ms);
}

/** Epoch ms as its UTC day, "1 Mar 2024". */
export function formatDayMs(ms: number): string {
  return DATE.format(ms);
}

/** A `<input type="date">` value as epoch ms at 00:00 UTC, or null when empty. */
export function dayStartMs(value: string): number | null {
  const m = /^(\d{4})-(\d{2})-(\d{2})$/.exec(value);
  if (!m) return null;
  return Date.UTC(Number(m[1]), Number(m[2]) - 1, Number(m[3]));
}

export function plural(n: number, one: string, many = `${one}s`): string {
  return `${count(n)} ${n === 1 ? one : many}`;
}

// ---- Import and export ----

export type ImportPreview = components["schemas"]["ImportPreview"];
export type ImportSpec = components["schemas"]["ImportSpec"];
export type ExportSpec = components["schemas"]["ExportSpec"];
export type CoverageRow = components["schemas"]["CoverageRow"];

/** Above this the engine asks for `confirm_large` (the engine's LARGE_FILE_BYTES). */
export const LARGE_FILE_BYTES = 2 * 2 ** 30;

/** States after which a task changes no more. */
export const TERMINAL_STATES: ReadonlySet<TaskRecord["state"]> = new Set([
  "completed",
  "failed",
  "cancelled",
  "interrupted",
]);

/**
 * One task, followed live: `task.state` and `task.progress` events patch this cache entry
 * (see `engine/events.ts`), and a reconnect refetches it.
 */
export function useTask(id: string | undefined) {
  const ready = useEngineStatus((s) => s.status.kind === "ready");
  return useQuery({
    queryKey: queryKeys.tasks.detail(id ?? ""),
    queryFn: ({ signal }) =>
      api("get", "/tasks/{task_id}", { path: { task_id: id ?? "" }, signal }),
    enabled: ready && id !== undefined,
  });
}

export function useImportPreview() {
  return useMutation<ImportPreview, EngineFailure, string>({
    mutationFn: (path) => api("post", "/import/preview", { body: { path } }),
  });
}

/** Put a task the engine just returned into the caches the screens read. */
function seedTask(qc: ReturnType<typeof useQueryClient>, record: TaskRecord) {
  qc.setQueryData(queryKeys.tasks.detail(record.id), record);
  void qc.invalidateQueries({ queryKey: queryKeys.tasks.lists() });
}

export function useStartImport() {
  const qc = useQueryClient();
  return useMutation<TaskRecord, EngineFailure, ImportSpec>({
    mutationFn: (body) => api("post", "/import", { body }),
    onSuccess: (record) => {
      seedTask(qc, record);
      // Here, not in the caller: it holds even if the wizard has closed meanwhile.
      useDataTab.getState().setImportTask(record.id);
    },
  });
}

/**
 * The only path to `POST /tasks/{id}/commit`: the user's "Import N rows" click. Nothing
 * else (a render, an event, a reconnect) calls it.
 */
export function useCommitImport() {
  const qc = useQueryClient();
  return useMutation<TaskRecord, EngineFailure, string>({
    mutationFn: (id) =>
      api("post", "/tasks/{task_id}/commit", { path: { task_id: id } }),
    onSuccess: (record) => {
      seedTask(qc, record);
    },
    // Refused (no longer waiting, say): show the task as the engine has it now.
    onError: (_error, id) =>
      qc.invalidateQueries({ queryKey: queryKeys.tasks.detail(id) }),
  });
}

export function useStartExport() {
  const qc = useQueryClient();
  return useMutation<TaskRecord, EngineFailure, ExportSpec>({
    mutationFn: (body) => api("post", "/export", { body }),
    onSuccess: (record) => {
      seedTask(qc, record);
    },
  });
}

/**
 * Every stored dataset. Shares its cache entry (and request) with the Asset screen's
 * `useInstrumentsWithBars`, so `data.updated` keeps both current.
 */
export function useDatasets() {
  const ready = useEngineStatus((s) => s.status.kind === "ready");
  return useQuery({
    queryKey: queryKeys.coverage(),
    queryFn: ({ signal }) =>
      api("get", "/coverage", { query: { limit: 500 }, signal }),
    select: (page) => page.items,
    enabled: ready,
  });
}

/** 3221225472 as "3.0 GB"; binary units, as the engine counts them. */
export function formatBytes(n: number): string {
  const units = ["bytes", "KB", "MB", "GB", "TB"];
  let value = n;
  let unit = 0;
  while (value >= 1024 && unit < units.length - 1) {
    value /= 1024;
    unit += 1;
  }
  return unit === 0
    ? `${count(n)} bytes`
    : `${value.toFixed(1)} ${units[unit] ?? ""}`;
}

/** The last part of a path, either separator. */
export function fileName(path: string): string {
  return path.split(/[\\/]/).filter(Boolean).at(-1) ?? path;
}
