/**
 * The one UI path to `PUT /settings/network-mode`: Settings, the offline-blocked prompt and
 * the command palette all switch the mode through `useSwitchNetworkMode`.
 *
 * Going offline makes the engine abort requests in flight; the network tasks they belong to
 * become interrupted and resume later. The engine does not ask first, so callers that can
 * stop running work check `fetchRunningNetworkTasks` and confirm before switching.
 */

import {
  type QueryClient,
  useMutation,
  useQueryClient,
} from "@tanstack/react-query";

import { api } from "../engine/client";
import type { EngineApiError, EngineUnavailable } from "../engine/errors";
import { queryKeys, type TaskRecord } from "../engine/queries";
import type { NetworkMode } from "../shell/labels";
import type { Settings } from "./settings";

/** Task kinds that reach the internet. */
const NETWORK_TASK_TYPES: readonly string[] = [
  "sync_bars",
  "refresh_symbol_universe",
];
const ACTIVE_STATES = ["running", "queued", "waiting_resources"];

export function useSwitchNetworkMode() {
  const qc = useQueryClient();
  return useMutation<Settings, EngineApiError | EngineUnavailable, NetworkMode>(
    {
      mutationFn: (mode) =>
        api("put", "/settings/network-mode", { body: { mode } }),
      onSuccess: async () => {
        await Promise.all([
          qc.invalidateQueries({ queryKey: queryKeys.settings() }),
          qc.invalidateQueries({ queryKey: queryKeys.systemStatus() }),
        ]);
      },
    },
  );
}

/** Network tasks that going offline would interrupt, read fresh from the engine. */
export async function fetchRunningNetworkTasks(
  qc: QueryClient,
): Promise<TaskRecord[]> {
  const query = { state: ACTIVE_STATES, limit: 200 };
  const page = await qc.query({
    queryKey: queryKeys.tasks.list(query),
    queryFn: ({ signal }) => api("get", "/tasks", { query, signal }),
    staleTime: 0,
  });
  return page.items.filter((t) => NETWORK_TASK_TYPES.includes(t.type));
}
