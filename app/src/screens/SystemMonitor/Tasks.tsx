/**
 * Tasks, newest first, a page at a time, with the actions the engine accepts for each
 * task's state. Progress and state arrive live over the event stream (the task cache is
 * patched there); an action re-reads the list once the engine answers.
 */

import { useState } from "react";

import { Button } from "../../design/primitives";
import type { TaskRecord } from "../../engine/queries";
import { useSystem } from "../../state/system";
import { useInstruments } from "../../shared/instruments";
import {
  TASK_PAGE_SIZE,
  type TaskAction,
  formatWhen,
  taskActions,
  useTaskAction,
  useTaskPage,
} from "./data";
import { SectionHeading } from "./parts";

const STATE_LABELS: Record<TaskRecord["state"], string> = {
  queued: "Queued",
  waiting_resources: "Waiting for memory",
  running: "Running",
  paused: "Paused",
  awaiting_confirmation: "Waiting for you",
  completed: "Completed",
  failed: "Failed",
  cancelled: "Cancelled",
  interrupted: "Interrupted",
};

const ACTION_LABELS: Record<TaskAction, string> = {
  pause: "Pause",
  resume: "Resume",
  cancel: "Cancel",
};

/** States that want the user's eye: something stopped short or is waiting on them. */
const ATTENTION = new Set<TaskRecord["state"]>([
  "failed",
  "interrupted",
  "awaiting_confirmation",
]);

function str(v: unknown): string | null {
  return typeof v === "string" || typeof v === "number" ? String(v) : null;
}

function basename(path: string): string {
  return path.split(/[\\/]/).pop() ?? path;
}

/** What a task does, in the user's terms: "Sync BTCUSDT 1h". */
function taskTitle(
  t: TaskRecord,
  symbolOf: (id: number) => string | undefined,
): string {
  const p = t.params;
  const id = typeof p.instrument_id === "number" ? p.instrument_id : null;
  const symbol =
    id === null ? null : (symbolOf(id) ?? `instrument ${String(id)}`);
  const tf = str(p.tf);
  const parts = (...xs: (string | null)[]) => xs.filter(Boolean).join(" ");
  switch (t.type) {
    case "sync_bars":
      return parts("Sync", symbol, tf);
    case "import_file":
      return parts("Import", str(p.path) ? basename(String(p.path)) : null);
    case "export_bars":
      return parts("Export", symbol, tf);
    case "refresh_symbol_universe":
      return parts("Refresh", str(p.provider), "symbols");
    case "validate_dataset":
      return parts("Check", symbol, tf);
    default:
      return t.type.replaceAll("_", " ");
  }
}

export function Tasks() {
  const [page, setPage] = useState(0);
  const tasks = useTaskPage(page);
  const action = useTaskAction();
  const instruments = useInstruments();
  const messages = useSystem((s) => s.taskMessages);
  const symbols = new Map(
    (instruments.data ?? []).map((i) => [i.id, i.symbol]),
  );
  const items = tasks.data?.items ?? [];
  const total = tasks.data?.total ?? 0;
  const from = page * TASK_PAGE_SIZE;
  const failure = action.error ?? tasks.error;

  return (
    <section className="q-sys-section q-sys-tasks" aria-labelledby="sys-tasks">
      <SectionHeading
        id="sys-tasks"
        aside={
          total > TASK_PAGE_SIZE ? (
            <span className="q-pager">
              <span className="q-sys-aside">
                {from + 1}–{Math.min(from + TASK_PAGE_SIZE, total)} of {total}
              </span>
              <Button
                variant="quiet"
                className="q-pager-button"
                aria-label="Newer tasks"
                disabled={page === 0}
                onClick={() => {
                  setPage((p) => p - 1);
                }}
              >
                ‹
              </Button>
              <Button
                variant="quiet"
                className="q-pager-button"
                aria-label="Older tasks"
                disabled={from + TASK_PAGE_SIZE >= total}
                onClick={() => {
                  setPage((p) => p + 1);
                }}
              >
                ›
              </Button>
            </span>
          ) : total > 0 ? (
            <span className="q-sys-aside">{total}</span>
          ) : undefined
        }
      >
        Tasks
      </SectionHeading>
      {failure && (
        <div className="q-sys-error" role="alert">
          <p>{failure.message}</p>
          {"hint" in failure && typeof failure.hint === "string" && (
            <p className="q-sys-hint">{failure.hint}</p>
          )}
        </div>
      )}
      {tasks.data && items.length === 0 ? (
        <p className="q-sys-empty">
          No tasks yet — Sync a symbol or Import a file from the Data screen
        </p>
      ) : (
        <table className="q-tasks q-workspace-table" aria-label="Tasks">
          <tbody>
            {items.map((t) => {
              const note = messages[t.id] ?? t.error?.message ?? t.notes.at(-1);
              const running = t.state === "running";
              return (
                <tr
                  key={t.id}
                  className="q-task"
                  data-testid={`task-${t.id}`}
                  data-attention={ATTENTION.has(t.state) || undefined}
                >
                  <td className="q-task-main">
                    <span className="q-task-title">
                      {taskTitle(t, (id) => symbols.get(id))}
                    </span>
                    {note && <span className="q-task-note">{note}</span>}
                  </td>
                  <td className="q-task-state">
                    <span className="q-task-state-label">
                      {STATE_LABELS[t.state]}
                      {running && ` ${String(Math.round(t.progress * 100))}%`}
                    </span>
                    {running && (
                      <span className="q-meter" aria-hidden="true">
                        <span
                          className="q-meter-fill"
                          style={{ width: `${String(t.progress * 100)}%` }}
                        />
                      </span>
                    )}
                  </td>
                  <td className="q-task-when">{formatWhen(t.created_at)}</td>
                  <td className="q-task-actions">
                    {taskActions(t.state).map((a) => (
                      <Button
                        key={a}
                        size="compact"
                        variant={a === "cancel" ? "destructive" : "default"}
                        className="q-task-action"
                        disabled={
                          action.isPending && action.variables.id === t.id
                        }
                        onClick={() => {
                          action.mutate({ id: t.id, action: a });
                        }}
                      >
                        {ACTION_LABELS[a]}
                      </Button>
                    ))}
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
      )}
    </section>
  );
}
