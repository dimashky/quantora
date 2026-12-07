/** The scanner's reference reads: the feature registry and the recent runs. */

import { useQuery } from "@tanstack/react-query";

import { api } from "../../engine/client";
import { useEngineStatus } from "../../state/engineStatus";

export const scanKeys = {
  features: () => ["analysis", "scan", "features"] as const,
  runs: () => ["analysis", "scan", "runs"] as const,
};

function useReady(): boolean {
  return useEngineStatus((s) => s.status.kind === "ready");
}

/** Labels and units come from the engine, never hardcoded here. */
export function useScanFeatures() {
  const ready = useReady();
  return useQuery({
    queryKey: scanKeys.features(),
    queryFn: ({ signal }) => api("get", "/analysis/scan/features", { signal }),
    staleTime: Infinity,
    enabled: ready,
  });
}

export function useScanRuns() {
  const ready = useReady();
  return useQuery({
    queryKey: scanKeys.runs(),
    queryFn: ({ signal }) => api("get", "/analysis/scan/runs", { signal }),
    enabled: ready,
  });
}
