/**
 * Keep the open chart current: while a provider dataset is on screen, the app is not
 * offline and the window is visible, ask the engine for a small catch-up sync each time a
 * candle may have closed. New bars reach the chart through `data.updated`, like any sync.
 * The forming candle comes from a separate feed. This hook only syncs finished bars.
 */

import { useEffect, useRef, useState } from "react";

import type { Timeframe } from "../../engine/bars";
import { api } from "../../engine/client";
import { type DatasetSel, isIntraday } from "./data";

/** A check lands this long after the close, so the provider has the finished candle. */
export const FOLLOW_GRACE_MS = 5_000;

const MIN = 60_000;
const TF_MS: Readonly<Record<Timeframe, number>> = {
  "1m": MIN,
  "5m": 5 * MIN,
  "15m": 15 * MIN,
  "30m": 30 * MIN,
  "1h": 60 * MIN,
  "4h": 240 * MIN,
  "1D": 1440 * MIN,
  "1W": 10080 * MIN,
  "1M": 43200 * MIN,
};

/**
 * How often a timeframe is checked: the timeframe itself, kept between 1 and 5 minutes
 * (every provider close, Alpaca's 15-minute delay and the 09:30-anchored derived bars
 * land on a 5-minute mark); daily and longer, every 15 minutes.
 */
function followInterval(tf: Timeframe): number {
  if (!isIntraday(tf)) return 15 * MIN;
  return Math.min(Math.max(TF_MS[tf], MIN), 5 * MIN);
}

/** The next check at or after `now`: the next interval mark, plus the grace. */
export function nextFollowCheck(now: number, tf: Timeframe): number {
  const every = followInterval(tf);
  return (
    Math.floor((now - FOLLOW_GRACE_MS) / every) * every +
    every +
    FOLLOW_GRACE_MS
  );
}

/** Imported data (and bars derived from it) has no provider to sync from. */
export function followable(source: string): boolean {
  return !source.startsWith("import:") && !source.startsWith("derived:import:");
}

/**
 * Follow `dataset` while `mode` is not offline. Returns whether it is being followed. A
 * refused sync (no provider connection, say) stops following until the dataset or the
 * mode changes.
 */
export function useFollowChart(
  dataset: DatasetSel | null,
  mode: string | undefined,
  liveClosedTs: number | null = null,
  savedTs?: number,
): boolean {
  const id = dataset?.instrumentId;
  const tf = dataset?.tf;
  const active =
    dataset !== null &&
    mode !== undefined &&
    mode !== "offline" &&
    followable(dataset.source);
  const key = active
    ? `${String(id)}:${String(tf)}:${dataset.source}:${mode}`
    : null;
  const [refused, setRefused] = useState<string | null>(null);
  const following = key !== null && refused !== key;
  const syncNow = useRef<(() => void) | null>(null);
  const observedClose = useRef<{ key: string; ts: number } | null>(null);

  useEffect(() => {
    if (!following || id === undefined || tf === undefined) return;
    let timer: number | undefined;
    let stopped = false;
    let pending = false;
    let catchUp = false;
    const run = (observed = false) => {
      if (stopped || document.visibilityState === "hidden") return;
      if (pending) {
        catchUp ||= observed;
        return;
      }
      pending = true;
      api("post", "/sync", {
        body: { instrument_ids: [id], timeframes: [tf], follow: true },
      })
        .catch(() => {
          if (stopped) return;
          stopped = true;
          window.clearTimeout(timer);
          setRefused(key);
        })
        .finally(() => {
          pending = false;
          if (catchUp) {
            catchUp = false;
            run(true);
          }
        });
    };
    syncNow.current = () => {
      run(true);
    };
    const schedule = () => {
      window.clearTimeout(timer);
      if (stopped || document.visibilityState === "hidden") return;
      const now = Date.now();
      timer = window.setTimeout(
        () => {
          run();
          schedule();
        },
        nextFollowCheck(now, tf) - now,
      );
    };
    const onVisibility = () => {
      if (document.visibilityState === "hidden") {
        window.clearTimeout(timer);
        return;
      }
      run();
      schedule();
    };
    if (document.visibilityState !== "hidden") {
      run();
      schedule();
    }
    document.addEventListener("visibilitychange", onVisibility);
    return () => {
      stopped = true;
      syncNow.current = null;
      window.clearTimeout(timer);
      document.removeEventListener("visibilitychange", onVisibility);
    };
  }, [following, id, tf, key]);

  useEffect(() => {
    if (!following || liveClosedTs === null) return;
    const previous = observedClose.current;
    if (previous?.key === key && liveClosedTs <= previous.ts) return;
    observedClose.current = { key, ts: liveClosedTs };
    if (
      (savedTs !== undefined && savedTs < liveClosedTs) ||
      (savedTs === undefined && previous?.key === key)
    ) {
      syncNow.current?.();
    }
  }, [following, key, liveClosedTs, savedTs]);

  return following;
}
