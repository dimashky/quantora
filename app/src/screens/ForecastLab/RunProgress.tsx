/** One forecast or walk while it is still on the queue. */

import type { TaskRecord } from "../../engine/queries";
import { COPY } from "../forecastCopy";
import { TERMINAL_STATES } from "../Data/data";

function runLabel(
  task: TaskRecord | undefined,
  message: string | undefined,
): string {
  if (task?.state === "queued") return COPY.states.queued;
  if (task?.state === "waiting_resources") return COPY.waitingMemory;
  if (task?.state === "paused") return COPY.paused;
  if (task?.state === "failed") return COPY.states.failed;
  if (task?.state === "cancelled") return COPY.cancelledRun;
  if (task?.state === "interrupted") return COPY.stoppedRun;
  if (task?.state === "completed") return COPY.finished;
  if (message) return message;
  const progress = task?.progress ?? 0;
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
  const showPct = progress > 0 && task?.state !== "failed";
  const pct = Math.round(progress * 100);
  return (
    <article className="q-lab-run" aria-label={name}>
      <div className="q-lab-run-head">
        <h3 className="q-lab-run-name">{name}</h3>
        {showPct ? (
          <span className="q-lab-run-pct">{`${String(pct)}%`}</span>
        ) : null}
      </div>
      <p className="q-lab-run-line" role="status">
        {label}
      </p>
      {running || task.state === "completed" ? (
        <div className="q-lab-meter" aria-hidden="true">
          <span
            className="q-lab-meter-fill"
            data-live={running && progress < 0.9 ? true : undefined}
            style={showPct ? { width: `${String(pct)}%` } : undefined}
          />
        </div>
      ) : null}
      {task?.error ? (
        <p className="q-lab-note" role="alert">
          {task.error.message}
          {task.error.hint ? ` ${task.error.hint}` : ""}
        </p>
      ) : null}
    </article>
  );
}
