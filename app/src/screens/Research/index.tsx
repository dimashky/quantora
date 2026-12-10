/**
 * Research: ask a question, review what would be sent, read a cited report, reopen history.
 * Every assistant turn is a run card that follows its run until it ends.
 */

import { Send, Square, X } from "lucide-react";
import "../../shared/chat/chat.css";
import "./research.css";

import { useEffect, useRef, useState } from "react";

import {
  ActivityMark,
  LoadingStatus,
  ProgressMeter,
} from "../../shared/Activity";
import { Button } from "../../design/primitives";
import { Composer } from "../../shared/chat/Composer";
import { ConfirmDialog } from "../../shared/ConfirmDialog";
import { ErrorState } from "../../shared/states";
import { useSystem } from "../../state/system";
import { ConversationHistory } from "./ConversationHistory";
import { COPY } from "./copy";
import { Report } from "./Report";
import {
  type Evidence,
  type Report as ReportData,
  useAsk,
  useCancelRun,
  useClearHistory,
  useConfirm,
  useLlmStatus,
  useRun,
  useSession,
  useTaskResult,
} from "./research";

const STEP_ORDER = [
  "plan",
  "analysis",
  "forecast",
  "validate",
  "report",
] as const;

/** Which step a run is in, from the task's progress (0 to 1). */
function stepIndex(progress: number): number {
  if (progress < 0.1) return 0;
  if (progress < 0.45) return 1;
  if (progress < 0.6) return 2;
  if (progress < 0.8) return 3;
  return 4;
}

interface Preview {
  payload_preview?: { role: string; content: string }[];
  note?: string;
  est_cost_usd_micros?: number;
  est_peak_mb?: number;
  steps?: string[];
  skipped?: string[];
}

function RunCard({ runId }: { runId: string }) {
  const run = useRun(runId);
  const taskId = run.data?.task_id;
  const task = useTaskResult(taskId);
  const message = useSystem((s) =>
    taskId ? s.taskMessages[taskId] : undefined,
  );
  const confirm = useConfirm();
  const cancel = useCancelRun();
  if (run.isError)
    return <ErrorState error={run.error} retry={() => void run.refetch()} />;
  if (!run.data)
    return <LoadingStatus className="q-run-note" label={COPY.loading} />;
  const status = String(run.data.run.status);
  const awaiting = task.data?.state === "awaiting_confirmation";
  const preview = (task.data?.result ?? {}) as Preview;
  const report = run.data.report as ReportData | null;
  const progress = task.data?.progress ?? 0;
  const at = stepIndex(progress);
  const paused = task.data?.state === "paused";
  const queued = task.data?.state === "queued";
  const waiting = task.data?.state === "waiting_resources";
  const label = paused
    ? "Research paused"
    : waiting
      ? "Waiting for resources"
      : queued
        ? "Research queued"
        : (message ?? "Research in progress…");
  return (
    <section className="q-run" aria-live="polite" aria-label="Research run">
      {status === "running" && !awaiting && (
        <div className="q-run-progress q-result-arrive">
          <p className="q-run-note q-activity-line">
            {!paused && <ActivityMark />}
            <span key={label} className="q-result-arrive">
              {label}
            </span>
          </p>
          <ProgressMeter
            label="Research progress"
            fraction={progress > 0 ? progress : undefined}
            paused={paused}
          />
          <ol className="q-run-steps" aria-label={COPY.working}>
            {STEP_ORDER.map((step, i) => {
              const state = i < at ? "done" : i === at ? "active" : "todo";
              return (
                <li
                  key={step}
                  className="q-run-step"
                  data-state={state}
                  aria-current={state === "active" ? "step" : undefined}
                >
                  {COPY.steps[step]}
                </li>
              );
            })}
          </ol>
          {(task.data?.notes.length ?? 0) > 0 && (
            <p className="q-run-note">{task.data?.notes.at(-1)}</p>
          )}
          {taskId && (
            <Button
              size="compact"
              icon={Square}
              onClick={() => {
                cancel.mutate(taskId);
              }}
            >
              {COPY.stopRun}
            </Button>
          )}
        </div>
      )}
      {awaiting && (
        <div
          className="q-confirm q-result-arrive"
          role="group"
          aria-label={COPY.confirmTitle}
        >
          <h3>{COPY.confirmTitle}</h3>
          <p>{COPY.confirmBody}</p>
          <details>
            <summary>{COPY.payload}</summary>
            <pre className="q-evidence-json">
              {JSON.stringify(preview.payload_preview ?? [], null, 2)}
            </pre>
            {preview.note && <p>{preview.note}</p>}
          </details>
          <p>
            {COPY.estCost}: $
            {((preview.est_cost_usd_micros ?? 0) / 1_000_000).toFixed(4)}.{" "}
            {COPY.estPeak}: {preview.est_peak_mb ?? 0} MB.
          </p>
          {(preview.steps?.length ?? 0) > 0 && (
            <p>
              {COPY.steps2}: {preview.steps?.join(", ")}
            </p>
          )}
          {(preview.skipped?.length ?? 0) > 0 && (
            <ul aria-label={COPY.skipped}>
              {preview.skipped?.map((t) => (
                <li key={t}>{t}</li>
              ))}
            </ul>
          )}
          <div className="q-run-confirm-actions">
            <Button
              variant="primary"
              icon={Send}
              onClick={() => {
                confirm.mutate(runId);
              }}
              aria-busy={confirm.isPending}
              disabled={confirm.isPending}
            >
              {COPY.confirm}
            </Button>
            {taskId && (
              <Button
                icon={X}
                onClick={() => {
                  cancel.mutate(taskId);
                }}
              >
                {COPY.cancel}
              </Button>
            )}
          </div>
        </div>
      )}
      {status === "failed" && <p role="alert">{COPY.failed}</p>}
      {status === "cancelled" && <p>{COPY.cancelled}</p>}
      {report && (
        <>
          <Report
            report={report}
            markdown={run.data.rendered_md}
            evidence={run.data.evidence as unknown as Evidence[]}
          />
          <p className="q-run-cost">
            {COPY.cost}:{" "}
            {Number(run.data.run.cost_usd_micros ?? 0) === 0
              ? COPY.free
              : `$${(Number(run.data.run.cost_usd_micros) / 1_000_000).toFixed(4)}`}
          </p>
        </>
      )}
    </section>
  );
}

export function Research() {
  const [question, setQuestion] = useState("");
  const [pending, setPending] = useState<string | null>(null);
  const [sessionId, setSessionId] = useState<string | null>(null);
  const [activeRun, setActiveRun] = useState<string | null>(null);
  const [confirmClear, setConfirmClear] = useState(false);
  const session = useSession(sessionId);
  const llm = useLlmStatus();
  const ask = useAsk();
  const clear = useClearHistory();
  const threadRef = useRef<HTMLDivElement>(null);
  const inputRef = useRef<HTMLTextAreaElement>(null);

  const submit = (override?: string) => {
    const text = (override ?? question).trim();
    if (text === "" || ask.isPending) return;
    setPending(text);
    setQuestion("");
    ask.mutate(
      { question: text, session_id: sessionId },
      {
        onSuccess: (started) => {
          setSessionId(started.session_id);
          setActiveRun(started.run_id);
        },
        onError: () => {
          setQuestion(text); // keep what was typed so it can be sent again
        },
        onSettled: () => {
          setPending(null);
        },
      },
    );
  };

  // The conversation in order: each question, then its run.
  const turns: { runId: string; text: string }[] = [];
  for (const m of session.data?.messages ?? []) {
    if (m.role === "user" && m.run_id)
      turns.push({ runId: m.run_id, text: m.content });
  }
  const known = new Set(turns.map((t) => t.runId));
  const optimisticRun = activeRun !== null && !known.has(activeRun);
  const count = turns.length + (pending !== null || optimisticRun ? 1 : 0);
  const blocked = llm.data && !llm.data.can_send ? llm.data.blocked_by : null;

  // Stay at the newest message when the thread grows.
  useEffect(() => {
    const el = threadRef.current;
    if (el) el.scrollTop = el.scrollHeight;
  }, [count, pending, activeRun, session.data?.messages.length]);

  const resetTo = (id: string | null) => {
    setSessionId(id);
    setActiveRun(null);
    setPending(null);
    inputRef.current?.focus();
  };
  const empty = count === 0;

  return (
    <div className="q-research">
      <ConversationHistory
        currentId={sessionId}
        onOpen={resetTo}
        onClear={() => {
          setConfirmClear(true);
        }}
      />
      <section className="q-research-main" aria-label={COPY.title}>
        <div className="q-thread" ref={threadRef}>
          {empty && (
            <div className="q-start">
              <p className="q-research-intro">{COPY.intro}</p>
              <p className="q-start-title">{COPY.examplesTitle}</p>
              <div className="q-start-examples">
                {COPY.examples.map((ex) => (
                  <button
                    key={ex}
                    type="button"
                    className="q-press q-example"
                    onClick={() => {
                      setQuestion(ex);
                      inputRef.current?.focus();
                    }}
                  >
                    {ex}
                  </button>
                ))}
              </div>
            </div>
          )}
          {turns.map((t) => (
            <div key={t.runId} className="q-turn">
              <p className="q-bubble q-bubble-user">{t.text}</p>
              <RunCard runId={t.runId} />
            </div>
          ))}
          {(pending !== null || optimisticRun) && (
            <div className="q-turn">
              {pending !== null && (
                <p className="q-bubble q-bubble-user">{pending}</p>
              )}
              {activeRun !== null && !known.has(activeRun) ? (
                <RunCard runId={activeRun} />
              ) : (
                <LoadingStatus
                  className="q-run-note"
                  label="Starting research…"
                />
              )}
            </div>
          )}
        </div>
        {blocked && (
          <p className="q-research-blocked" role="status">
            {COPY.blocked[blocked] ?? COPY.runningLocal}
          </p>
        )}
        {ask.isError && <ErrorState error={ask.error} retry={submit} />}
        <Composer
          inputRef={inputRef}
          value={question}
          onChange={setQuestion}
          onSubmit={submit}
          label="Research question"
          placeholder={COPY.placeholder}
          hint={COPY.composerHint}
          sendLabel={COPY.ask}
          busyLabel={COPY.asking}
          busy={ask.isPending}
        />
      </section>
      <ConfirmDialog
        open={confirmClear}
        onOpenChange={setConfirmClear}
        title={COPY.clearTitle}
        body={COPY.clearBody}
        confirmLabel={COPY.clearConfirm}
        destructive
        onConfirm={async () => {
          await clear.mutateAsync();
          resetTo(null);
        }}
      />
    </div>
  );
}
