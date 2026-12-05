import { useMutation, useQueryClient } from "@tanstack/react-query";

import { api } from "../engine/client";
import { queryKeys } from "../engine/queries";
import type { ProfileName } from "../screens/SystemMonitor/data";

/** Choose a profile, or `null` to follow the suggestion again. */
export function useSetProfile() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (profile: ProfileName | null) =>
      api("put", "/settings/profile", { body: { profile } }),
    onSettled: () =>
      Promise.all([
        qc.invalidateQueries({ queryKey: queryKeys.settings() }),
        qc.invalidateQueries({ queryKey: queryKeys.systemStatus() }),
      ]),
  });
}
