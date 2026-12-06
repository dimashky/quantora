/**
 * The Timeframes tab's data: one `POST /analysis/mtf` for the open instrument.
 *
 * Keyed by the instrument, the dataset on the chart (its timeframe and source, so choosing a
 * different primary asks again), the sessions and the price adjustment. A key change aborts
 * the request in flight, and an answer for any other key is dropped, even one that arrives
 * after the key changed. While the answer for the current key has not arrived the state is
 * `loading` (never an old answer for another dataset). The request is skipped (`idle`) when
 * the tab is not shown. A data update to the instrument asks again.
 *
 * Each timeframe uses its own primary dataset (the request names no source).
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

export type MtfResponse = components["schemas"]["MtfResponse"];

export interface UseMtfArgs {
  dataset: DatasetSel | null;
  sessions: Sessions;
  /** False while the tab is not shown or the chart is not ready: nothing is requested. */
  enabled: boolean;
}

export type UseMtf =
  | { state: "idle" }
  | { state: "loading" }
  | { state: "ready"; data: MtfResponse }
  | { state: "error"; error: Error; retry: () => void };

type Held =
  | { key: string; data: MtfResponse; error: null }
  | { key: string; data: null; error: Error };

const ADJUST = "split";

function isAbort(err: unknown): boolean {
  return err instanceof DOMException && err.name === "AbortError";
}

export function useMtf(args: UseMtfArgs): UseMtf {
  const { dataset, sessions, enabled } = args;
  const key =
    enabled && dataset !== null
      ? [
          dataset.instrumentId,
          dataset.tf,
          dataset.source,
          sessions,
          ADJUST,
        ].join("|")
      : null;

  const [held, setHeld] = useState<Held | null>(null);
  const latest = useRef({ key, dataset, sessions });
  useLayoutEffect(() => {
    latest.current = { key, dataset, sessions };
  });
  const flight = useRef<AbortController | null>(null);

  const run = useCallback(() => {
    const a = latest.current;
    const k = a.key;
    if (k === null || a.dataset === null) return;
    flight.current?.abort();
    const ctrl = new AbortController();
    flight.current = ctrl;
    const current = () => !ctrl.signal.aborted && latest.current.key === k;
    api("post", "/analysis/mtf", {
      body: {
        instrument_id: a.dataset.instrumentId,
        adjust: ADJUST,
        sessions: a.sessions,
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
        const d = latest.current.dataset;
        if (
          latest.current.key !== null &&
          d !== null &&
          e.instrument_id === d.instrumentId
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
