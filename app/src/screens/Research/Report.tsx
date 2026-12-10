/** A stored report: sections with fact and interpretation apart, and evidence chips. */

import { ChartNoAxesCombined, Copy } from "lucide-react";
import { useState } from "react";

import { Button } from "../../design/primitives";
import type { Timeframe } from "../../engine/bars";
import { useUi } from "../../state/ui";
import { COPY } from "./copy";
import type { Evidence, Report as ReportData } from "./research";

interface Props {
  report: ReportData;
  markdown: string | null;
  evidence: Evidence[];
}

export function Report({ report, markdown, evidence }: Props) {
  const [open, setOpen] = useState<string | null>(null);
  const [copied, setCopied] = useState(false);
  const byId = new Map(evidence.map((e) => [e.id, e]));
  const chosen = open === null ? undefined : byId.get(open);
  const sections = report.sections.filter(
    (s) => s.claims.length > 0 || s.note !== "",
  );
  return (
    <article className="q-report q-result-arrive" aria-label="Research report">
      {report.banner !== "" && (
        <p className="q-report-banner">{report.banner}</p>
      )}
      {sections.map((section) => (
        <section key={section.key} className="q-report-section">
          <h3 className="q-report-h">{section.title}</h3>
          {section.note !== "" && (
            <p className="q-report-note">{section.note}</p>
          )}
          <ul className="q-report-claims">
            {section.claims.map((claim, i) => (
              <li
                key={`${section.key}-${String(i)}`}
                className={`q-claim q-claim-${claim.kind}`}
              >
                <span className="q-claim-kind">
                  {claim.kind === "fact" ? COPY.fact : COPY.interpretation}
                </span>
                <span className="q-claim-text">{claim.text}</span>
                {claim.evidence_ids.map((id) => (
                  <button
                    key={id}
                    type="button"
                    className="q-chip q-press"
                    aria-label={`Evidence ${id}`}
                    aria-pressed={open === id}
                    onClick={() => {
                      setOpen(open === id ? null : id);
                    }}
                  >
                    {id}
                  </button>
                ))}
              </li>
            ))}
          </ul>
        </section>
      ))}
      {report.skipped.length > 0 && (
        <section className="q-report-section q-report-box">
          <h3 className="q-report-h">{COPY.skipped}</h3>
          <ul>
            {report.skipped.map((t) => (
              <li key={t}>{t}</li>
            ))}
          </ul>
        </section>
      )}
      {report.concerns.length > 0 && (
        <section className="q-report-section q-report-box">
          <h3 className="q-report-h">{COPY.concerns}</h3>
          <ul>
            {report.concerns.map((c, i) => (
              <li key={`${c.code}-${String(i)}`} data-severity={c.severity}>
                {c.text}
              </li>
            ))}
          </ul>
        </section>
      )}
      {chosen && (
        <aside className="q-evidence" aria-label={`Evidence ${chosen.id}`}>
          <header className="q-evidence-head">
            <strong>{chosen.id}</strong> {chosen.tool.replaceAll("_", " ")} (
            {chosen.kind.replaceAll("_", " ")})
            <Button
              variant="quiet"
              onClick={() => {
                setOpen(null);
              }}
            >
              {COPY.close}
            </Button>
          </header>
          <p>
            {COPY.asOf} {new Date(chosen.as_of_ms).toISOString()}. {COPY.source}
            : {chosen.dataset.source ?? "n/a"}
          </p>
          {chosen.quality_flags.length > 0 && (
            <p>
              {COPY.flags}: {chosen.quality_flags.join(", ")}
            </p>
          )}
          <pre className="q-evidence-json">
            {JSON.stringify(chosen.summary, null, 2)}
          </pre>
          {chosen.dataset.instrument_id !== undefined &&
            chosen.dataset.tf !== undefined && (
              <Button
                icon={ChartNoAxesCombined}
                size="compact"

                onClick={() => {
                  const ds = chosen.dataset;
                  useUi.getState().openAsset({
                    instrumentId: ds.instrument_id ?? 0,
                    tf: ds.tf as Timeframe,
                    ...(ds.source ? { source: ds.source } : {}),
                  });
                }}
              >
                {COPY.openChart}
              </Button>
            )}
        </aside>
      )}
      {markdown !== null && (
        <Button
          size="compact"
          icon={Copy}
          onClick={() => {
            void navigator.clipboard.writeText(markdown).then(() => {
              setCopied(true);
            });
          }}
        >
          {copied ? COPY.copied : COPY.exportMd}
        </Button>
      )}
    </article>
  );
}
