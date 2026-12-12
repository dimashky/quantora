/** Stored findings with inline citations and the original Markdown export. */

import { ChartNoAxesCombined, Copy, FileText, X } from "lucide-react";
import { useId, useRef, useState } from "react";

import { Button } from "../../design/primitives";
import { useUi } from "../../state/ui";
import { isTimeframe } from "../AssetWorkspace/data";
import { COPY } from "./copy";
import type { Evidence, Report as ReportData } from "./research";

interface Props {
  report: ReportData;
  markdown: string | null;
  evidence: Evidence[];
}

const utcDateTime = new Intl.DateTimeFormat(undefined, {
  dateStyle: "medium",
  timeStyle: "short",
  timeZone: "UTC",
});

export function Report({ report, markdown, evidence }: Props) {
  const [copyStatus, setCopyStatus] = useState<"copied" | "failed" | null>(
    null,
  );
  const byId = new Map(evidence.map((item) => [item.id, item]));
  const citations = (ids: string[]) =>
    [...new Set(ids)].flatMap((id) => byId.get(id) ?? []);
  const sections = report.sections.filter(
    (section) => section.claims.length > 0 || section.note !== "",
  );
  const copy = async () => {
    if (markdown === null) return;
    try {
      await navigator.clipboard.writeText(markdown);
      setCopyStatus("copied");
    } catch {
      setCopyStatus("failed");
    }
  };

  return (
    <article className="q-report q-result-arrive" aria-label="Research report">
      <header className="q-report-header">
        <span className="q-report-icon">
          <FileText size={18} aria-hidden="true" />
        </span>
        <div>
          <h3>Research report</h3>
          <p className="q-report-meta">
            {report.mode === "local"
              ? "Local analysis"
              : "AI-assisted analysis"}
            {" · Data as of "}
            <time dateTime={new Date(report.as_of_ms).toISOString()}>
              {utcDateTime.format(report.as_of_ms)} UTC
            </time>
          </p>
        </div>
        {markdown !== null && (
          <Button size="compact" icon={Copy} onClick={() => void copy()}>
            {COPY.exportMd}
          </Button>
        )}
      </header>
      {copyStatus !== null && (
        <p
          className="q-report-feedback"
          role={copyStatus === "failed" ? "alert" : "status"}
        >
          {copyStatus === "copied"
            ? "Report copied as Markdown."
            : "Could not copy the report. Check clipboard access and try again."}
        </p>
      )}
      {report.banner !== "" && (
        <p className="q-report-banner">{report.banner}</p>
      )}
      {sections.map((section) => (
        <section key={section.key} className="q-report-section">
          <h4 className="q-report-h">{section.title}</h4>
          {section.note !== "" && (
            <p className="q-report-note">{section.note}</p>
          )}
          {section.claims.length > 0 && (
            <ul className="q-report-claims">
              {section.claims.map((claim, i) => (
                <li key={i} className="q-claim" data-kind={claim.kind}>
                  <span className="q-claim-kind">
                    {claim.kind === "fact" ? COPY.fact : COPY.interpretation}
                  </span>
                  <p className="q-claim-text">{claim.text}</p>
                  <Citations evidence={citations(claim.evidence_ids)} />
                </li>
              ))}
            </ul>
          )}
        </section>
      ))}
      {report.concerns.length > 0 && (
        <section className="q-report-section q-report-box">
          <h4 className="q-report-h">{COPY.concerns}</h4>
          <ul className="q-report-claims">
            {report.concerns.map((concern, i) => (
              <li
                key={`${concern.code}-${String(i)}`}
                data-severity={concern.severity}
              >
                <p>{concern.text}</p>
                <Citations evidence={citations(concern.evidence_ids)} />
              </li>
            ))}
          </ul>
        </section>
      )}
      {report.skipped.length > 0 && (
        <section className="q-report-section q-report-box">
          <h4 className="q-report-h">{COPY.skipped}</h4>
          <ul>
            {report.skipped.map((item) => (
              <li key={item}>{item}</li>
            ))}
          </ul>
        </section>
      )}
    </article>
  );
}

function Citations({ evidence }: { evidence: Evidence[] }) {
  const [open, setOpen] = useState<string | null>(null);
  const trigger = useRef<HTMLButtonElement | null>(null);
  const panelId = useId();
  const chosen = evidence.find((item) => item.id === open);
  if (evidence.length === 0) return null;

  return (
    <div className="q-citations">
      <div className="q-citation-list">
        {evidence.map((item) => (
          <button
            key={item.id}
            type="button"
            className="q-chip q-press"
            aria-label={`Evidence ${item.id}`}
            aria-expanded={item.id === open}
            aria-controls={item.id === open ? panelId : undefined}
            title={item.tool.replaceAll("_", " ")}
            onClick={(event) => {
              trigger.current = event.currentTarget;
              setOpen(item.id === open ? null : item.id);
            }}
          >
            {item.id}
          </button>
        ))}
      </div>
      {chosen && (
        <EvidencePanel
          id={panelId}
          evidence={chosen}
          onClose={() => {
            setOpen(null);
            trigger.current?.focus();
          }}
        />
      )}
    </div>
  );
}

function EvidencePanel({
  id,
  evidence,
  onClose,
}: {
  id: string;
  evidence: Evidence;
  onClose: () => void;
}) {
  const { instrument_id: instrumentId, tf, source, symbol } = evidence.dataset;
  return (
    <aside
      id={id}
      className="q-evidence"
      aria-label={`Evidence ${evidence.id}`}
    >
      <header className="q-evidence-head">
        <div>
          <strong>
            {evidence.id} · {evidence.tool.replaceAll("_", " ")}
          </strong>
          <p className="q-report-meta">{evidence.kind.replaceAll("_", " ")}</p>
        </div>
        <Button icon={X} size="compact" variant="quiet" onClick={onClose}>
          {COPY.close}
        </Button>
      </header>
      <dl className="q-evidence-facts">
        <div>
          <dt>{COPY.source}</dt>
          <dd>{source ?? "Unavailable"}</dd>
        </div>
        {symbol && (
          <div>
            <dt>Asset</dt>
            <dd>
              {symbol}
              {tf ? ` · ${tf}` : ""}
            </dd>
          </div>
        )}
        <div>
          <dt>{COPY.asOf}</dt>
          <dd>
            <time dateTime={new Date(evidence.as_of_ms).toISOString()}>
              {utcDateTime.format(evidence.as_of_ms)} UTC
            </time>
          </dd>
        </div>
        {evidence.quality_flags.length > 0 && (
          <div>
            <dt>{COPY.flags}</dt>
            <dd>{[...new Set(evidence.quality_flags)].join(", ")}</dd>
          </div>
        )}
      </dl>
      <details>
        <summary>Evidence values</summary>
        <pre className="q-evidence-json">
          {JSON.stringify(evidence.summary, null, 2)}
        </pre>
      </details>
      {instrumentId !== undefined && tf !== undefined && isTimeframe(tf) && (
        <Button
          icon={ChartNoAxesCombined}
          size="compact"
          onClick={() => {
            useUi
              .getState()
              .openAsset({ instrumentId, tf, ...(source ? { source } : {}) });
          }}
        >
          {COPY.openChart}
        </Button>
      )}
    </aside>
  );
}
