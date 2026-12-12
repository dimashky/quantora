/**
 * Scanner: ask which instruments currently show a condition, across a universe, on local
 * data only. Results are observations as of the run time; they describe the past.
 */

import "./scanner.css";

import { History, Pause, Play, ScanSearch, X } from "lucide-react";
import { useRef, useState } from "react";

import {
  ActivityMark,
  LoadingStatus,
  ProgressMeter,
} from "../../shared/Activity";
import { Button } from "../../design/primitives";
import { EmptyState, ErrorState } from "../../shared/states";
import { useInstruments } from "../../shared/instruments";
import { useUi } from "../../state/ui";
import { useWatchlists } from "../Watchlists/data";
import { taskActions } from "../SystemMonitor/data";
import { describeConfig } from "./describe";
import { ScanResults } from "./ScanResults";
import { RunsList } from "./RunsList";
import { ScanForm } from "./ScanForm";
import { useScan, type ScanOrigin, type ScanRunDetail } from "./useScan";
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

const ACTIONS = {
  pause: { label: "Pause", icon: Pause },
  resume: { label: "Resume", icon: Play },
  cancel: { label: "Cancel", icon: X },
};

export function Scanner() {
  const features = useScanFeatures();
  const runs = useScanRuns();
  const watchlists = useWatchlists();
  const instruments = useInstruments();
  const scan = useScan();
  const openAsset = useUi((s) => s.openAsset);
  const [setup, setSetup] = useState<{
    revision: number;
    config?: ScanRunDetail["run"]["config"];
  }>({ revision: 0 });
  const [setupMessage, setSetupMessage] = useState("");
  const workspace = useRef<HTMLElement>(null);

  const lists = watchlists.data ?? [];
  const feats = features.data ?? [];
  const view = scan.view;
  const shown = view.state === "ready" ? view.detail : null;
  const working = scan.starting || scan.active;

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
            <LoadingStatus
              className="q-scan-quiet"
              label="Loading the scanner"
            />
          )
        ) : (
          <ScanForm
            key={setup.revision}
            features={feats}
            watchlists={lists}
            instruments={instruments.data ?? []}
            initialConfig={setup.config}
            busy={working || scan.trackingError !== null}
            onRun={(body) => {
              setSetupMessage("");
              scan.start(body);
              workspace.current?.scrollIntoView({ block: "start" });
            }}
          />
        )}
        <div className="q-scan-history">
          <h2 className="q-scan-heading q-workspace-heading">
            <History size={16} aria-hidden="true" /> Recent runs
          </h2>
          {runs.data === undefined && runs.isError ? (
            <ErrorState
              error={runs.error}
              retry={() => {
                void runs.refetch();
              }}
            />
          ) : runs.data === undefined ? (
            <LoadingStatus
              className="q-scan-quiet"
              label="Loading recent runs"
            />
          ) : runs.data.length === 0 ? (
            <p className="q-scan-quiet">No scans yet.</p>
          ) : (
            <RunsList
              runs={runs.data}
              watchlists={lists}
              openId={
                view.state === "loading" ? view.runId : (shown?.run.id ?? null)
              }
              onOpen={(id) => {
                scan.open(id);
                workspace.current?.scrollIntoView({ block: "start" });
              }}
            />
          )}
        </div>
      </aside>
      <div className="q-scan-main">
        <header className="q-scan-workspace" ref={workspace}>
          <h2 className="q-scan-heading q-workspace-heading">Scan results</h2>
          <p className="q-scan-copy">{SCAN_COPY}</p>
        </header>
        <span role="status" className="q-scan-setup-status">
          {setupMessage}
        </span>
        {scan.startError !== null && <ErrorState error={scan.startError} />}
        {scan.trackingError !== null && (
          <ErrorState error={scan.trackingError} retry={scan.retryTracking} />
        )}
        {!scan.starting &&
          scan.task?.state === "failed" &&
          scan.task.error !== null && <ErrorState error={scan.task.error} />}
        {!scan.starting && scan.task?.state === "cancelled" && (
          <p className="q-scan-quiet" role="status">
            The scan was cancelled; nothing was saved.
          </p>
        )}
        {!scan.starting && scan.task?.state === "interrupted" && (
          <p className="q-scan-quiet" role="status">
            {INTERRUPTED}
          </p>
        )}
        {scan.starting && !scan.active && (
          <div className="q-scan-active">
            <LoadingStatus label="Starting scan…" />
            <ProgressMeter label="Starting scan" />
          </div>
        )}
        {scan.task !== undefined && scan.active && scan.config !== null && (
          <section className="q-scan-active" aria-label="Scan in progress">
            <div className="q-scan-progress-head">
              <p className="q-scan-figures q-activity-line" role="status">
                {scan.task.state !== "paused" && <ActivityMark />}
                {scan.task.state === "paused"
                  ? "Scan paused"
                  : scan.task.state === "queued"
                    ? "Scan queued"
                    : scan.task.state === "waiting_resources"
                      ? "Waiting for resources"
                      : (scan.progressText ?? "Analyzing instruments…")}
              </p>
              {scan.task.progress > 0 && (
                <span className="q-scan-figures">
                  {Math.round(scan.task.progress * 100)}%
                </span>
              )}
            </div>
            <p className="q-scan-quiet">
              {LEAD[scan.origin]}
              {describeConfig(scan.config, feats, lists)}.
            </p>
            <ProgressMeter
              label="Scan progress"
              fraction={scan.task.progress > 0 ? scan.task.progress : undefined}
              paused={scan.task.state === "paused"}
            />
            <div className="q-scan-row">
              {taskActions(scan.task.state).map((a) => (
                <Button
                  key={a}
                  size="compact"
                  icon={ACTIONS[a].icon}
                  disabled={scan.actionPending}
                  onClick={() => {
                    scan.act(a);
                  }}
                >
                  {ACTIONS[a].label}
                </Button>
              ))}
            </div>
            {scan.actionError !== null && (
              <ErrorState error={scan.actionError} />
            )}
          </section>
        )}
        {view.state === "loading" && (
          <div className="q-scan-result-loading">
            <LoadingStatus label="Loading the run" />
            <ProgressMeter label="Loading scan results" />
          </div>
        )}
        {view.state === "error" && (
          <ErrorState
            error={view.error}
            retry={() => {
              scan.open(view.runId);
            }}
          />
        )}
        {view.state === "idle" &&
          !working &&
          !scan.finished &&
          scan.startError === null &&
          scan.trackingError === null && (
            <div className="q-scan-empty">
              <ScanSearch size={27} aria-hidden="true" />
              <EmptyState title="Ready to scan">
                Choose a preset or add your own conditions, then run a scan. You
                can also open a recent run.
              </EmptyState>
            </div>
          )}
        {shown !== null && (
          <ScanResults
            key={shown.run.id}
            detail={shown}
            features={feats}
            watchlists={lists}
            onUseSettings={() => {
              setSetup((previous) => ({
                revision: previous.revision + 1,
                config: shown.run.config,
              }));
              setSetupMessage("Run settings loaded into Scan setup.");
            }}
            onOpen={(hit) => {
              openAsset({
                instrumentId: hit.instrument_id,
                tf: shown.run.config.tf,
              });
            }}
          />
        )}
      </div>
    </section>
  );
}
