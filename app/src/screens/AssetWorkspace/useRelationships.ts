/**
 * The Relationships tab's data: one `POST /analysis/correlation` for the open instrument and
 * the instruments chosen to compare it with, over the bars window on screen.
 *
 * Keyed by the window (its request key, dataset, range and size), the sessions and the
 * chosen instruments in order. A key change aborts the request in flight, and an answer for
 * any other key is dropped, even one that arrives after the key changed back. While the
 * answer for the current key has not arrived the state is `loading` (never an old answer
 * against other instruments). Nothing is requested (`idle`) while the tab is not shown, the
 * chart is not ready, or no comparison is chosen. New bars for any of the instruments ask
 * again.
 *
 * The first chosen instrument is the benchmark of the pair block. The open instrument reads
 * the source on the chart; each comparison reads its own primary source.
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

export type RelationshipsResponse =
  components["schemas"]["CorrelationResponse"];

/** The rolling correlation's length in returns (the engine's default). */
export const CORRELATION_WINDOW = 60;

export interface UseRelationshipsArgs {
  /** The bars window on screen: the open instrument, timeframe, source and range. */
  win: BarWindow | null;
  sessions: Sessions;
  /** The instruments to compare with, the first being the benchmark. */
  compareIds: readonly number[];
  /** False while the tab is not shown or the chart is not ready: nothing is requested. */
  enabled: boolean;
}

export type UseRelationships =
  | { state: "idle" }
  | { state: "loading" }
  | { state: "ready"; data: RelationshipsResponse }
  | { state: "error"; error: Error; retry: () => void };

type Held =
  | { key: string; data: RelationshipsResponse; error: null }
  | { key: string; data: null; error: Error };

function isAbort(err: unknown): boolean {
  return err instanceof DOMException && err.name === "AbortError";
}

export function useRelationships(args: UseRelationshipsArgs): UseRelationships {
  const { win, sessions, compareIds, enabled } = args;
  const first = win?.ts[0];
  const last = win?.ts[win.ts.length - 1];
  const key =
    enabled &&
    compareIds.length > 0 &&
    win !== null &&
    first !== undefined &&
    last !== undefined
      ? [
          win.key,
          win.instrumentId,
          win.tf,
          win.source,
          first,
          last,
          win.ts.length,
          sessions,
          compareIds.join(","),
        ].join("|")
      : null;

  const [held, setHeld] = useState<Held | null>(null);
  const latest = useRef({ key, win, sessions, compareIds });
  useLayoutEffect(() => {
    latest.current = { key, win, sessions, compareIds };
  });
  const flight = useRef<AbortController | null>(null);

  const run = useCallback(() => {
    const a = latest.current;
    const w = a.win;
    const k = a.key;
    const f = w?.ts[0];
    const l = w?.ts[w.ts.length - 1];
    const benchmark = a.compareIds[0];
    if (
      k === null ||
      w === null ||
      f === undefined ||
      l === undefined ||
      benchmark === undefined
    )
      return;
    flight.current?.abort();
    const ctrl = new AbortController();
    flight.current = ctrl;
    const current = () => !ctrl.signal.aborted && latest.current.key === k;
    api("post", "/analysis/correlation", {
      body: {
        instrument_ids: [w.instrumentId, ...a.compareIds],
        tf: w.tf,
        adjust: "split",
        sessions: a.sessions,
        start: f,
        end: l,
        window: CORRELATION_WINDOW,
        benchmark_id: benchmark,
        sources: { [String(w.instrumentId)]: w.source },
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
          e.tf === w.tf &&
          (e.instrument_id === w.instrumentId ||
            latest.current.compareIds.includes(e.instrument_id))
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
