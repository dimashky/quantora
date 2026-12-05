/**
 * The Watchlists screen's engine reads and writes, and its pure rules (how fresh a row is,
 * where a reordered list lands).
 *
 * Reordering and removing are optimistic: the cache changes at once and is put back if the
 * engine refuses. Everything else waits for the engine and then reads the lists again.
 * `prefetchBars` warms the cache with exactly the page the Asset screen reads first.
 */

import {
  type QueryClient,
  useMutation,
  useQuery,
  useQueryClient,
} from "@tanstack/react-query";
import { useEffect, useRef, useState } from "react";

import { api } from "../../engine/client";
import type { EngineApiError } from "../../engine/errors";
import { onDataUpdated } from "../../engine/events";
import { queryKeys } from "../../engine/queries";
import type { components } from "../../engine/schema";
import { useEngineStatus } from "../../state/engineStatus";
import { instrumentsQuery } from "../../shared/instruments";
import { settingsQuery } from "../../shared/settings";
import { type SymbolHit, ensureInstrument } from "../../shared/symbols";
import type { Timeframe } from "../../engine/bars";
import {
  BARS_STALE_MS,
  barsQueryKey,
  coverageQuery,
  datasetTimeframes,
  defaultSessions,
  loadBars,
  pickTimeframe,
  sourcesFor,
} from "../AssetWorkspace/data";

export type Watchlist = components["schemas"]["Watchlist"];
export type WatchlistItem = components["schemas"]["WatchlistItem"];
export type SyncSubmitted = components["schemas"]["SyncSubmitted"];

function useReady(): boolean {
  return useEngineStatus((s) => s.status.kind === "ready");
}

// ---- Freshness ---------------------------------------------------------------------------

const MIN_MS = 60_000;
const HOUR_MS = 3_600_000;
const DAY_MS = 86_400_000;

const TF_MS: Readonly<Record<string, number>> = {
  "1m": MIN_MS,
  "5m": 5 * MIN_MS,
  "15m": 15 * MIN_MS,
  "30m": 30 * MIN_MS,
  "1h": HOUR_MS,
  "4h": 4 * HOUR_MS,
  "1D": DAY_MS,
  "1W": 7 * DAY_MS,
  "1M": 30 * DAY_MS,
};

export interface Freshness {
  text: string;
  /** Never synced, or older than twice the dataset's timeframe. */
  stale: boolean;
}

/**
 * "Updated 3 h ago" from the last sync. Stale when never synced or older than 2x the
 * timeframe the row's numbers come from (a day when it has no dataset).
 */
export function freshness(
  item: Pick<WatchlistItem, "last_synced_at" | "timeframe">,
  now: number,
): Freshness {
  const synced = item.last_synced_at;
  if (synced === null) return { text: "Never synced", stale: true };
  const age = Math.max(0, now - synced);
  const limit = 2 * (TF_MS[item.timeframe ?? "1D"] ?? DAY_MS);
  let text: string;
  if (age < MIN_MS) text = "Updated just now";
  else if (age < HOUR_MS)
    text = `Updated ${String(Math.floor(age / MIN_MS))} min ago`;
  else if (age < DAY_MS)
    text = `Updated ${String(Math.floor(age / HOUR_MS))} h ago`;
  else text = `Updated ${String(Math.floor(age / DAY_MS))} d ago`;
  return { text, stale: age > limit };
}

/** The wall clock, read again every 30 seconds so "3 h ago" keeps up. */
export function useNow(): number {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    const id = window.setInterval(() => {
      setNow(Date.now());
    }, 30_000);
    return () => {
      window.clearInterval(id);
    };
  }, []);
  return now;
}

/** "+1.25%", "−2.00%" (a true minus sign, U+2212, as the Asset legend), "0.00%". */
export function formatChange(pct: number): string {
  const text = Math.abs(pct).toFixed(2);
  if (Number(text) === 0) return `${text}%`;
  return `${pct > 0 ? "+" : "\u2212"}${text}%`;
}

export function changeDirection(pct: number | null): "rise" | "fall" | null {
  if (pct === null || Number(Math.abs(pct).toFixed(2)) === 0) return null;
  return pct > 0 ? "rise" : "fall";
}

// ---- Order -------------------------------------------------------------------------------

/** `ids` with `id` moved `delta` places (clamped); the same array when nothing moves. */
export function moveId(ids: readonly number[], id: number, delta: number) {
  const from = ids.indexOf(id);
  if (from < 0) return [...ids];
  return moveTo(ids, id, from + delta);
}

/** `ids` with `id` taken out and put at index `to` (clamped). */
export function moveTo(ids: readonly number[], id: number, to: number) {
  const from = ids.indexOf(id);
  const out = [...ids];
  if (from < 0) return out;
  const target = Math.max(0, Math.min(out.length - 1, to));
  out.splice(from, 1);
  out.splice(target, 0, id);
  return out;
}

// ---- Queries and mutations ---------------------------------------------------------------

export function useWatchlists() {
  const ready = useReady();
  const qc = useQueryClient();
  // A sync reports data.updated per page: read the lists again once the burst settles.
  useEffect(() => {
    let timer: number | undefined;
    const off = onDataUpdated(() => {
      window.clearTimeout(timer);
      timer = window.setTimeout(() => {
        void qc.invalidateQueries({ queryKey: queryKeys.watchlists() });
      }, 1000);
    });
    return () => {
      off();
      window.clearTimeout(timer);
    };
  }, [qc]);
  return useQuery({
    queryKey: queryKeys.watchlists(),
    queryFn: ({ signal }) => api("get", "/watchlists", { signal }),
    enabled: ready,
    staleTime: 15_000,
  });
}

function useInvalidateLists() {
  const qc = useQueryClient();
  return () => qc.invalidateQueries({ queryKey: queryKeys.watchlists() });
}

export function useCreateList() {
  const invalidate = useInvalidateLists();
  return useMutation<
    components["schemas"]["WatchlistMeta"],
    EngineApiError,
    string
  >({
    mutationFn: (name) => api("post", "/watchlists", { body: { name } }),
    onSuccess: invalidate,
  });
}

export function useRenameList() {
  const invalidate = useInvalidateLists();
  return useMutation<
    components["schemas"]["WatchlistMeta"],
    EngineApiError,
    { id: number; name: string }
  >({
    mutationFn: ({ id, name }) =>
      api("patch", "/watchlists/{watchlist_id}", {
        path: { watchlist_id: id },
        body: { name },
      }),
    onSuccess: invalidate,
  });
}

export function useDeleteList() {
  const invalidate = useInvalidateLists();
  return useMutation<unknown, EngineApiError, number>({
    mutationFn: (id) =>
      api("delete", "/watchlists/{watchlist_id}", {
        path: { watchlist_id: id },
      }),
    onSuccess: invalidate,
  });
}

/** Apply `change` to the cached lists now; the returned function puts them back. */
function patchLists(
  qc: QueryClient,
  change: (lists: Watchlist[]) => Watchlist[],
): () => void {
  const key = queryKeys.watchlists();
  const before = qc.getQueryData<Watchlist[]>(key);
  if (before) qc.setQueryData(key, change(before));
  return () => {
    qc.setQueryData(key, before);
  };
}

export function useReorderLists() {
  const qc = useQueryClient();
  const invalidate = useInvalidateLists();
  return useMutation<
    unknown,
    EngineApiError,
    number[],
    { rollback: () => void }
  >({
    mutationFn: (ids) => api("put", "/watchlists/order", { body: ids }),
    onMutate: async (ids) => {
      await qc.cancelQueries({ queryKey: queryKeys.watchlists() });
      const rollback = patchLists(qc, (lists) =>
        ids.flatMap((id, sort) => {
          const l = lists.find((x) => x.id === id);
          return l ? [{ ...l, sort }] : [];
        }),
      );
      return { rollback };
    },
    onError: (_err, _ids, ctx) => {
      ctx?.rollback();
    },
    onSettled: invalidate,
  });
}

/** Replace a list's items (their order is the list's order). */
export function useSetItems() {
  const qc = useQueryClient();
  const invalidate = useInvalidateLists();
  return useMutation<
    unknown,
    EngineApiError,
    { listId: number; ids: number[] },
    { rollback: () => void }
  >({
    mutationFn: ({ listId, ids }) =>
      api("put", "/watchlists/{watchlist_id}/items", {
        path: { watchlist_id: listId },
        body: ids,
      }),
    onMutate: async ({ listId, ids }) => {
      await qc.cancelQueries({ queryKey: queryKeys.watchlists() });
      const rollback = patchLists(qc, (lists) =>
        lists.map((l) => {
          if (l.id !== listId) return l;
          const known = new Map(l.items.map((i) => [i.instrument_id, i]));
          // Only a removal is shown ahead of the engine: an addition needs its stats.
          return ids.every((id) => known.has(id))
            ? { ...l, items: ids.flatMap((id) => known.get(id) ?? []) }
            : l;
        }),
      );
      return { rollback };
    },
    onError: (_err, _vars, ctx) => {
      ctx?.rollback();
    },
    onSettled: invalidate,
  });
}

/**
 * Add a search hit to a list: an unknown symbol joins the library first
 * (`POST /instruments`), then the list's items are set with it appended.
 */
export function useAddSymbol() {
  const qc = useQueryClient();
  const invalidate = useInvalidateLists();
  return useMutation<
    number,
    EngineApiError,
    { listId: number; current: readonly number[]; hit: SymbolHit }
  >({
    mutationFn: async ({ listId, current, hit }) => {
      const id = await ensureInstrument(hit);
      if (!current.includes(id)) {
        await api("put", "/watchlists/{watchlist_id}/items", {
          path: { watchlist_id: listId },
          body: [...current, id],
        });
      }
      return id;
    },
    onSettled: async () => {
      await Promise.all([
        invalidate(),
        qc.invalidateQueries({ queryKey: queryKeys.instruments.all() }),
      ]);
    },
  });
}

export function useSyncList() {
  return useMutation<SyncSubmitted, EngineApiError, number>({
    mutationFn: (id) =>
      api("post", "/sync/watchlist/{watchlist_id}", {
        path: { watchlist_id: id },
      }),
  });
}

// ---- Prefetch ----------------------------------------------------------------------------

/** How long the pointer or focus rests on a row before its bars are fetched. */
export const PREFETCH_DWELL_MS = 150;

/**
 * Warm the cache with the page the Asset screen reads first for this instrument: its latest
 * 5,000 bars of the timeframe and source Asset would open on. It resolves the same inputs
 * (instrument, coverage, settings) from the same cache entries and builds the key with the
 * same `barsQueryKey`, so opening the row hits the cache. `tf` is the timeframe the user
 * chose, or null for the default (opening from a watchlist always starts afresh).
 * Failures are ignored: the Asset screen reads again and shows them.
 */
export async function prefetchBars(
  qc: QueryClient,
  instrumentId: number,
  tf: Timeframe | null = null,
): Promise<void> {
  try {
    const [instruments, coverage, settings] = await Promise.all([
      qc.query({ ...instrumentsQuery(), staleTime: "static" }),
      qc.query({ ...coverageQuery(instrumentId), staleTime: "static" }),
      qc.query({ ...settingsQuery(), staleTime: "static" }),
    ]);
    const instrument = instruments.find((i) => i.id === instrumentId);
    const available = datasetTimeframes(coverage);
    if (!instrument || available.length === 0) return;
    const picked = pickTimeframe(available, tf, settings.default_tf);
    const source = sourcesFor(coverage, picked)[0]?.source;
    if (source === undefined) return;
    const dataset = { instrumentId, tf: picked, source };
    const sessions = defaultSessions(instrument, picked, settings.sessions);
    const display = {
      tz: settings.display_tz,
      assetClass: instrument.asset_class,
      instrumentTz: instrument.tz,
    };
    await qc.query({
      queryKey: barsQueryKey(dataset, sessions, display),
      queryFn: ({ signal }) => loadBars(dataset, sessions, display, signal),
      staleTime: BARS_STALE_MS,
    });
  } catch {
    /* the Asset screen reads again, and reports it there */
  }
}

/**
 * One timer per row: `start` begins a dwell unless one is running, `cancel` ends it. A
 * pointer moving about on a row starts nothing new; `onDwell` fires once per dwell.
 */
export function useDwell(onDwell: (id: number) => void, delayMs: number) {
  const timers = useRef(new Map<number, number>());
  const latest = useRef(onDwell);
  useEffect(() => {
    latest.current = onDwell;
  });
  useEffect(() => {
    const running = timers.current;
    return () => {
      for (const t of running.values()) window.clearTimeout(t);
      running.clear();
    };
  }, []);
  return {
    start: (id: number) => {
      if (timers.current.has(id)) return;
      timers.current.set(
        id,
        window.setTimeout(() => {
          timers.current.delete(id);
          latest.current(id);
        }, delayMs),
      );
    },
    cancel: (id: number) => {
      const t = timers.current.get(id);
      if (t === undefined) return;
      window.clearTimeout(t);
      timers.current.delete(id);
    },
  };
}
