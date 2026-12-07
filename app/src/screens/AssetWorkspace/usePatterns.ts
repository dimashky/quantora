/**
 * The chart patterns for the bars window on screen: one `POST /analysis/patterns`, asked for
 * only while the toolbar's Patterns toggle is on and at least one kind is switched on, and
 * only for the kinds that are on.
 *
 * Keyed like `useStats` and `useIndicators`: by the window (its request key, range and size),
 * the sessions, the pivot distance and the kinds asked for. A key change aborts the request in flight, and an answer for any other key is
 * dropped, even one that arrives after the key changed. While the answer for the current
 * key has not arrived the state is `loading` (never an old answer against new bars). The
 * request is skipped (`idle`) when the toolbar's Patterns toggle is off. A data update to the dataset
 * asks again.
 */

import {
  useCallback,
  useEffect,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
} from "react";

import { api } from "../../engine/client";
import { onDataUpdated } from "../../engine/events";
import type { components } from "../../engine/schema";
import type { DatasetSel, Sessions } from "./data";
import type { PatternKind } from "./patternLines";
import type { BarWindow } from "./window";

export type PatternsResponse = components["schemas"]["PatternsResponse"];

export interface UsePatternsArgs {
  dataset: DatasetSel | null;
  sessions: Sessions;
  win: BarWindow | null;
  /** False while the toggle is off or the chart is not ready: nothing is requested. */
  enabled: boolean;
  /** The pivot confirmation distance in bars (the swing indicator's `k`). */
  k: number;
  /** The kinds to look for, in the engine's order. None: nothing is requested (`idle`). */
  kinds: readonly PatternKind[];
}

export type UsePatterns =
  | { state: "idle" }
  | { state: "loading" }
  | { state: "ready"; data: PatternsResponse }
  | { state: "error"; error: Error; retry: () => void };

type Held =
  | { key: string; data: PatternsResponse; error: null }
  | { key: string; data: null; error: Error };

/** How many bars after a confirmation the engine measures what followed (its default). */
export const PATTERN_HORIZON = 20;

function isAbort(err: unknown): boolean {
  return err instanceof DOMException && err.name === "AbortError";
}

/**
 * The answer cut to the kinds asked for. The engine only returns those, so this changes
 * nothing today; it keeps a kind that was switched off from being drawn or listed whatever
 * the answer holds.
 */
function onlyKinds(data: PatternsResponse, kinds: ReadonlySet<string>) {
  return {
    ...data,
    detections: data.detections.filter((d) => kinds.has(d.kind)),
    history: data.history.filter((h) => kinds.has(h.kind)),
    rules: Object.fromEntries(
      Object.entries(data.rules).filter(([kind]) => kinds.has(kind)),
    ),
  };
}

export function usePatterns(args: UsePatternsArgs): UsePatterns {
  const { dataset, sessions, win, enabled, k: pivotK, kinds } = args;
  const first = win?.ts[0];
  const last = win?.ts[win.ts.length - 1];
  const key =
    enabled &&
    kinds.length > 0 &&
    dataset !== null &&
    win !== null &&
    first !== undefined &&
    last !== undefined
      ? [
          win.key,
          first,
          last,
          win.ts.length,
          sessions,
          pivotK,
          kinds.join(","),
        ].join("|")
      : null;

  const [held, setHeld] = useState<Held | null>(null);
  const latest = useRef({ key, win, sessions, k: pivotK, kinds });
  useLayoutEffect(() => {
    latest.current = { key, win, sessions, k: pivotK, kinds };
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
    api("post", "/analysis/patterns", {
      body: {
        instrument_id: w.instrumentId,
        tf: w.tf,
        source: w.source,
        adjust: "split",
        sessions: a.sessions,
        start: f,
        end: l,
        k: a.k,
        kinds: [...a.kinds],
        horizon: PATTERN_HORIZON,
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

  const kindsKey = kinds.join(",");
  const heldData = held?.data ?? null;
  const cut = useMemo(
    () =>
      heldData === null
        ? null
        : onlyKinds(heldData, new Set(kindsKey.split(","))),
    [heldData, kindsKey],
  );

  if (key === null) return { state: "idle" };
  if (held?.key !== key) return { state: "loading" };
  if (held.error) return { state: "error", error: held.error, retry };
  return { state: "ready", data: cut ?? held.data };
}
