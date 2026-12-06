/**
 * The Statistics tab's data: one `POST /analysis/stats` for the bars window on screen.
 *
 * Keyed like `useIndicators`: by the window (its request key, range and size) and the
 * sessions. A key change aborts the request in flight, and an answer for any other key is
 * dropped, even one that arrives after the key changed. While the answer for the current
 * key has not arrived the state is `loading` (never an old answer against new bars). The
 * request is skipped (`idle`) when the tab is not shown. A data update to the dataset
 * asks again.
 */

import {
  useCallback,
  useEffect,
  useLayoutEffect,
  useRef,
  useState,
} from "react";

import { api } from "../../engine/client";
import { onDataUpdated } from "../../engine/events";
import type { components } from "../../engine/schema";
import type { DatasetSel, Sessions } from "./data";
import type { BarWindow } from "./window";

export type StatsResponse = components["schemas"]["StatsResponse"];

export interface UseStatsArgs {
  dataset: DatasetSel | null;
  sessions: Sessions;
  win: BarWindow | null;
  /** False while the tab is not shown or the chart is not ready: nothing is requested. */
  enabled: boolean;
  /** Breakout lookback in bars. */
  n?: number;
}

export type UseStats =
  | { state: "idle" }
  | { state: "loading" }
  | { state: "ready"; data: StatsResponse }
  | { state: "error"; error: Error; retry: () => void };

type Held =
  | { key: string; data: StatsResponse; error: null }
  | { key: string; data: null; error: Error };

function isAbort(err: unknown): boolean {
  return err instanceof DOMException && err.name === "AbortError";
}

export function useStats(args: UseStatsArgs): UseStats {
  const { dataset, sessions, win, enabled, n = 20 } = args;
  const first = win?.ts[0];
  const last = win?.ts[win.ts.length - 1];
  const key =
    enabled &&
    dataset !== null &&
    win !== null &&
    first !== undefined &&
    last !== undefined
      ? [win.key, first, last, win.ts.length, sessions, n].join("|")
      : null;

  const [held, setHeld] = useState<Held | null>(null);
  const latest = useRef({ key, win, sessions, n });
  useLayoutEffect(() => {
    latest.current = { key, win, sessions, n };
  });
  const flight = useRef<AbortController | null>(null);

  const run = useCallback(() => {
    const a = latest.current;
    const w = a.win;
    const k = a.key;
    const f = w?.ts[0];
    const l = w?.ts[w.ts.length - 1];
    if (k === null || w === null || f === undefined || l === undefined) return;
    flight.current?.abort();
    const ctrl = new AbortController();
    flight.current = ctrl;
    const current = () => !ctrl.signal.aborted && latest.current.key === k;
    api("post", "/analysis/stats", {
      body: {
        instrument_id: w.instrumentId,
        tf: w.tf,
        source: w.source,
        adjust: "split",
        sessions: a.sessions,
        start: f,
        end: l,
        n: a.n,
      },
      signal: ctrl.signal,
    })
      .then((data) => {
        if (current()) setHeld({ key: k, data, error: null });
      })
      .catch((err: unknown) => {
        if (isAbort(err) || !current()) return;
        setHeld({
          key: k,
          data: null,
          error: err instanceof Error ? err : new Error(String(err)),
        });
      });
  }, []);

  useEffect(() => {
    if (key === null) return;
    run();
    return () => {
      flight.current?.abort();
      flight.current = null;
    };
  }, [key, run]);

  useEffect(
    () =>
      onDataUpdated((e) => {
        const w = latest.current.win;
        if (
          latest.current.key !== null &&
          w !== null &&
          e.instrument_id === w.instrumentId &&
          e.tf === w.tf &&
          e.source === w.source
        )
          run();
      }),
    [run],
  );

  const retry = useCallback(() => {
    setHeld(null);
    run();
  }, [run]);

  if (key === null) return { state: "idle" };
  if (held?.key !== key) return { state: "loading" };
  if (held.error) return { state: "error", error: held.error, retry };
  return { state: "ready", data: held.data };
}
