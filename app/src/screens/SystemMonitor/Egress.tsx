/**
 * The network mode and the latest egress attempts. Each row is what the engine's audit log
 * holds: method, host, path and outcome. Query values and headers are never recorded, so
 * they cannot appear here. Mode changes live in Settings.
 */

import { useEffect, useRef, useState } from "react";
import { useQueryClient } from "@tanstack/react-query";

import { queryKeys } from "../../engine/queries";
import { useSystem } from "../../state/system";
import { MODE_LABELS, type NetworkMode } from "../../shell/labels";
import { useSettings } from "../../shared/settings";
import { type AuditRow, EGRESS_ROWS, formatWhen, useEgressLog } from "./data";
import { SectionHeading } from "./parts";

const MODE_NOTES: Record<NetworkMode, string> = {
  offline:
    "Nothing leaves this Mac. Any request is refused and logged. Change the mode in Settings.",
  sync: "Quantora fetches market data from its providers, and only from them. Change the mode in Settings.",
  hybrid:
    "Allows market data sync and configured AI features. Change the mode in Settings.",
};

const REFUSALS: Record<string, string> = {
  "network.blocked": "Refused: offline",
  "network.host_not_allowed": "Refused: host not allowed",
};

function text(v: unknown): string | null {
  return typeof v === "string" || typeof v === "number" ? String(v) : null;
}

function outcome(row: AuditRow): { label: string; refused: boolean } {
  const d = row.detail ?? {};
  if (row.kind === "egress_blocked") {
    const reason = text(d.reason) ?? "";
    return { label: REFUSALS[reason] ?? "Refused", refused: true };
  }
  const ms =
    typeof d.ms === "number" ? `${d.ms.toLocaleString("en-US")} ms` : null;
  const status = text(d.status);
  const error = text(d.error);
  if (status)
    return { label: [status, ms].filter(Boolean).join(", "), refused: false };
  return {
    label: [
      error === "cancelled"
        ? "Cancelled"
        : `Failed${error ? `: ${error}` : ""}`,
      ms,
    ]
      .filter(Boolean)
      .join(", "),
    refused: false,
  };
}

/**
 * Whether `ref` is on screen. Without an IntersectionObserver (a test, an old webview) the
 * element counts as visible. The observer is disconnected on unmount.
 */
function useOnScreen<T extends Element>() {
  const ref = useRef<T>(null);
  const [visible, setVisible] = useState(
    typeof IntersectionObserver === "undefined",
  );
  useEffect(() => {
    const el = ref.current;
    if (!el || typeof IntersectionObserver === "undefined") return;
    const observer = new IntersectionObserver((entries) => {
      const last = entries.at(-1);
      if (last) setVisible(last.isIntersecting);
    });
    observer.observe(el);
    return () => {
      observer.disconnect();
    };
  }, []);
  return [ref, visible] as const;
}

export function Egress() {
  const mode = useSettings().data?.network_mode;
  const [ref, visible] = useOnScreen<HTMLElement>();
  const log = useEgressLog(visible);
  const qc = useQueryClient();
  // An engine notice (a refusal, a network change) can mean a new egress row.
  const notices = useSystem((s) => s.notices);
  const latestNotice = notices.at(-1);
  const seen = useRef(latestNotice);
  useEffect(() => {
    if (latestNotice === seen.current) return;
    seen.current = latestNotice;
    if (visible)
      void qc.invalidateQueries({
        queryKey: queryKeys.audit({ egress: EGRESS_ROWS }),
      });
  }, [latestNotice, visible, qc]);
  const rows = log.data ?? [];
  return (
    <section
      ref={ref}
      className="q-sys-section q-sys-egress"
      aria-labelledby="sys-network"
    >
      <SectionHeading
        id="sys-network"
        aside={
          <span className="q-sys-aside">Latest {EGRESS_ROWS} requests</span>
        }
      >
        Network
      </SectionHeading>
      <div className="q-mode" data-mode={mode}>
        <span className="q-mode-name">
          <span className="q-mode-dot" aria-hidden="true" />
          {mode ? MODE_LABELS[mode] : "—"}
        </span>
        {mode && <span className="q-mode-note">{MODE_NOTES[mode]}</span>}
      </div>
      {log.error ? (
        <div className="q-sys-error" role="alert">
          <p>{log.error.message}</p>
          {"hint" in log.error && typeof log.error.hint === "string" && (
            <p className="q-sys-hint">{log.error.hint}</p>
          )}
        </div>
      ) : log.data && rows.length === 0 ? (
        <p className="q-sys-empty">
          No requests yet — Sync a symbol from the Data screen to fetch bars
        </p>
      ) : (
        <table className="q-egress q-workspace-table" aria-label="Egress log">
          <thead>
            <tr>
              <th scope="col" className="q-egress-when">
                Time
              </th>
              <th scope="col">Request</th>
              <th scope="col" className="q-egress-outcome">
                Result
              </th>
            </tr>
          </thead>
          <tbody>
            {rows.map((r) => {
              const d = r.detail ?? {};
              const o = outcome(r);
              return (
                <tr
                  key={`${r.kind}-${String(r.id)}`}
                  data-refused={o.refused || undefined}
                >
                  <td className="q-egress-when">
                    <time dateTime={new Date(r.ts).toISOString()}>
                      {formatWhen(r.ts)}
                    </time>
                  </td>
                  <td>
                    <span className="q-egress-host">
                      {text(d.host) ?? r.target}
                    </span>
                    <span className="q-egress-req">
                      {[text(d.method), text(d.path)].filter(Boolean).join(" ")}
                    </span>
                  </td>
                  <td className="q-egress-outcome">{o.label}</td>
                </tr>
              );
            })}
          </tbody>
        </table>
      )}
    </section>
  );
}
