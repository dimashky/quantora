/**
 * The app's TanStack QueryClient and the query keys of every engine resource.
 *
 * Keys are arrays whose first element names the resource, so whole families can be
 * invalidated at once. Bar keys carry `instrument_id`, `tf` and `source` in fixed positions
 * so that a `data.updated` event can invalidate exactly the datasets it touched.
 */

import { QueryClient, type QueryKey } from "@tanstack/react-query";

import { EngineApiError } from "./errors";
import type { components, operations } from "./schema";

export type TaskRecord = components["schemas"]["TaskRecord"];
export type TaskPage = components["schemas"]["TaskPage"];
export type BarsQuery = operations["get_bars_bars_get"]["parameters"]["query"];
export type TaskListQuery = NonNullable<
  operations["list_tasks_tasks_get"]["parameters"]["query"]
>;

const MAX_RETRIES = 2;

/** 4xx is the engine's considered answer: retrying cannot change it. */
export function shouldRetry(failureCount: number, error: unknown): boolean {
  if (
    error instanceof EngineApiError &&
    error.status >= 400 &&
    error.status < 500
  )
    return false;
  return failureCount < MAX_RETRIES;
}

export function createQueryClient(): QueryClient {
  return new QueryClient({
    defaultOptions: {
      queries: { retry: shouldRetry },
      mutations: { retry: false },
    },
  });
}

export const queryKeys = {
  /** `zone` is the display zone: the cached page's `tsDisplay` depends on it. */
  bars: ({ instrument_id, tf, source, ...rest }: BarsQuery, zone?: string) =>
    zone === undefined
      ? (["bars", instrument_id, tf, source ?? null, rest] as const)
      : (["bars", instrument_id, tf, source ?? null, rest, zone] as const),
  tasks: {
    all: () => ["tasks"] as const,
    lists: () => ["tasks", "list"] as const,
    list: (query: TaskListQuery = {}) => ["tasks", "list", query] as const,
    detail: (id: string) => ["tasks", "detail", id] as const,
  },
  settings: () => ["settings"] as const,
  systemStatus: () => ["system", "status"] as const,
  hardware: () => ["system", "hardware"] as const,
  health: () => ["health"] as const,
  providers: () => ["providers"] as const,
  /** The shell's answer on the Alpaca key: presence and type only, never the key. */
  alpacaKey: () => ["shell", "alpaca-key"] as const,
  watchlists: () => ["watchlists"] as const,
  instruments: {
    all: () => ["instruments"] as const,
    list: (query: object = {}) => ["instruments", "list", query] as const,
    search: (query: object) => ["instruments", "search", query] as const,
    detail: (id: number) => ["instruments", "detail", id] as const,
    corporateActions: (id: number) =>
      ["instruments", "corporate-actions", id] as const,
  },
  coverage: (instrumentId?: number) =>
    instrumentId === undefined
      ? (["coverage"] as const)
      : (["coverage", instrumentId] as const),
  models: () => ["models"] as const,
  forecasts: () => ["forecasts"] as const,
  forecast: (id: string) => ["forecasts", id] as const,
  evaluations: () => ["evaluations"] as const,
  evaluation: (id: string) => ["evaluations", id] as const,
  /** A page of every dataset (Data, Coverage). */
  coverageList: (query: object = {}) => ["coverage", "list", query] as const,
  issues: (query: object = {}) => ["issues", query] as const,
  audit: (query: object = {}) => ["audit", query] as const,
  logs: () => ["logs"] as const,
  analysis: {
    indicators: () => ["analysis", "indicators"] as const,
    /**
     * `instrument_id`, `tf` and `source` sit in fixed positions (2 to 4) so an
     * `analysis.updated` event can invalidate exactly the datasets it touched.
     */
    series: (
      dataset: { instrument_id: number; tf: string; source: string | null },
      specsKey: string,
      range: { start: number; end: number; sessions?: string },
      zone?: string,
    ) =>
      [
        "analysis",
        "series",
        dataset.instrument_id,
        dataset.tf,
        dataset.source,
        specsKey,
        range,
        ...(zone === undefined ? [] : [zone]),
      ] as const,
  },
};

export interface DatasetRef {
  instrument_id: number;
  tf: string;
  source: string;
}

/**
 * True for a bar query reading `dataset`. A query without a source reads the primary
 * dataset, which may be this one, so it matches too.
 */
export function isBarQueryFor(key: QueryKey, dataset: DatasetRef): boolean {
  return (
    key[0] === "bars" &&
    key[1] === dataset.instrument_id &&
    key[2] === dataset.tf &&
    (key[3] === dataset.source || key[3] === null)
  );
}

/** True for an indicator series query reading `dataset` (a null source is the primary). */
export function isAnalysisQueryFor(
  key: QueryKey,
  dataset: DatasetRef,
): boolean {
  return (
    key[0] === "analysis" &&
    key[1] === "series" &&
    key[2] === dataset.instrument_id &&
    key[3] === dataset.tf &&
    (key[4] === dataset.source || key[4] === null)
  );
}
