/**
 * One scan's life: post the request, follow its task, load the finished run.
 *
 * The engine runs one scan at a time. A request that asks the same question as the active
 * scan gets that scan back (`reused`, and `resumed` when it was paused); any other request
 * while one is active is refused with a plain error. So the scan on screen is whichever task
 * the engine says is active (found again after the screen was left), with its own
 * configuration in `params.config`.
 *
 * Opening a run is guarded: a new `open` aborts the request in flight, and an answer for
 * any request but the latest is dropped, even one that arrives after the screen returned
 * to the same run.
 */

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useCallback, useEffect, useRef, useState } from "react";

import { api } from "../../engine/client";
import type { EngineApiError } from "../../engine/errors";
import { queryKeys } from "../../engine/queries";
import type { components } from "../../engine/schema";
import { useEngineStatus } from "../../state/engineStatus";
import { useSystem } from "../../state/system";
import { useTask, TERMINAL_STATES } from "../Data/data";
import { useTaskAction } from "../SystemMonitor/data";
import { scanKeys } from "./useScanRuns";

type ScanBody = components["schemas"]["ScanBody"];
type ScanStarted = components["schemas"]["ScanStarted"];

/**
 * Where the scan on screen came from: `found` was already running when the screen looked;
 * `mine` was started by this screen; `reused` and `resumed` mean the engine returned the
 * same scan, already running (or paused, now resumed), for this screen's request.
 */
export type ScanOrigin = "found" | "mine" | "reused" | "resumed";
export type ScanRunDetail = components["schemas"]["ScanRunDetail"];

export type ScanView =
  | { state: "idle" }
  | { state: "loading"; runId: number }
  | { state: "ready"; detail: ScanRunDetail }
  | { state: "error"; runId: number; error: Error };

const ACTIVE = ["queued", "waiting_resources", "running", "paused"] as const;
const ACTIVE_QUERY = { type: "scan_run", state: [...ACTIVE], limit: 1 };

function isAbort(err: unknown): boolean {
  return err instanceof DOMException && err.name === "AbortError";
}

export function useScan() {
  const qc = useQueryClient();
  const ready = useEngineStatus((s) => s.status.kind === "ready");
  const [followId, setFollowId] = useState<string | undefined>();
  const [started, setStarted] = useState<ScanStarted | null>(null);
  const [view, setView] = useState<ScanView>({ state: "idle" });

  // A scan already running (started before this screen was opened, say).
  const found = useQuery({
    queryKey: queryKeys.tasks.list(ACTIVE_QUERY),
    queryFn: ({ signal }) =>
      api("get", "/tasks", { query: ACTIVE_QUERY, signal }),
    enabled: ready,
  });
  const foundId = found.data?.items[0]?.id;
  // Latched: follow it to its end even after it stops being listed as active.
  if (followId === undefined && foundId !== undefined) setFollowId(foundId);

  const taskQuery = useTask(followId);
  const task = taskQuery.data;
  const active =
    task !== undefined && (ACTIVE as readonly string[]).includes(task.state);
  const message = useSystem((s) =>
    followId === undefined ? undefined : s.taskMessages[followId],
  );
  const taskAction = useTaskAction();

  const post = useMutation<ScanStarted, EngineApiError, ScanBody>({
    mutationFn: (body) => api("post", "/analysis/scan", { body }),
    onSuccess: (r) => {
      setStarted(r);
      setFollowId(r.task_id);
      void qc.invalidateQueries({ queryKey: queryKeys.tasks.all() });
    },
    // Refused because another scan is active: look for it, so it is shown.
    onError: () => {
      void qc.invalidateQueries({ queryKey: queryKeys.tasks.all() });
    },
  });

  // ---- The run on screen ----
  const seq = useRef(0);
  const flight = useRef<AbortController | null>(null);
  const open = useCallback((runId: number) => {
    flight.current?.abort();
    const ctrl = new AbortController();
    flight.current = ctrl;
    seq.current += 1;
    const mine = seq.current;
    const current = () => !ctrl.signal.aborted && seq.current === mine;
    setView({ state: "loading", runId });
    api("get", "/analysis/scan/runs/{run_id}", {
      path: { run_id: runId },
      signal: ctrl.signal,
    })
      .then((detail) => {
        if (current()) setView({ state: "ready", detail });
      })
      .catch((err: unknown) => {
        if (isAbort(err) || !current()) return;
        setView({
          state: "error",
          runId,
          error: err instanceof Error ? err : new Error(String(err)),
        });
      });
  }, []);
  useEffect(() => () => flight.current?.abort(), []);

  // The followed task finished: show its run, and refresh the list of runs.
  const shown = useRef<string | null>(null);
  const runId = task?.result?.run_id;
  useEffect(() => {
    if (task?.state !== "completed" || typeof runId !== "number") return;
    if (shown.current === task.id) return;
    shown.current = task.id;
    void qc.invalidateQueries({ queryKey: scanKeys.runs() });
    open(runId);
  }, [task?.state, task?.id, runId, qc, open]);

  const config = (task?.params.config ?? null) as ScanBody | null;
  const origin: ScanOrigin =
    started === null || started.task_id !== followId
      ? "found"
      : started.resumed
        ? "resumed"
        : started.reused
          ? "reused"
          : "mine";

  return {
    start: (body: ScanBody) => {
      post.mutate(body);
    },
    startError: post.error,
    starting: post.isPending || (followId !== undefined && taskQuery.isPending),
    trackingError:
      followId !== undefined && task === undefined ? taskQuery.error : null,
    retryTracking: () => {
      void taskQuery.refetch();
    },
    task,
    active,
    finished: task !== undefined && TERMINAL_STATES.has(task.state),
    config,
    progressText: message ?? null,
    origin,
    actionPending: taskAction.isPending,
    actionError:
      taskAction.variables?.id === followId ? taskAction.error : null,
    act: (action: "pause" | "resume" | "cancel") => {
      if (followId !== undefined) taskAction.mutate({ id: followId, action });
    },
    view,
    open,
  };
}
