/** One forecast or walk while it is still on the queue. */

import type { TaskRecord } from "../../engine/queries";
import { ActivityMark, ProgressMeter } from "../../shared/Activity";
import { COPY } from "../forecastCopy";
import { TERMINAL_STATES } from "../Data/data";

function runLabel(
  task: TaskRecord | undefined,
  message: string | undefined,
): string {
  if (!task) return message ?? COPY.checkRun;
  if (task.state === "queued") return COPY.states.queued;
  if (task.state === "waiting_resources") return COPY.waitingMemory;
  if (task.state === "paused") return COPY.paused;
  if (task.state === "failed") return COPY.states.failed;
  if (task.state === "cancelled") return COPY.cancelledRun;
  if (task.state === "interrupted") return COPY.stoppedRun;
  if (task.state === "completed") return COPY.finished;
  if (message) return message;
  const progress = task.progress;
  if (progress >= 0.9) return COPY.savingForecast;
  if (progress >= 0.3) return COPY.runningModel;
  if (progress > 0) return COPY.readingBars;
  return COPY.runningModel;
}

export function RunProgress({
  name,
  task,
  message,
}: {
  name: string;
  task: TaskRecord | undefined;
  message: string | undefined;
}) {
  const label = runLabel(task, message);
  const progress = task?.progress ?? 0;
  const running = task === undefined || !TERMINAL_STATES.has(task.state);
  const completed = task?.state === "completed";
  const paused =
    task?.state === "paused" || task?.state === "awaiting_confirmation";
  const fraction = completed ? 1 : progress > 0 ? progress : undefined;
  const showPct = (running || completed) && fraction !== undefined;
  return (
    <article
      className="q-lab-run q-result-arrive q-workspace-panel"
      aria-label={name}
      data-active={(running && !paused) || undefined}
    >
      <div className="q-lab-run-head">
        <h3 className="q-lab-run-name">{name}</h3>
        {showPct ? (
          <span className="q-lab-run-pct">{`${String(Math.round(fraction * 100))}%`}</span>
        ) : null}
      </div>
      <p className="q-lab-run-line q-activity-line" role="status">
        {running && !paused && <ActivityMark />}
        <span key={label} className="q-result-arrive">
          {label}
        </span>
      </p>
      {(running || completed) && (
        <ProgressMeter label={name} fraction={fraction} paused={paused} />
      )}
      {task?.error ? (
        <p className="q-lab-note" role="alert">
          {task.error.message}
          {task.error.hint ? ` ${task.error.hint}` : ""}
        </p>
      ) : null}
    </article>
  );
}
