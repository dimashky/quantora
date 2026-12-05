/**
 * Symbol search: the saved symbol list (`/instruments/search`, local, so it works offline),
 * a debounce for the typed word, and adding a hit to the library. Shared by SymbolPicker
 * and the command palette.
 */

import { keepPreviousData, useQuery } from "@tanstack/react-query";
import { useEffect, useState } from "react";

import { api } from "../engine/client";
import { queryKeys } from "../engine/queries";
import type { components } from "../engine/schema";
import { useEngineStatus } from "../state/engineStatus";

export type SymbolHit = components["schemas"]["SymbolHit"];

/** The most hits one search returns. */
export const SEARCH_LIMIT = 100;

const CLASS_LABELS: Readonly<Record<string, string>> = {
  equity: "Stock",
  etf: "ETF",
  crypto: "Crypto",
};

/** "Stock", "ETF", "Crypto", else the engine's word. */
export function assetClassLabel(assetClass: string): string {
  return CLASS_LABELS[assetClass] ?? assetClass;
}

/** `value`, but only after it has stopped changing for `ms`. */
export function useDebounced<T>(value: T, ms: number): T {
  const [settled, setSettled] = useState(value);
  useEffect(() => {
    const id = window.setTimeout(() => {
      setSettled(value);
    }, ms);
    return () => {
      window.clearTimeout(id);
    };
  }, [value, ms]);
  return settled;
}

/** Search the saved symbol list (local; works offline). `q` is already debounced. */
export function useSymbolSearch(q: string, limit: number = SEARCH_LIMIT) {
  const ready = useEngineStatus((s) => s.status.kind === "ready");
  const query = { q, limit };
  return useQuery({
    queryKey: queryKeys.instruments.search(query),
    queryFn: ({ signal }) =>
      api("get", "/instruments/search", { query, signal }),
    enabled: ready && q !== "",
    placeholderData: keepPreviousData,
    staleTime: 60_000,
  });
}

/**
 * The instrument id for a hit: its own when it is in the library, else the id of the
 * instrument `POST /instruments` adds. The caller refreshes the instruments cache.
 */
export async function ensureInstrument(hit: SymbolHit): Promise<number> {
  if (hit.instrument_id !== null && hit.instrument_id !== undefined)
    return hit.instrument_id;
  const added = await api("post", "/instruments", {
    body: { provider: hit.provider, provider_symbol: hit.provider_symbol },
  });
  return added.id;
}
