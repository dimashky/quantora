/**
 * Research: ask a question, review what would be sent, read a cited report, reopen history.
 * Every assistant turn is a run card that follows its run until it ends.
 */

import {
  ArrowUpRight,
  BarChart3,
  ClipboardCheck,
  FileSearch,
  History,
  Plus,
  Send,
  ShieldCheck,
  Square,
  X,
} from "lucide-react";
import "../../shared/chat/chat.css";
import "./research.css";

import { useId, useLayoutEffect, useRef, useState } from "react";

import {
  ActivityMark,
  LoadingStatus,
  ProgressMeter,
} from "../../shared/Activity";
import { Button } from "../../design/primitives";
import { Composer } from "../../shared/chat/Composer";
import { ConfirmDialog } from "../../shared/ConfirmDialog";
import { ErrorState } from "../../shared/states";
import { useUi } from "../../state/ui";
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

const EXAMPLE_ICONS = [BarChart3, FileSearch, ClipboardCheck, ShieldCheck];

function RunCard({ runId }: { runId: string }) {
  const run = useRun(runId);
  const taskId = run.data?.task_id;
  const storedStatus = run.data?.run.status;
  const status =
    storedStatus === "running" && taskId === null
      ? "interrupted"
      : storedStatus;
  const task = useTaskResult(status === "running" ? taskId : null);
  const message = useSystem((s) =>
    taskId ? s.taskMessages[taskId] : undefined,
  );
  const confirm = useConfirm();
  const cancel = useCancelRun();
  if (run.isError && !run.data)
    return <ErrorState error={run.error} retry={() => void run.refetch()} />;
  if (!run.data)
    return <LoadingStatus className="q-run-note" label={COPY.loading} />;
  const awaiting =
    status === "running" && task.data?.state === "awaiting_confirmation";
  const acting = confirm.isPending || cancel.isPending;
  const actionError = confirm.error ?? cancel.error;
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
    <section className="q-run" aria-label="Research run">
      {status === "running" && !awaiting && (
        <div className="q-run-progress q-result-arrive">
          <p className="q-run-note q-activity-line" role="status">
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
              disabled={acting}
              aria-busy={cancel.isPending}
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
          <header className="q-confirm-head">
            <ShieldCheck size={20} aria-hidden="true" />
            <div>
              <h3>{COPY.confirmTitle}</h3>
              <p>{COPY.confirmBody}</p>
            </div>
          </header>
          <details>
            <summary>{COPY.payload}</summary>
            <div className="q-research-payload">
              {preview.payload_preview?.map(({ role, content }, index) => (
                <div key={index}>
                  <strong>{role}</strong>
                  <p>{content}</p>
                </div>
              ))}
            </div>
            {preview.note && <p>{preview.note}</p>}
          </details>
          <dl className="q-run-estimates">
            {preview.est_cost_usd_micros !== undefined && (
              <div>
                <dt>{COPY.estCost}</dt>
                <dd>${(preview.est_cost_usd_micros / 1_000_000).toFixed(4)}</dd>
              </div>
            )}
            {preview.est_peak_mb !== undefined && (
              <div>
                <dt>{COPY.estPeak}</dt>
                <dd>{preview.est_peak_mb} MB</dd>
              </div>
            )}
            {(preview.steps?.length ?? 0) > 0 && (
              <div>
                <dt>{COPY.steps2}</dt>
                <dd>
                  {preview.steps
                    ?.map((step) => step.replaceAll("_", " "))
                    .join(", ")}
                </dd>
              </div>
            )}
          </dl>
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
              disabled={acting}
            >
              {COPY.confirm}
            </Button>
            {taskId && (
              <Button
                icon={X}
                disabled={acting}
                aria-busy={cancel.isPending}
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
      {actionError && <ErrorState error={actionError} />}
      {task.isError && status === "running" && (
        <ErrorState error={task.error} retry={() => void task.refetch()} />
      )}
      {status === "failed" && <ErrorState error={{ message: COPY.failed }} />}
      {status === "interrupted" && (
        <p className="q-run-note" role="status">
          Research was interrupted. Ask the question again to start a new run.
        </p>
      )}
      {status === "cancelled" && (
        <p className="q-run-note" role="status">
          {COPY.cancelled}
        </p>
      )}
      {status === "completed" && report === null && (
        <p className="q-run-note">No report was saved for this run.</p>
      )}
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

interface SubmittedQuestion {
  text: string;
  runId: string | null;
}

export function Research() {
  const [question, setQuestion] = useState("");
  const [submitted, setSubmitted] = useState<SubmittedQuestion | null>(null);
  const [failedQuestion, setFailedQuestion] = useState<string | null>(null);
  const [sessionId, setSessionId] = useState<string | null>(null);
  const [historyOpen, setHistoryOpen] = useState(false);
  const [confirmClear, setConfirmClear] = useState(false);
  const session = useSession(sessionId);
  const llm = useLlmStatus();
  const ask = useAsk();
  const clear = useClearHistory();
  const setScreen = useUi((state) => state.setScreen);
  const historyId = useId();
  const threadRef = useRef<HTMLDivElement>(null);
  const headingRef = useRef<HTMLHeadingElement>(null);
  const latestRef = useRef<HTMLDivElement>(null);
  const inputRef = useRef<HTMLTextAreaElement>(null);
  const exampleDraft = useRef<string | null>(null);
  const starting = useRef(false);

  const sessionUnavailable = sessionId !== null && !session.data;
  const submit = (retryText?: string) => {
    const draft = retryText ?? question;
    const text = draft.trim();
    if (
      text === "" ||
      starting.current ||
      clear.isPending ||
      sessionUnavailable
    )
      return;
    const placeholder = draft.indexOf("[symbol]");
    if (placeholder >= 0) {
      inputRef.current?.focus();
      inputRef.current?.setSelectionRange(
        placeholder,
        placeholder + "[symbol]".length,
      );
      return;
    }

    starting.current = true;
    setSubmitted({ text, runId: null });
    setFailedQuestion(null);
    if (retryText === undefined || question.trim() === text) setQuestion("");
    ask.mutate(
      { question: text, session_id: sessionId },
      {
        onSuccess: (result) => {
          setSessionId(result.session_id);
          setSubmitted({ text, runId: result.run_id });
        },
        onError: () => {
          setSubmitted(null);
          setFailedQuestion(text);
          setQuestion((draft) => (draft === "" ? text : draft));
        },
        onSettled: () => {
          starting.current = false;
        },
      },
    );
  };

  const turns = (session.data?.messages ?? []).flatMap((m) =>
    m.role === "user" && m.run_id ? [{ runId: m.run_id, text: m.content }] : [],
  );
  const optimistic =
    submitted && !turns.some((t) => t.runId === submitted.runId)
      ? submitted
      : null;
  const messages = optimistic ? [...turns, optimistic] : turns;
  const blocked = llm.data && !llm.data.can_send ? llm.data.blocked_by : null;
  const local = llm.data?.can_send === false;
  const sending = submitted !== null && submitted.runId === null;
  const busy = ask.isPending || clear.isPending;
  const title =
    session.data?.session.title ??
    (sessionUnavailable ? "Conversation" : COPY.newTitle);

  // On submit, anchor to the question. Polling and expanding evidence leave the
  // reader's position alone, even if an arriving report is taller than the viewport.
  useLayoutEffect(() => {
    if (
      sending &&
      latestRef.current &&
      "scrollIntoView" in HTMLElement.prototype
    )
      latestRef.current.scrollIntoView({ block: "start", inline: "nearest" });
  }, [sending]);

  useLayoutEffect(() => {
    const draft = exampleDraft.current;
    if (draft === null) return;
    exampleDraft.current = null;
    if (draft !== question) return;
    const placeholder = question.indexOf("[symbol]");
    inputRef.current?.focus();
    inputRef.current?.setSelectionRange(
      placeholder,
      placeholder + "[symbol]".length,
    );
  }, [question]);

  const resetTo = (id: string | null) => {
    if (starting.current) return;
    setSessionId(id);
    setSubmitted(null);
    setFailedQuestion(null);
    ask.reset();
    setHistoryOpen(false);
    if (threadRef.current) threadRef.current.scrollTop = 0;
    if (id === null && !sessionUnavailable) inputRef.current?.focus();
    else headingRef.current?.focus();
  };

  return (
    <div className="q-research">
      <div className="q-research-mobile-actions">
        <Button
          icon={History}
          size="compact"
          aria-controls={historyId}
          aria-expanded={historyOpen}
          onClick={() => {
            setHistoryOpen((open) => !open);
          }}
        >
          Conversations
        </Button>
        <Button
          icon={Plus}
          size="compact"
          disabled={busy}
          onClick={() => {
            resetTo(null);
          }}
        >
          {COPY.newSession}
        </Button>
      </div>
      <ConversationHistory
        id={historyId}
        expanded={historyOpen}
        currentId={sessionId}
        busy={busy}
        onOpen={resetTo}
        onClear={() => {
          setConfirmClear(true);
        }}
      />
      <section className="q-research-main" aria-label={COPY.title}>
        <header className="q-research-header q-workspace-header">
          <h2
            className="q-workspace-heading"
            ref={headingRef}
            tabIndex={-1}
            title={title}
          >
            {title}
          </h2>
          {llm.data && (
            <span className="q-research-mode" data-local={local}>
              {local ? "Local analysis" : "AI available"}
            </span>
          )}
        </header>
        <div className="q-thread" ref={threadRef}>
          <div className="q-research-thread-inner">
            {sessionUnavailable && session.isError && (
              <ErrorState
                error={session.error}
                retry={() => void session.refetch()}
              />
            )}
            {sessionUnavailable && session.isPending && (
              <LoadingStatus label="Opening conversation…" />
            )}
            {!sessionUnavailable && messages.length === 0 && (
              <div className="q-start">
                <FileSearch
                  className="q-research-start-icon"
                  size={36}
                  strokeWidth={1.5}
                  aria-hidden="true"
                />
                <h3 className="q-research-start-title">
                  What do you want to investigate?
                </h3>
                <p className="q-research-intro">{COPY.intro}</p>
                <p className="q-start-title">{COPY.examplesTitle}</p>
                <div className="q-start-examples">
                  {COPY.examples.map((example, i) => {
                    const Icon = EXAMPLE_ICONS[i] ?? FileSearch;
                    return (
                      <button
                        key={example}
                        type="button"
                        className="q-press q-example"
                        onClick={() => {
                          if (question === example) {
                            inputRef.current?.focus();
                            const index = example.indexOf("[symbol]");
                            inputRef.current?.setSelectionRange(
                              index,
                              index + "[symbol]".length,
                            );
                          } else {
                            exampleDraft.current = example;
                            setQuestion(example);
                          }
                        }}
                      >
                        <Icon size={17} aria-hidden="true" />
                        <span>{example}</span>
                        <ArrowUpRight size={14} aria-hidden="true" />
                      </button>
                    );
                  })}
                </div>
              </div>
            )}
            {messages.map((t, i) => (
              <div
                key={t.runId ?? "starting"}
                className="q-turn"
                ref={i === messages.length - 1 ? latestRef : undefined}
              >
                <p className="q-bubble q-bubble-user">{t.text}</p>
                {t.runId ? (
                  <RunCard runId={t.runId} />
                ) : (
                  <LoadingStatus
                    className="q-run-note"
                    label="Starting research…"
                  />
                )}
              </div>
            ))}
          </div>
        </div>
        <footer className="q-research-compose">
          {blocked && (
            <div className="q-research-blocked">
              <p role="status">{COPY.blocked[blocked] ?? COPY.runningLocal}</p>
              <Button
                size="compact"
                variant="quiet"
                onClick={() => {
                  setScreen("settings");
                }}
              >
                Settings
              </Button>
            </div>
          )}
          {ask.isError && failedQuestion !== null && (
            <ErrorState
              error={ask.error}
              retry={() => {
                submit(failedQuestion);
              }}
            />
          )}
          <Composer
            inputRef={inputRef}
            value={question}
            onChange={setQuestion}
            onSubmit={submit}
            label="Research question"
            placeholder={COPY.placeholder}
            hint={
              question.includes("[symbol]")
                ? "Replace [symbol] with an asset in your library."
                : COPY.composerHint
            }
            sendLabel={COPY.ask}
            busyLabel={COPY.asking}
            busy={ask.isPending}
            disabled={sessionUnavailable || clear.isPending}
          />
        </footer>
      </section>
      <ConfirmDialog
        open={confirmClear}
        onOpenChange={setConfirmClear}
        title={COPY.clearTitle}
        body={COPY.clearBody}
        confirmLabel={COPY.clearConfirm}
        destructive
        focusAfterConfirm={() => inputRef.current}
        onConfirm={async () => {
          await clear.mutateAsync();
          resetTo(null);
        }}
      />
    </div>
  );
}
