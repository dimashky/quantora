/** The engine's settings: one read, one write, shared by every screen. */

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { api } from "../engine/client";
import type { EngineApiError } from "../engine/errors";
import { queryKeys } from "../engine/queries";
import type { components } from "../engine/schema";
import { useEngineStatus } from "../state/engineStatus";

export type Settings = components["schemas"]["Settings"];
export type SettingsPatch = components["schemas"]["SettingsPatch"];

/** The query behind `useSettings`, shared so a prefetch warms the very same entry. */
export const settingsQuery = () => ({
  queryKey: queryKeys.settings(),
  queryFn: ({ signal }: { signal: AbortSignal }) =>
    api("get", "/settings", { signal }),
});

export function useSettings() {
  const ready = useEngineStatus((s) => s.status.kind === "ready");
  return useQuery({ ...settingsQuery(), enabled: ready });
}

/** Change settings; the engine returns the merged result. */
export function useUpdateSettings() {
  const qc = useQueryClient();
  return useMutation<Settings, EngineApiError, SettingsPatch>({
    mutationFn: (body) => api("put", "/settings", { body }),
    onSuccess: async () => {
      await Promise.all([
        qc.invalidateQueries({ queryKey: queryKeys.settings() }),
        qc.invalidateQueries({ queryKey: queryKeys.systemStatus() }),
      ]);
    },
  });
}
