/**
 * The Regimes tab's data: one `POST /analysis/regimes` for the open instrument over the bars
 * window on screen.
 *
 * Keyed by the window (its request key, dataset, range and size) and the sessions. A key
 * change aborts the request in flight, and an answer for any other key is dropped, even one
 * that arrives after the key changed back. While the answer for the current key has not
 * arrived the state is `loading` (never an old answer against other bars). Nothing is
 * requested (`idle`) while the tab is not shown or the chart is not ready. New bars for the
 * dataset ask again.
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
import type { Sessions } from "./data";
import type { BarWindow } from "./window";

export type RegimesResponse = components["schemas"]["RegimesResponse"];

export interface UseRegimesArgs {
  /** The bars window on screen: the open instrument, timeframe, source and range. */
  win: BarWindow | null;
  sessions: Sessions;
  /** False while the tab is not shown or the chart is not ready: nothing is requested. */
  enabled: boolean;
}

export type UseRegimes =
  | { state: "idle" }
  | { state: "loading" }
  | { state: "ready"; data: RegimesResponse }
  | { state: "error"; error: Error; retry: () => void };

type Held =
  | { key: string; data: RegimesResponse; error: null }
  | { key: string; data: null; error: Error };

function isAbort(err: unknown): boolean {
  return err instanceof DOMException && err.name === "AbortError";
}

export function useRegimes(args: UseRegimesArgs): UseRegimes {
  const { win, sessions, enabled } = args;
  const first = win?.ts[0];
  const last = win?.ts[win.ts.length - 1];
  const key =
    enabled && win !== null && first !== undefined && last !== undefined
      ? [
          win.key,
          win.instrumentId,
          win.tf,
          win.source,
          first,
          last,
          win.ts.length,
          sessions,
        ].join("|")
      : null;

  const [held, setHeld] = useState<Held | null>(null);
  const latest = useRef({ key, win, sessions });
  useLayoutEffect(() => {
    latest.current = { key, win, sessions };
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
    api("post", "/analysis/regimes", {
      body: {
        instrument_id: w.instrumentId,
        tf: w.tf,
        source: w.source,
        adjust: "split",
        sessions: a.sessions,
        start: f,
        end: l,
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
