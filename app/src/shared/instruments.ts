/** The instrument list every screen reads. */

import { useQuery } from "@tanstack/react-query";

import { api } from "../engine/client";
import { queryKeys } from "../engine/queries";
import { useEngineStatus } from "../state/engineStatus";

/** The query behind `useInstruments`, shared so a prefetch warms the very same entry. */
export const instrumentsQuery = () => ({
  queryKey: queryKeys.instruments.list(),
  queryFn: ({ signal }: { signal: AbortSignal }) =>
    api("get", "/instruments", { signal }),
});

export function useInstruments() {
  const ready = useEngineStatus((s) => s.status.kind === "ready");
  return useQuery({ ...instrumentsQuery(), enabled: ready });
}
