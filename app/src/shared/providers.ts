/** The engine's data providers (`GET /providers`), read by Data and the Alpaca key form. */

import { useQuery } from "@tanstack/react-query";

import { api } from "../engine/client";
import { queryKeys } from "../engine/queries";
import type { components } from "../engine/schema";
import { useEngineStatus } from "../state/engineStatus";

export type ProviderStatus = components["schemas"]["ProviderStatus"];
export type ProviderId = ProviderStatus["id"];

export const PROVIDER_LABELS: Readonly<Record<ProviderId, string>> = {
  alpaca: "Alpaca",
  binance: "Binance",
};

export function useProviders() {
  const ready = useEngineStatus((s) => s.status.kind === "ready");
  return useQuery({
    queryKey: queryKeys.providers(),
    queryFn: ({ signal }) => api("get", "/providers", { signal }),
    enabled: ready,
  });
}
