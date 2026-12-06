/**
 * The support and resistance levels for the bars window on screen: one
 * `POST /analysis/levels`, asked for only while the toolbar's Structure toggle is on.
 *
 * Keyed like `useStats` and `useIndicators`: by the window (its request key, range and size) and the
 * sessions. A key change aborts the request in flight, and an answer for any other key is
 * dropped, even one that arrives after the key changed. While the answer for the current
 * key has not arrived the state is `loading` (never an old answer against new bars). The
 * request is skipped (`idle`) when the toolbar's Structure toggle is off. A data update to the dataset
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

export type LevelsResponse = components["schemas"]["LevelsResponse"];

export interface UseLevelsArgs {
  dataset: DatasetSel | null;
  sessions: Sessions;
  win: BarWindow | null;
  /** False while the toggle is off or the chart is not ready: nothing is requested. */
  enabled: boolean;
  /** The pivot confirmation distance in bars (the swing indicator's `k`). */
  k: number;
}

export type UseLevels =
  | { state: "idle" }
  | { state: "loading" }
  | { state: "ready"; data: LevelsResponse }
  | { state: "error"; error: Error; retry: () => void };

type Held =
  | { key: string; data: LevelsResponse; error: null }
  | { key: string; data: null; error: Error };

/** The engine's defaults for the cluster tolerance (in ATRs) and the fewest touches. */
const TOLERANCE_ATR = 0.5;
const MIN_TOUCHES = 2;

function isAbort(err: unknown): boolean {
  return err instanceof DOMException && err.name === "AbortError";
}

export function useLevels(args: UseLevelsArgs): UseLevels {
  const { dataset, sessions, win, enabled, k: pivotK } = args;
  const first = win?.ts[0];
  const last = win?.ts[win.ts.length - 1];
  const key =
    enabled &&
    dataset !== null &&
    win !== null &&
    first !== undefined &&
    last !== undefined
      ? [win.key, first, last, win.ts.length, sessions, pivotK].join("|")
      : null;

  const [held, setHeld] = useState<Held | null>(null);
  const latest = useRef({ key, win, sessions, k: pivotK });
  useLayoutEffect(() => {
    latest.current = { key, win, sessions, k: pivotK };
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
    api("post", "/analysis/levels", {
      body: {
        instrument_id: w.instrumentId,
        tf: w.tf,
        source: w.source,
        adjust: "split",
        sessions: a.sessions,
        start: f,
        end: l,
        k: a.k,
        tolerance_atr: TOLERANCE_ATR,
        min_touches: MIN_TOUCHES,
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
