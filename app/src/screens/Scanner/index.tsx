/**
 * Scanner: ask which instruments currently show a condition, across a universe, on local
 * data only. Results are observations as of the run time; they describe the past.
 */

import "./scanner.css";

import { Button } from "../../design/primitives";
import { EmptyState, ErrorState } from "../../shared/states";
import { useInstruments } from "../../shared/instruments";
import { useUi } from "../../state/ui";
import { useWatchlists } from "../Watchlists/data";
import { taskActions } from "../SystemMonitor/data";
import { describeConfig, runTime } from "./describe";
import { ResultsTable } from "./ResultsTable";
import { RunsList } from "./RunsList";
import { ScanForm } from "./ScanForm";
import { useScan, type ScanOrigin } from "./useScan";
import { useScanFeatures, useScanRuns } from "./useScanRuns";

export const SCAN_COPY =
  "Observations on the latest data; they describe the past and are not recommendations.";

export const INTERRUPTED =
  "The scan stopped before it finished, so nothing was saved. Run it again, or resume it from System Monitor.";

const LEAD: Record<ScanOrigin, string> = {
  found: "A scan is already running. It is: ",
  mine: "Scanning: ",
  reused: "The same scan was already running, so it carries on: ",
  resumed: "The same scan was paused and has been resumed: ",
};

export function Scanner() {
  const features = useScanFeatures();
  const runs = useScanRuns();
  const watchlists = useWatchlists();
  const instruments = useInstruments();
  const scan = useScan();
  const openAsset = useUi((s) => s.openAsset);

  const lists = watchlists.data ?? [];
  const feats = features.data ?? [];
  const view = scan.view;
  const shown = view.state === "ready" ? view.detail : null;

  return (
    <section className="q-scan" aria-label="Scanner">
      <aside className="q-scan-side">
        {features.data === undefined ? (
          features.isError ? (
            <ErrorState
              error={features.error}
              retry={() => {
                void features.refetch();
              }}
            />
          ) : (
            <p className="q-scan-quiet" aria-busy="true">
              Loading the scanner
            </p>
          )
        ) : (
          <ScanForm
            features={feats}
            watchlists={lists}
            instruments={instruments.data ?? []}
            busy={scan.active || scan.starting}
            onRun={scan.start}
          />
        )}
        <h2 className="q-scan-heading">Recent runs</h2>
        {(runs.data ?? []).length === 0 ? (
          <p className="q-scan-quiet">No scans yet.</p>
        ) : (
          <RunsList
            runs={runs.data ?? []}
            watchlists={lists}
            openId={shown?.run.id ?? null}
            onOpen={scan.open}
          />
        )}
      </aside>
      <div className="q-scan-main">
        <p className="q-scan-copy">{SCAN_COPY}</p>
        {scan.startError !== null && <ErrorState error={scan.startError} />}
        {scan.task?.state === "failed" && scan.task.error !== null && (
          <ErrorState error={scan.task.error} />
        )}
        {scan.task?.state === "cancelled" && (
          <p className="q-scan-quiet" role="status">
            The scan was cancelled; nothing was saved.
          </p>
        )}
        {scan.task?.state === "interrupted" && (
          <p className="q-scan-quiet" role="status">
            {INTERRUPTED}
          </p>
        )}
        {scan.task !== undefined && scan.active && scan.config !== null && (
          <section className="q-scan-active" aria-label="Scan in progress">
            <p>
              {LEAD[scan.origin]}
              {describeConfig(scan.config, feats, lists)}.
            </p>
            <p className="q-scan-figures">
              {scan.progressText ??
                `${String(Math.round(scan.task.progress * 100))}% done`}
              {scan.task.state === "paused" && " (paused)"}
            </p>
            <div className="q-scan-row">
              {taskActions(scan.task.state).map((a) => (
                <Button
                  key={a}
                  onClick={() => {
                    scan.act(a);
                  }}
                >
                  {a === "pause"
                    ? "Pause"
                    : a === "resume"
                      ? "Resume"
                      : "Cancel"}
                </Button>
              ))}
            </div>
          </section>
        )}
        {view.state === "loading" && (
          <p className="q-scan-quiet" aria-busy="true">
            Loading the run
          </p>
        )}
        {view.state === "error" && (
          <ErrorState
            error={view.error}
            retry={() => {
              scan.open(view.runId);
            }}
          />
        )}
        {shown !== null && (
          <div className="q-scan-result">
            <p className="q-scan-banner">
              Run on {runTime(shown.run.created_at)}; values are as of then.
            </p>
            <p className="q-scan-quiet">
              {describeConfig(shown.run.config, feats, lists)}
            </p>
            {shown.hits.length === 0 ? (
              <EmptyState title="Nothing matched">
                {shown.run.matched} of {shown.run.scanned} instruments met every
                condition. Loosen a threshold or try another timeframe.
              </EmptyState>
            ) : (
              <>
                <p>
                  {shown.run.matched} of {shown.run.scanned} instruments matched
                  {shown.hits.length < shown.run.matched &&
                    `; showing ${String(shown.hits.length)}`}
                  .
                </p>
                <ResultsTable
                  config={shown.run.config}
                  hits={shown.hits}
                  features={feats}
                  onOpen={(h) => {
                    openAsset({
                      instrumentId: h.instrument_id,
                      tf: shown.run.config.tf,
                    });
                  }}
                />
              </>
            )}
            {shown.skipped.length > 0 && (
              <details>
                <summary>{shown.skipped.length} skipped</summary>
                <ul>
                  {shown.skipped.map((s) => (
                    <li key={s.instrument_id}>
                      {s.symbol}: {s.reason}
                    </li>
                  ))}
                </ul>
              </details>
            )}
            {shown.notes.map((n) => (
              <p key={n} className="q-scan-quiet">
                {n}
              </p>
            ))}
          </div>
        )}
      </div>
    </section>
  );
}
