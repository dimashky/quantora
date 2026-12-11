/** The Dashboard's reads: what its sections need beyond the watchlist and system queries. */

import { useQuery } from "@tanstack/react-query";

import { api } from "../../engine/client";
import { queryKeys } from "../../engine/queries";
import { useEngineStatus } from "../../state/engineStatus";

import { changeDirection, type WatchlistItem } from "../Watchlists/data";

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

export const PULSE_MARKETS = ["Stocks & ETFs", "Crypto"] as const;
export type PulseMarket = (typeof PULSE_MARKETS)[number];

const PULSE_DATES = {
  "Stocks & ETFs": new Intl.DateTimeFormat("en-GB", {
    day: "numeric",
    month: "short",
    year: "numeric",
    timeZone: "America/New_York",
  }),
  Crypto: new Intl.DateTimeFormat("en-GB", {
    day: "numeric",
    month: "short",
    year: "numeric",
    timeZone: "UTC",
  }),
};

/** Use one session date per market. Weekly, monthly and earlier daily bars are not comparable. */
export function watchlistPulse(items: WatchlistItem[], market: PulseMarket) {
  const tracked = items.filter(({ asset_class }) =>
    market === "Crypto"
      ? asset_class === "crypto"
      : asset_class === "equity" || asset_class === "etf",
  );
  const daily = tracked.flatMap((item) =>
    item.timeframe === "1D" &&
    item.last_bar_ts !== null &&
    Number.isFinite(item.last_bar_ts)
      ? [{ item, ts: item.last_bar_ts }]
      : [],
  );
  const latest = daily.reduce((max, { ts }) => Math.max(max, ts), -Infinity);
  const format = PULSE_DATES[market];
  const date = latest === -Infinity ? null : format.format(latest);
  const breadth = { rise: 0, flat: 0, fall: 0 };
  const movers = daily.flatMap(({ item, ts }) => {
    const pct = item.change_pct;
    if (pct === null || !Number.isFinite(pct) || format.format(ts) !== date)
      return [];
    const direction = changeDirection(pct);
    breadth[direction ?? "flat"] += 1;
    return direction === null ? [] : [{ item, pct, direction }];
  });
  movers.sort(
    (a, b) =>
      Math.abs(b.pct) - Math.abs(a.pct) ||
      a.item.symbol.localeCompare(b.item.symbol),
  );
  return {
    tracked: tracked.length,
    date,
    breadth,
    comparable: breadth.rise + breadth.flat + breadth.fall,
    movers: movers.slice(0, 5),
  };
}
