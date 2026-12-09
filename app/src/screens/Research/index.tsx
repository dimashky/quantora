/**
 * Research: ask a question, review what would be sent, read a cited report, reopen history.
 * Every assistant turn is a run card that follows its run until it ends.
 */

import "./research.css";

import { useState } from "react";

import { Button } from "../../design/primitives";
import { ConfirmDialog } from "../../shared/ConfirmDialog";
import { ErrorState } from "../../shared/states";
import { COPY } from "./copy";
import { Report } from "./Report";
import {
  type Evidence,
  type Report as ReportData,
  useAsk,
  useClearHistory,
  useConfirm,
  useLlmStatus,
  useRun,
  useSession,
  useSessions,
  useTaskResult,
} from "./research";

const STEP_ORDER = [
  "plan",
  "analysis",
  "forecast",
  "validate",
  "report",
] as const;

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
  const confirm = useConfirm();
  if (run.isError)
    return <ErrorState error={run.error} retry={() => void run.refetch()} />;
  if (!run.data) return <p aria-busy="true">{COPY.loading}</p>;
  const status = String(run.data.run.status);
  const awaiting = task.data?.state === "awaiting_confirmation";
  const preview = (task.data?.result ?? {}) as Preview;
  const report = run.data.report as ReportData | null;
  return (
    <section className="q-run" aria-live="polite" aria-label="Research run">
      {status === "running" && !awaiting && (
        <ol className="q-run-steps">
          {STEP_ORDER.map((s) => (
            <li key={s}>{COPY.steps[s]}</li>
          ))}
        </ol>
      )}
      {awaiting && (
        <div className="q-confirm" role="group" aria-label={COPY.confirmTitle}>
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
          <Button
            onClick={() => {
              confirm.mutate(runId);
            }}
          >
            {COPY.confirm}
          </Button>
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
  const [sessionId, setSessionId] = useState<string | null>(null);
  const [activeRun, setActiveRun] = useState<string | null>(null);
  const [search, setSearch] = useState("");
  const [confirmClear, setConfirmClear] = useState(false);
  const sessions = useSessions(search);
  const session = useSession(sessionId);
  const llm = useLlmStatus();
  const ask = useAsk();
  const clear = useClearHistory();

  const submit = () => {
    const text = question.trim();
    if (text === "" || ask.isPending) return;
    ask.mutate(
      { question: text, session_id: sessionId },
      {
        onSuccess: (started) => {
          setSessionId(started.session_id);
          setActiveRun(started.run_id);
          setQuestion("");
        },
      },
    );
  };

  const runs = [
    ...new Set(
      (session.data?.messages ?? [])
        .filter((m) => m.role === "assistant" && m.run_id)
        .map((m) => m.run_id ?? ""),
    ),
  ];
  const shown =
    activeRun && !runs.includes(activeRun) ? [...runs, activeRun] : runs;
  const blocked = llm.data && !llm.data.can_send ? llm.data.blocked_by : null;

  return (
    <div className="q-research">
      <aside className="q-research-side" aria-label={COPY.history}>
        <Button
          variant="quiet"
          onClick={() => {
            setSessionId(null);
            setActiveRun(null);
          }}
        >
          {COPY.newSession}
        </Button>
        <input
          className="q-input"
          type="search"
          aria-label={COPY.searchHistory}
          placeholder={COPY.searchHistory}
          value={search}
          onChange={(e) => {
            setSearch(e.target.value);
          }}
        />
        <ul className="q-research-list">
          {sessions.data?.length === 0 && <li>{COPY.noHistory}</li>}
          {sessions.data?.map((s) => (
            <li key={s.id}>
              <button
                type="button"
                className="q-press q-research-item"
                aria-current={s.id === sessionId ? "true" : undefined}
                onClick={() => {
                  setSessionId(s.id);
                  setActiveRun(null);
                }}
              >
                {s.title}
              </button>
            </li>
          ))}
        </ul>
        <Button
          variant="quiet"
          onClick={() => {
            setConfirmClear(true);
          }}
        >
          {COPY.clear}
        </Button>
      </aside>
      <div className="q-research-main">
        <p className="q-research-intro">{COPY.intro}</p>
        {blocked && (
          <p className="q-research-blocked" role="status">
            {COPY.blocked[blocked] ?? COPY.runningLocal}
          </p>
        )}
        {session.data?.messages
          .filter((m) => m.role === "user")
          .map((m, i) => (
            <p key={`${String(m.ts)}-${String(i)}`} className="q-research-q">
              {m.content}
            </p>
          ))}
        {shown.map((id) => (
          <RunCard key={id} runId={id} />
        ))}
        {ask.isError && <ErrorState error={ask.error} retry={submit} />}
        <form
          className="q-research-ask"
          onSubmit={(e) => {
            e.preventDefault();
            submit();
          }}
        >
          <textarea
            className="q-input"
            aria-label="Research question"
            placeholder={COPY.placeholder}
            value={question}
            maxLength={2000}
            rows={3}
            onChange={(e) => {
              setQuestion(e.target.value);
            }}
          />
          <Button type="submit" aria-busy={ask.isPending}>
            {ask.isPending ? COPY.asking : COPY.ask}
          </Button>
        </form>
      </div>
      <ConfirmDialog
        open={confirmClear}
        onOpenChange={setConfirmClear}
        title={COPY.clearTitle}
        body={COPY.clearBody}
        confirmLabel={COPY.clearConfirm}
        destructive
        onConfirm={async () => {
          await clear.mutateAsync();
          setSessionId(null);
          setActiveRun(null);
        }}
      />
    </div>
  );
}
