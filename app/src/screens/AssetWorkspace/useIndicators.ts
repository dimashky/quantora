/**
 * The workspace's indicator data: one request for the bars window on screen, kept in step
 * with it.
 *
 * The request is the window's own range ([first bar, last bar]) under the sessions it was
 * read with, so the result has a row for every bar. It is keyed by the window (its request
 * key, range and size) and the selection: an answer for any other key is dropped, even
 * one that arrives after the key changed, and a key change aborts the request. While the
 * answer for the current key has not arrived the hook returns `result: null` (the chart
 * would draw an old result against new bars as misaligned).
 *
 * One request is in flight at a time. A refetch asked for meanwhile (a data or analysis
 * update, a retry) runs once, after it. A `queued` answer (the engine calculates in the
 * background) shows `calculating`, keeps the previous result, and refetches when the
 * engine says the dataset's analysis changed or the task ends.
 */

import { useQueryClient } from "@tanstack/react-query";
import {
  useCallback,
  useEffect,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
} from "react";

import type { BarsDisplay } from "../../engine/bars";
import { onDataUpdated } from "../../engine/events";
import {
  type IndicatorDef,
  type IndicatorResult,
  type IndicatorSpec,
  fetchIndicators,
  onAnalysisUpdated,
} from "../../engine/indicators";
import { queryKeys } from "../../engine/queries";
import type { DatasetSel, Sessions } from "./data";
import { type ChartIndicator, instanceLabel } from "./indicatorSeries";
import { specKey } from "./layout";
import type { BarWindow } from "./window";

export type IndicatorStatus =
  "idle" | "loading" | "calculating" | "error" | "out_of_step";

export interface UseIndicatorsArgs {
  dataset: DatasetSel | null;
  sessions: Sessions;
  display: BarsDisplay;
  win: BarWindow | null;
  selection: IndicatorSpec[];
  ready: boolean;
  /** The registry, for the legend's names. */
  defs?: IndicatorDef[] | undefined;
}

export interface UseIndicators {
  items: ChartIndicator[];
  /** For the window on screen; null until the answer for it has arrived. */
  result: IndicatorResult | null;
  status: IndicatorStatus;
  error: Error | null;
  /** Ask again (after an error, or by hand); resets the out-of-step retry. */
  refetch: () => void;
  /** The chart found the result does not line up with its bars. */
  onMisaligned: () => void;
}

/** The chart and the indicator rows describe different bars, and a second read did not help. */
export class OutOfStepError extends Error {
  readonly hint = "Try again. If it keeps happening, reload the chart.";
  constructor() {
    super("The chart and the indicators are out of step.");
    this.name = "OutOfStepError";
  }
}

class TaskFailedError extends Error {
  readonly hint = "Try again.";
  constructor() {
    super("The indicator calculation did not finish.");
    this.name = "TaskFailedError";
  }
}

/** The result holds exactly the window's bars (same `ts`), in a run of its rows. */
export function isAligned(win: BarWindow, result: IndicatorResult): boolean {
  const n = win.ts.length;
  const first = win.ts[0];
  if (first === undefined) return true;
  const rows = result.ts;
  // The result may start earlier (warm-up rows); find the window's first bar.
  let lo = 0;
  let hi = rows.length;
  while (lo < hi) {
    const mid = (lo + hi) >>> 1;
    if ((rows[mid] ?? 0) < first) lo = mid + 1;
    else hi = mid;
  }
  const at = lo;
  if (at + n > rows.length) return false;
  for (let i = 0; i < n; i++) if (rows[at + i] !== win.ts[i]) return false;
  return true;
}

function isAbort(err: unknown): boolean {
  return err instanceof DOMException && err.name === "AbortError";
}

/** What a result is for, apart from the window's range: a refresh of it is not a first load. */
function datasetOf(
  w: BarWindow,
  sessions: Sessions,
  selection: IndicatorSpec[],
): string {
  return [
    w.instrumentId,
    w.tf,
    w.source,
    sessions,
    selection.map(specKey).join("|"),
  ].join("/");
}

/** Safety net: a queued calculation whose end was never heard of is asked about again. */
const CALCULATING_RECHECK_MS = 60_000;

interface Phase {
  rk: string;
  status: IndicatorStatus;
  error: Error | null;
  taskId: string | null;
}

export function useIndicators(args: UseIndicatorsArgs): UseIndicators {
  const { dataset, sessions, display, win, selection, ready, defs } = args;
  const qc = useQueryClient();

  const specsKey = selection.map(specKey).join("|");
  const first = win?.ts[0];
  const last = win?.ts[win.ts.length - 1];
  const rk =
    ready &&
    dataset !== null &&
    win !== null &&
    first !== undefined &&
    last !== undefined &&
    selection.length > 0
      ? [win.key, first, last, win.ts.length, sessions, specsKey].join("|")
      : null;

  const items = useMemo<ChartIndicator[]>(
    () =>
      selection.map((spec, colorIndex) => ({
        spec,
        key: specKey(spec),
        label: instanceLabel(
          spec,
          defs?.find((d) => d.id === spec.id),
        ),
        colorIndex,
      })),
    // `specsKey` stands for the specs' content.
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [specsKey, defs],
  );

  const [held, setHeld] = useState<{
    rk: string;
    /** `datasetOf` the result was read for. */
    ds: string;
    result: IndicatorResult;
  } | null>(null);
  const [phase, setPhase] = useState<Phase | null>(null);

  const latest = useRef({ rk, win, sessions, display, selection });
  const heldRef = useRef(held);
  useLayoutEffect(() => {
    latest.current = { rk, win, sessions, display, selection };
    heldRef.current = held;
  });

  const runRef = useRef<() => void>(() => undefined);
  const flight = useRef<{ ctrl: AbortController; rk: string } | null>(null);
  const again = useRef(false);
  const retried = useRef<string | null>(null);

  const run = useCallback(() => {
    const a = latest.current;
    const w = a.win;
    const key = a.rk;
    if (key === null || w === null) return;
    const cur = flight.current;
    if (cur) {
      if (cur.rk === key) {
        again.current = true;
        return;
      }
      cur.ctrl.abort();
    }
    const ctrl = new AbortController();
    const mine = { ctrl, rk: key };
    flight.current = mine;
    setPhase((p) =>
      p?.rk === key && p.status === "calculating"
        ? p
        : {
            rk: key,
            // A refresh of what is on screen (same dataset, new range) is not a load.
            status:
              heldRef.current?.ds === datasetOf(w, a.sessions, a.selection)
                ? "idle"
                : "loading",
            error: null,
            taskId: null,
          },
    );
    const current = () => !ctrl.signal.aborted && latest.current.rk === key;

    const misaligned = () => {
      if (retried.current !== key) {
        retried.current = key;
        again.current = true; // after this request settles
        return;
      }
      setHeld(null);
      setPhase({
        rk: key,
        status: "out_of_step",
        error: new OutOfStepError(),
        taskId: null,
      });
    };

    fetchIndicators(
      {
        instrumentId: w.instrumentId,
        tf: w.tf,
        source: w.source,
        sessions: a.sessions,
        start: w.ts[0] ?? 0,
        end: w.ts[w.ts.length - 1] ?? 0,
        specs: a.selection,
        signal: ctrl.signal,
      },
      a.display,
    )
      .then((outcome) => {
        // The key may have changed while the answer was read and decoded.
        if (!current()) return;
        if (outcome.kind === "queued") {
          setPhase({
            rk: key,
            status: "calculating",
            error: null,
            taskId: outcome.taskId,
          });
          return;
        }
        if (!isAligned(w, outcome.result)) {
          misaligned();
          return;
        }
        retried.current = null;
        setHeld({
          rk: key,
          ds: datasetOf(w, a.sessions, a.selection),
          result: outcome.result,
        });
        setPhase({ rk: key, status: "idle", error: null, taskId: null });
      })
      .catch((err: unknown) => {
        if (isAbort(err) || !current()) return;
        setPhase({
          rk: key,
          status: "error",
          error: err instanceof Error ? err : new Error(String(err)),
          taskId: null,
        });
      })
      .finally(() => {
        if (flight.current !== mine) return;
        flight.current = null;
        if (again.current) {
          again.current = false;
          runRef.current();
        }
      });
  }, []);
  useLayoutEffect(() => {
    runRef.current = run;
  });

  // A new key (window, range, sessions or selection): the old request is cancelled.
  useEffect(() => {
    if (rk === null) return;
    retried.current = null;
    run();
    return () => {
      again.current = false;
      flight.current?.ctrl.abort();
      flight.current = null;
    };
  }, [rk, run]);

  // Bars or indicator values of the open dataset changed.
  useEffect(() => {
    const mine = (e: { instrument_id: number; tf: string; source: string }) => {
      const w = latest.current.win;
      return (
        latest.current.rk !== null &&
        w !== null &&
        e.instrument_id === w.instrumentId &&
        e.tf === w.tf &&
        e.source === w.source
      );
    };
    const offData = onDataUpdated((e) => {
      if (mine(e)) run();
    });
    const offAnalysis = onAnalysisUpdated((e) => {
      if (mine(e)) run();
    });
    return () => {
      offData();
      offAnalysis();
    };
  }, [run]);

  // The queued task ended.
  const waitingFor =
    phase?.rk === rk && phase.status === "calculating" ? phase.taskId : null;
  useEffect(() => {
    if (waitingFor === null) return;
    const recheck = setTimeout(run, CALCULATING_RECHECK_MS);
    const check = () => {
      const task = qc.getQueryData<{ state?: string }>(
        queryKeys.tasks.detail(waitingFor),
      );
      if (task?.state === "completed") {
        run();
      } else if (
        task?.state === "failed" ||
        task?.state === "cancelled" ||
        task?.state === "interrupted"
      ) {
        const key = latest.current.rk;
        if (key !== null)
          setPhase({
            rk: key,
            status: "error",
            error: new TaskFailedError(),
            taskId: null,
          });
      }
    };
    check();
    const off = qc.getQueryCache().subscribe((event) => {
      const k = event.query.queryKey as readonly unknown[];
      if (k[0] === "tasks" && k[1] === "detail" && k[2] === waitingFor) check();
    });
    return () => {
      clearTimeout(recheck);
      off();
    };
  }, [waitingFor, qc, run]);

  const refetch = useCallback(() => {
    retried.current = null;
    run();
  }, [run]);

  const onMisaligned = useCallback(() => {
    const key = latest.current.rk;
    if (key === null) return;
    if (retried.current === key) {
      setHeld(null);
      setPhase({
        rk: key,
        status: "out_of_step",
        error: new OutOfStepError(),
        taskId: null,
      });
      return;
    }
    retried.current = key;
    run();
  }, [run]);

  if (rk === null)
    return {
      items,
      result: null,
      status: "idle",
      error: null,
      refetch,
      onMisaligned,
    };
  const result = held?.rk === rk ? held.result : null;
  const p = phase?.rk === rk ? phase : null;
  return {
    items,
    result,
    status:
      p?.status ??
      (result || (win && held?.ds === datasetOf(win, sessions, selection))
        ? "idle"
        : "loading"),
    error: p?.error ?? null,
    refetch,
    onMisaligned,
  };
}
