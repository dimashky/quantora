/**
 * Footprint by process: Quantora's own processes first (engine, app, the WebKit renderer),
 * then the five processes using the most memory on this Mac. Each bar is the process's
 * share of unified memory, so the rows compare at a glance. Footprint is phys_footprint,
 * the figure Activity Monitor shows, never RSS.
 */

import { isTauri } from "@tauri-apps/api/core";

import type { Metrics } from "./data";
import { formatBytes } from "./data";
import { NA_REASONS } from "./data";
import { LastKnown, NotAvailable, SectionHeading } from "./parts";

interface Row {
  name: string;
  bytes: number | null;
  reason?: string;
  own?: boolean;
}

export function Processes({
  metrics,
  memsize,
  budgetMb,
}: {
  metrics: Metrics | null;
  memsize: number | undefined;
  budgetMb: number | undefined;
}) {
  const inApp = isTauri();
  const own: Row[] = [
    {
      name: "Engine",
      bytes: metrics ? metrics.engine_footprint : null,
      reason: metrics ? NA_REASONS.engine : NA_REASONS.metrics,
      own: true,
    },
    {
      name: "App",
      // In the browser preview the engine's parent is the harness script, not the app:
      // whatever it measured there is not Quantora's app.
      bytes: metrics && inApp ? metrics.app_footprint : null,
      reason: !metrics
        ? NA_REASONS.metrics
        : inApp
          ? NA_REASONS.app
          : NA_REASONS.appPreview,
      own: true,
    },
    {
      name: "WebKit content",
      bytes: null,
      reason: NA_REASONS.webkit,
      own: true,
    },
  ];
  const others: Row[] = (metrics?.top_processes ?? [])
    .slice(0, 5)
    .map(([name, bytes]) => ({ name, bytes }));
  const engine = metrics?.engine_footprint;

  return (
    <section className="q-sys-section" aria-labelledby="sys-processes">
      <SectionHeading
        id="sys-processes"
        aside={
          <>
            <LastKnown at={metrics?.t} />
            {engine != null && budgetMb !== undefined && (
              <span className="q-sys-aside">
                Engine at {Math.round((engine / (budgetMb * 1024 ** 2)) * 100)}%
                of budget
              </span>
            )}
          </>
        }
      >
        Footprint by process
      </SectionHeading>
      <ul className="q-proc" aria-label="Quantora's processes">
        {own.map((r) => (
          <ProcRow key={r.name} row={r} memsize={memsize} />
        ))}
      </ul>
      <p className="q-proc-divider" id="sys-top">
        Using the most memory on this Mac
      </p>
      {others.length === 0 ? (
        <p className="q-sys-quiet">
          {metrics ? "No other processes reported." : NA_REASONS.metrics}
        </p>
      ) : (
        <ul className="q-proc" aria-labelledby="sys-top">
          {others.map((r, i) => (
            <ProcRow key={`${r.name}-${String(i)}`} row={r} memsize={memsize} />
          ))}
        </ul>
      )}
    </section>
  );
}

function ProcRow({ row, memsize }: { row: Row; memsize: number | undefined }) {
  const share =
    row.bytes !== null && memsize ? Math.min(1, row.bytes / memsize) : null;
  return (
    <li className="q-proc-row" data-own={row.own === true ? "" : undefined}>
      <span className="q-proc-name" title={row.name}>
        {row.name}
      </span>
      <span className="q-proc-value">
        {row.bytes === null ? (
          <NotAvailable label={row.name} reason={row.reason ?? ""} />
        ) : (
          formatBytes(row.bytes)
        )}
      </span>
      <span className="q-meter q-proc-meter" aria-hidden="true">
        {share !== null && (
          <span
            className="q-meter-fill"
            style={{ width: `${String(Math.max(share * 100, 0.6))}%` }}
          />
        )}
      </span>
    </li>
  );
}
