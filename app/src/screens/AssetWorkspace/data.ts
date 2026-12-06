/**
 * The Asset workspace's engine reads, and the pure rules that pick what it shows.
 *
 * Bars come through `fetchBars` (Arrow decoded off the main thread). A read that asks for
 * extended hours on a dataset the engine keeps in regular hours only (`bars.rth_only`) is
 * re-read in regular hours, and the engine's hint travels with the page so the toolbar can
 * say why the toggle is off.
 *
 * The latest page is a cached query (`useBars`); `useBarWindow` grows it into the chart's
 * window as the chart scrolls (older pages before it, newer ones after a trim) and patches
 * changed ranges when the engine reports them. A bar far back in history (an issue opened
 * from Data) replaces the window with one read around it, which then grows the same way. Every response carries the request key it
 * was asked under and is dropped unless that key is still current.
 */

import {
  keepPreviousData,
  useMutation,
  useQuery,
  useQueryClient,
} from "@tanstack/react-query";
import {
  useCallback,
  useEffect,
  useLayoutEffect,
  useRef,
  useState,
} from "react";

import {
  type BarsDisplay,
  type BarsPage,
  type Timeframe,
  fetchBars,
} from "../../engine/bars";
import { zoneFor } from "../../shared/time";
import { api } from "../../engine/client";
import { EngineApiError } from "../../engine/errors";
import { type DataUpdated, onDataUpdated } from "../../engine/events";
import { queryKeys } from "../../engine/queries";
import type { components } from "../../engine/schema";
import { useEngineStatus } from "../../state/engineStatus";
import {
  type BarWindow,
  WINDOW_CAP,
  aroundSpan,
  bordersEdge,
  clipToWindow,
  mergeNewer,
  mergeOlder,
  overlapsWindow,
  replaceRange,
  requestKey,
  windowFromPage,
} from "./window";

export type Instrument = components["schemas"]["Instrument"];
export type Coverage = components["schemas"]["Coverage"];
export type Issue = components["schemas"]["IssueOut"];
export type CorporateAction = components["schemas"]["CorporateActionOut"];
export type Sessions = "regular" | "all";

/** Bars per read: the latest page, and each page loaded while scrolling. */
export const BAR_LIMIT = 5000;
/** A page loads when the visible range comes within this many bars of the window's edge. */
export const EDGE_BARS = 200;
/** After a failed page read, that direction waits this long before trying again. */
const EDGE_RETRY_MS = 5000;
/** Issues listed in the Evidence drawer. */
export const ISSUE_LIMIT = 50;

export const TIMEFRAMES: readonly Timeframe[] = [
  "1m",
  "5m",
  "15m",
  "30m",
  "1h",
  "4h",
  "1D",
  "1W",
  "1M",
];

export function isTimeframe(tf: string): tf is Timeframe {
  return (TIMEFRAMES as readonly string[]).includes(tf);
}

export function isIntraday(tf: Timeframe): boolean {
  return tf !== "1D" && tf !== "1W" && tf !== "1M";
}

/** Timeframes with more than 500 bars a day on a 24/7 market (crypto 1m: 1440). */
export const TOD_REASON = "needs a timeframe of 5m or higher on 24/7 markets";

/**
 * Why the indicator cannot be drawn on this dataset, or null. The engine refuses
 * time-of-day relative volume above 500 bars a day (crypto 1m). The engine counts regular-session
 * bars, so equity 1m is allowed even though extended hours give it up to about 960 slots a day;
 * its n is capped at 60 for that reason (ruling C12).
 */
export function dataBlocker(
  id: string,
  tf: Timeframe,
  assetClass: string | undefined,
): string | null {
  return id === "relvol_tod" && assetClass === "crypto" && tf === "1m"
    ? TOD_REASON
    : null;
}

export function isEquity(instrument: Instrument | undefined): boolean {
  return (
    instrument?.asset_class === "equity" || instrument?.asset_class === "etf"
  );
}

/** Instruments by symbol. */
export function sortInstruments(list: readonly Instrument[]): Instrument[] {
  return [...list].sort((a, b) => a.symbol.localeCompare(b.symbol));
}

/** The first instrument (by symbol) that has bars, else the first instrument. */
export function defaultInstrument(
  instruments: readonly Instrument[],
  withBars: ReadonlySet<number>,
): Instrument | undefined {
  const sorted = sortInstruments(instruments);
  return sorted.find((i) => withBars.has(i.id)) ?? sorted[0];
}

/** The instrument's timeframes that have a dataset, shortest first. */
export function datasetTimeframes(coverage: readonly Coverage[]): Timeframe[] {
  const present = new Set(coverage.map((c) => c.timeframe));
  return TIMEFRAMES.filter((tf) => present.has(tf));
}

/** The chosen timeframe if it has a dataset, else the settings' default, else 1h, else the shortest. */
export function pickTimeframe(
  available: readonly Timeframe[],
  chosen: Timeframe | null,
  settingsDefault: string | undefined,
): Timeframe {
  const fallback =
    settingsDefault !== undefined && isTimeframe(settingsDefault)
      ? settingsDefault
      : "1h";
  for (const tf of [chosen, fallback, "1h" as const]) {
    if (tf !== null && available.includes(tf)) return tf;
  }
  return available[0] ?? fallback;
}

/** The timeframe's datasets, the primary first. */
export function sourcesFor(
  coverage: readonly Coverage[],
  tf: string,
): Coverage[] {
  return coverage
    .filter((c) => c.timeframe === tf)
    .sort((a, b) => Number(b.is_primary) - Number(a.is_primary));
}

// ---- Queries ---------------------------------------------------------------------------

function useReady(): boolean {
  return useEngineStatus((s) => s.status.kind === "ready");
}

/** Instrument ids with at least one stored bar. */
export function useInstrumentsWithBars() {
  const ready = useReady();
  return useQuery({
    queryKey: queryKeys.coverage(),
    queryFn: ({ signal }) =>
      api("get", "/coverage", { query: { limit: 500 }, signal }),
    select: (page) =>
      new Set(
        page.items.filter((c) => c.bar_count > 0).map((c) => c.instrument_id),
      ),
    enabled: ready,
  });
}

/** The query behind `useCoverage`, shared so a prefetch warms the very same entry. */
export const coverageQuery = (instrumentId: number) => ({
  queryKey: queryKeys.coverage(instrumentId),
  queryFn: ({ signal }: { signal: AbortSignal }) =>
    api("get", "/instruments/{instrument_id}/coverage", {
      path: { instrument_id: instrumentId },
      signal,
    }),
});

export function useCoverage(instrumentId: number | undefined) {
  const ready = useReady();
  return useQuery({
    ...coverageQuery(instrumentId ?? -1),
    enabled: ready && instrumentId !== undefined,
  });
}

export function useCorporateActions(instrumentId: number | undefined) {
  const ready = useReady();
  return useQuery({
    queryKey: queryKeys.instruments.corporateActions(instrumentId ?? -1),
    queryFn: ({ signal }) =>
      api("get", "/instruments/{instrument_id}/corporate-actions", {
        path: { instrument_id: instrumentId ?? -1 },
        signal,
      }),
    enabled: ready && instrumentId !== undefined,
  });
}

/**
 * Make `source` the instrument's primary for `tf`. On success coverage is read again (the
 * primary badge moves) and the timeframe's cached bar pages are marked stale; `onDone` then
 * lets the caller switch the chart to the new primary.
 */
export function useSetPrimary(onDone?: (source: string) => void) {
  const qc = useQueryClient();
  return useMutation<
    Coverage[],
    Error,
    { instrumentId: number; tf: Timeframe; source: string }
  >({
    mutationFn: ({ instrumentId, tf, source }) =>
      api("put", "/instruments/{instrument_id}/coverage/primary", {
        path: { instrument_id: instrumentId },
        body: { source, tf },
      }),
    onSuccess: async (_rows, { instrumentId, tf, source }) => {
      // Stale, not refetched: the chart reads its new key next, which fetches by itself.
      void qc.invalidateQueries({
        predicate: (q) =>
          q.queryKey[0] === "bars" &&
          q.queryKey[1] === instrumentId &&
          q.queryKey[2] === tf,
        refetchType: "none",
      });
      await Promise.all([
        qc.invalidateQueries({ queryKey: queryKeys.coverage(instrumentId) }),
        qc.invalidateQueries({ queryKey: queryKeys.coverage(), exact: true }),
      ]);
      onDone?.(source);
    },
  });
}

/** Queue a sync of one timeframe of one instrument (`POST /sync`). */
export function useSyncDataset() {
  return useMutation<
    components["schemas"]["SyncSubmitted"],
    Error,
    { instrumentId: number; tf: Timeframe }
  >({
    mutationFn: ({ instrumentId, tf }) =>
      api("post", "/sync", {
        body: { instrument_ids: [instrumentId], timeframes: [tf] },
      }),
  });
}

export interface DatasetSel {
  instrumentId: number;
  tf: Timeframe;
  source: string;
}

export function useIssues(dataset: DatasetSel | null) {
  const ready = useReady();
  const query = {
    instrument_id: dataset?.instrumentId ?? -1,
    tf: dataset?.tf ?? "",
    source: dataset?.source ?? "",
    limit: ISSUE_LIMIT,
  };
  return useQuery({
    queryKey: queryKeys.issues(query),
    queryFn: ({ signal }) => api("get", "/issues", { query, signal }),
    enabled: ready && dataset !== null,
  });
}

export interface LoadedBars {
  page: BarsPage;
  /** The sessions the page was read with. */
  sessions: Sessions;
  /** The engine's hint when it refused extended hours for this dataset. */
  rthOnlyHint: string | null;
  /** The dataset the page belongs to (a placeholder page may outlive the selection). */
  dataset: DatasetSel;
  /** The request key the page was read under (`requestKey`). */
  key: string;
  /** The display zone the page's `tsDisplay` is in. */
  zone: string;
}

export async function loadBars(
  dataset: DatasetSel,
  sessions: Sessions,
  display: BarsDisplay,
  signal?: AbortSignal,
): Promise<LoadedBars> {
  const zone = zoneFor(
    display.tz,
    display.assetClass,
    display.instrumentTz,
    dataset.tf,
  );
  const key = requestKey(dataset, sessions, zone);
  const read = (s: Sessions) =>
    fetchBars(
      {
        instrumentId: dataset.instrumentId,
        tf: dataset.tf,
        source: dataset.source,
        adjust: "split",
        sessions: s,
        limit: BAR_LIMIT,
        ...(signal ? { signal } : {}),
      },
      display,
    );
  try {
    return {
      page: await read(sessions),
      sessions,
      rthOnlyHint: null,
      dataset,
      key,
      zone,
    };
  } catch (err) {
    if (
      sessions === "all" &&
      err instanceof EngineApiError &&
      err.code === "bars.rth_only"
    ) {
      return {
        page: await read("regular"),
        sessions: "regular",
        rthOnlyHint: err.hint ?? err.message,
        dataset,
        key,
        zone,
      };
    }
    throw err;
  }
}

/** How long a latest page counts as fresh: opening an asset within it reads the cache. */
export const BARS_STALE_MS = 30_000;

/** The cache key of a dataset's latest page. A prefetch must use this very key. */
export function barsQueryKey(
  dataset: DatasetSel | null,
  sessions: Sessions,
  display: BarsDisplay,
) {
  return queryKeys.bars(
    {
      instrument_id: dataset?.instrumentId ?? -1,
      tf: dataset?.tf ?? "1h",
      source: dataset?.source ?? null,
      sessions,
      adjust: "split",
      limit: BAR_LIMIT,
    },
    zoneFor(
      display.tz,
      display.assetClass,
      display.instrumentTz,
      dataset?.tf ?? "1h",
    ),
  );
}

/**
 * The sessions the Asset screen reads before the user chooses: extended hours do not exist
 * for crypto or for daily and longer bars ("all"); equities take the settings' choice.
 */
export function defaultSessions(
  instrument: Instrument | undefined,
  tf: Timeframe,
  settingsSessions: string | undefined,
): Sessions {
  if (!isEquity(instrument) || !isIntraday(tf)) return "all";
  return settingsSessions === "all" ? "all" : "regular";
}

export function useBars(
  dataset: DatasetSel | null,
  sessions: Sessions,
  display: BarsDisplay,
) {
  const ready = useReady();
  return useQuery({
    queryKey: barsQueryKey(dataset, sessions, display),
    queryFn: ({ signal }) => {
      if (!dataset) throw new Error("no dataset");
      return loadBars(dataset, sessions, display, signal);
    },
    enabled: ready && dataset !== null,
    // The old chart stays up while another timeframe or symbol loads: no blank flash.
    placeholderData: keepPreviousData,
    staleTime: BARS_STALE_MS,
  });
}

// ---- The bar window ----------------------------------------------------------------------

interface WindowState {
  win: BarWindow;
  /** The sessions the window is read in (regular after an `rth_only` refusal). */
  sessions: Sessions;
  /** The latest page the window was built from or last refreshed by. */
  firstPage: BarsPage;
}

export type Edge = "older" | "newer";

function isAbort(err: unknown): boolean {
  return err instanceof DOMException && err.name === "AbortError";
}

/**
 * The chart's window for the current request. `loaded` is the latest-page query's data
 * (possibly a placeholder from the previous request); `currentKey` the request now wanted.
 *
 * Until a page for `currentKey` arrives, the previous window is returned unchanged, so the
 * old chart stays up. `loadEdge` reads the next page past one edge (one read per direction
 * at a time); `data.updated` events that touch the window re-read just their range.
 * `loadAround` swaps the window for one `start`/`end` read centred on a ts, keeping the
 * engine's has-more flags so both edges stay loadable; it resolves true once that window
 * is in place for the current request (false if the read failed, was empty or went stale).
 * `reload` cancels the reads in flight and has the next latest page rebuild the window.
 */
export function useBarWindow(
  loaded: LoadedBars | undefined,
  currentKey: string | null,
  display: BarsDisplay,
): {
  win: BarWindow | null;
  loadEdge: (edge: Edge) => void;
  loadAround: (ts: number) => Promise<boolean>;
  reload: () => void;
} {
  const [state, setState] = useState<WindowState | null>(null);
  // Reload asked for: the next latest page builds a fresh window instead of being patched in.
  const [rebuild, setRebuild] = useState(false);

  // A latest page for the current request: the first one builds the window; a refetch of
  // it (focus, reconnect) is patched in, unless the window was trimmed away from the end.
  let current = state;
  const fresh = loaded?.key === currentKey ? loaded : undefined;
  if (fresh && state?.firstPage !== fresh.page) {
    const same = state?.win.key === fresh.key;
    let win: BarWindow;
    if (state && same && !rebuild) {
      win = state.win.hasMoreAfter
        ? state.win
        : replaceRange(state.win, fresh.page);
    } else {
      win = windowFromPage(fresh.page, {
        key: fresh.key,
        instrumentId: fresh.dataset.instrumentId,
        tf: fresh.dataset.tf,
        source: fresh.dataset.source,
        zone: fresh.zone,
      });
    }
    current = { win, sessions: fresh.sessions, firstPage: fresh.page };
    setState(current);
    if (rebuild) setRebuild(false);
  }

  const stateRef = useRef(current);
  const keyRef = useRef(currentKey);
  const displayRef = useRef(display);
  useLayoutEffect(() => {
    stateRef.current = current;
    keyRef.current = currentKey;
    displayRef.current = display;
  });

  const inflight = useRef(new Map<Edge, AbortController>());
  const retryAt = useRef(new Map<Edge, number>());
  const ranges = useRef(new Set<AbortController>());
  const rangeChain = useRef<Promise<void>>(Promise.resolve());
  const around = useRef<AbortController | null>(null);

  const cancelReads = useCallback(() => {
    for (const c of inflight.current.values()) c.abort();
    inflight.current.clear();
    retryAt.current.clear();
    around.current?.abort();
    around.current = null;
    for (const c of ranges.current) c.abort();
    ranges.current.clear();
  }, []);

  // Another request: whatever is still being read for the old one is cancelled.
  useEffect(() => cancelReads, [currentKey, cancelReads]);

  /** Drop the reads in flight; the next latest page then builds a fresh window. */
  const reload = useCallback(() => {
    cancelReads();
    setRebuild(true);
  }, [cancelReads]);

  /** Apply `update` to the window if it still belongs to `key`. */
  const apply = useCallback(
    (key: string, update: (s: WindowState) => WindowState) => {
      if (key !== keyRef.current) return; // a response for an old request: dropped
      setState((s) => (s?.win.key === key ? update(s) : s));
    },
    [],
  );

  const loadEdge = useCallback(
    (edge: Edge) => {
      const s = stateRef.current;
      if (!s) return;
      if (s.win.key !== keyRef.current) return;
      const { win } = s;
      const more = edge === "older" ? win.hasMoreBefore : win.hasMoreAfter;
      const at = edge === "older" ? win.ts[0] : win.ts[win.ts.length - 1];
      if (!more || at === undefined || inflight.current.has(edge)) return;
      if (Date.now() < (retryAt.current.get(edge) ?? 0)) return;
      const controller = new AbortController();
      inflight.current.set(edge, controller);
      const key = win.key;
      const base = {
        instrumentId: win.instrumentId,
        tf: win.tf,
        source: win.source,
        adjust: "split" as const,
        sessions: s.sessions,
        limit: BAR_LIMIT,
        signal: controller.signal,
      };
      const read =
        edge === "older"
          ? fetchBars({ ...base, before: at }, displayRef.current)
          : fetchBars({ ...base, after: at }, displayRef.current);
      read
        .then((page) => {
          // Read against an edge that has since moved (a merge at the other end trimmed
          // it): merging would leave a hole, so the page is dropped and the next scroll to
          // this edge reads again from where it is now.
          retryAt.current.delete(edge);
          apply(key, (st) => {
            if (!bordersEdge(st.win, edge, at)) return st;
            return {
              ...st,
              win:
                edge === "older"
                  ? mergeOlder(st.win, page).win
                  : mergeNewer(st.win, page).win,
            };
          });
        })
        .catch((err: unknown) => {
          // The window stays as it is; scrolling to the edge again retries after a pause.
          if (!isAbort(err) && key === keyRef.current)
            retryAt.current.set(edge, Date.now() + EDGE_RETRY_MS);
        })
        .finally(() => {
          if (inflight.current.get(edge) === controller)
            inflight.current.delete(edge);
        });
    },
    [apply],
  );

  const loadAround = useCallback(
    (ts: number): Promise<boolean> => {
      const s = stateRef.current;
      if (!s) return Promise.resolve(false);
      if (s.win.key !== keyRef.current) return Promise.resolve(false);
      // Edge pages read against the window being replaced would not border the new one.
      for (const c of inflight.current.values()) c.abort();
      inflight.current.clear();
      retryAt.current.clear();
      around.current?.abort();
      const controller = new AbortController();
      around.current = controller;
      const { win, sessions } = s;
      const key = win.key;
      const { start, end } = aroundSpan(ts, win.tf, BAR_LIMIT);
      return fetchBars(
        {
          instrumentId: win.instrumentId,
          tf: win.tf,
          source: win.source,
          adjust: "split",
          sessions,
          start,
          end,
          limit: BAR_LIMIT,
          signal: controller.signal,
        },
        displayRef.current,
      )
        .then((page) => {
          if (key !== keyRef.current || page.ts.length === 0) return false;
          // A fresh window from one page: its own tsDisplay, strictly increasing (R12).
          apply(key, (st) => ({
            ...st,
            win: windowFromPage(page, {
              key,
              instrumentId: st.win.instrumentId,
              tf: st.win.tf,
              source: st.win.source,
              zone: st.win.zone,
            }),
          }));
          return true;
        })
        .catch(() => false)
        .finally(() => {
          if (around.current === controller) around.current = null;
        });
    },
    [apply],
  );

  // The engine changed a range of a dataset: re-read the part the window shows, in order.
  useEffect(
    () =>
      onDataUpdated((event: DataUpdated) => {
        const s = stateRef.current;
        if (!s) return;
        if (s.win.key !== keyRef.current) return;
        const { win } = s;
        if (
          event.instrument_id !== win.instrumentId ||
          event.tf !== win.tf ||
          event.source !== win.source ||
          event.start_ts === null ||
          event.end_ts === null ||
          !overlapsWindow(win, event.start_ts, event.end_ts)
        )
          return;
        const n = win.ts.length;
        const start = win.hasMoreBefore
          ? Math.max(event.start_ts, win.ts[0] ?? event.start_ts)
          : event.start_ts;
        const end = win.hasMoreAfter
          ? Math.min(event.end_ts, win.ts[n - 1] ?? event.end_ts)
          : event.end_ts;
        const key = win.key;
        const sessions = s.sessions;
        const controller = new AbortController();
        ranges.current.add(controller);
        rangeChain.current = rangeChain.current.then(async () => {
          try {
            if (controller.signal.aborted) return;
            const page = await fetchBars(
              {
                instrumentId: win.instrumentId,
                tf: win.tf,
                source: win.source,
                adjust: "split",
                sessions,
                start,
                end,
                limit: WINDOW_CAP,
                signal: controller.signal,
              },
              displayRef.current,
            );
            // Clipped to the window as it is now: it may have been trimmed since the
            // range was chosen, and nothing may land past an edge with more beyond it.
            apply(key, (st) => ({
              ...st,
              win: replaceRange(st.win, clipToWindow(st.win, page)),
            }));
          } catch {
            // Kept as it was; the next refresh of this range (or a reload) brings it.
          } finally {
            ranges.current.delete(controller);
          }
        });
      }),
    [apply],
  );

  return { win: current?.win ?? null, loadEdge, loadAround, reload };
}
