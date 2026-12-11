import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useMemo } from "react";

import { fetchBars } from "../../engine/bars";
import { onDataUpdated } from "../../engine/events";
import { queryKeys } from "../../engine/queries";
import { useEngineStatus } from "../../state/engineStatus";
import { keyZone } from "../../shared/time";
import type { WatchlistItem } from "../Watchlists/data";

export const TREND_RANGES = [5, 20, 60] as const;
export type TrendRange = (typeof TREND_RANGES)[number];
const TREND_LIMIT = TREND_RANGES[2] + 1;

export function useTrendBars(item: WatchlistItem) {
  const qc = useQueryClient();
  const ready = useEngineStatus((state) => state.status.kind === "ready");
  const id = item.instrument_id;
  const zone = keyZone(item.asset_class);
  const key = useMemo(
    () =>
      queryKeys.bars(
        {
          instrument_id: id,
          tf: "1D",
          adjust: "split",
          sessions: "all",
          limit: TREND_LIMIT,
        },
        zone,
      ),
    [id, zone],
  );

  useEffect(() => {
    let timer: number | undefined;
    const unsubscribe = onDataUpdated((event) => {
      if (event.instrument_id !== id || event.tf !== "1D") return;
      window.clearTimeout(timer);
      timer = window.setTimeout(() => {
        // The event client marks bar queries stale. Refetch only this mounted preview.
        void qc.refetchQueries({ type: "active", queryKey: key, exact: true });
      }, 350);
    });
    return () => {
      unsubscribe();
      window.clearTimeout(timer);
    };
  }, [id, qc, key]);

  return useQuery({
    queryKey: key,
    enabled: ready && item.timeframe === "1D",
    queryFn: ({ signal }) =>
      fetchBars(
        {
          instrumentId: id,
          tf: "1D",
          adjust: "split",
          sessions: "all",
          limit: TREND_LIMIT,
          signal,
        },
        { tz: "utc", assetClass: item.asset_class },
      ),
    staleTime: 30_000,
  });
}

export function trendWindow(
  ts: Float64Array,
  close: Float64Array,
  range: TrendRange,
) {
  const bars = [];
  for (let i = Math.max(0, ts.length - range - 1); i < ts.length; i += 1) {
    const date = ts[i];
    const price = close[i];
    // A corrupt close also invalidates a return measured through that range.
    if (
      date === undefined ||
      price === undefined ||
      !Number.isFinite(date) ||
      !Number.isFinite(price) ||
      price <= 0
    ) {
      bars.length = 0;
      continue;
    }
    bars.push({ date, price });
  }
  return bars;
}
