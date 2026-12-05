/** The Dashboard's reads: what its sections need beyond the watchlist and system queries. */

import { useQuery } from "@tanstack/react-query";

import { api } from "../../engine/client";
import { queryKeys } from "../../engine/queries";
import { useEngineStatus } from "../../state/engineStatus";

export const RECENT_TASKS = 5;

/** The ETFs the "Markets you follow" section looks for. */
export const MARKET_ETFS: readonly string[] = [
  "SPY",
  "QQQ",
  "XLK",
  "XLF",
  "XLE",
  "XLV",
  "XLY",
  "XLP",
  "XLI",
  "XLU",
  "XLB",
  "XLRE",
  "XLC",
];

/** Every dataset's coverage (the same entry the Asset screen's "has bars" check reads). */
export function useAllCoverage() {
  const ready = useEngineStatus((s) => s.status.kind === "ready");
  return useQuery({
    queryKey: queryKeys.coverage(),
    queryFn: ({ signal }) =>
      api("get", "/coverage", { query: { limit: 500 }, signal }),
    enabled: ready,
    staleTime: 15_000,
  });
}

/** The latest tasks; the event client keeps cached task lists current. */
export function useRecentTasks() {
  const ready = useEngineStatus((s) => s.status.kind === "ready");
  const query = { limit: RECENT_TASKS };
  return useQuery({
    queryKey: queryKeys.tasks.list(query),
    queryFn: ({ signal }) => api("get", "/tasks", { query, signal }),
    enabled: ready,
  });
}

/** Each task kind's short label (the same words as Data, Sync jobs). */
const TASK_KINDS: Readonly<Record<string, string>> = {
  sync_bars: "Sync",
  import_file: "Import",
  export_bars: "Export",
  refresh_symbol_universe: "Symbol list",
};

export function taskKindLabel(type: string): string {
  return TASK_KINDS[type] ?? type;
}
