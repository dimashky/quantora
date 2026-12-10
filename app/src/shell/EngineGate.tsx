/**
 * Shows the screen only while the engine can serve it.
 *
 * - starting: "Starting engine…", painted from the store's initial state on the first
 *   frame, with no data fetched.
 * - restarting (and the start that follows it): a banner over the last content, which
 *   stays mounted so nothing is lost; the data layer refetches everything after Ready.
 * - failed, fatal, stopped: what went wrong, in the engine's own words, with "Restart
 *   engine" and "Open logs".
 */

import { invoke } from "@tauri-apps/api/core";
import { type ReactNode, useState } from "react";

import { Button } from "../design/primitives";
import { ActivityMark } from "../shared/Activity";
import { type EngineStatus, useEngineStatus } from "../state/engineStatus";

/** The shell tries a start at most this many times (the first and four restarts). */
const MAX_TRIES = 5;

interface Seen {
  /** The engine has been ready since the last failure: there is content to keep. */
  wasReady: boolean;
  /** The restart in progress, until the next Ready or failure. */
  attempt: number | null;
}

function nextSeen(prev: Seen, status: EngineStatus): Seen {
  switch (status.kind) {
    case "ready":
      return { wasReady: true, attempt: null };
    case "restarting":
      return { wasReady: prev.wasReady, attempt: status.attempt };
    case "starting":
      return prev;
    default:
      return { wasReady: false, attempt: null };
  }
}

export function EngineGate({ children }: { children: ReactNode }) {
  const status = useEngineStatus((s) => s.status);
  const [seen, setSeen] = useState<Seen>(() =>
    nextSeen({ wasReady: false, attempt: null }, status),
  );
  const next = nextSeen(seen, status);
  if (next.wasReady !== seen.wasReady || next.attempt !== seen.attempt) {
    setSeen(next); // derived from the status history; React re-renders at once
  }

  const failed =
    status.kind === "failed" ||
    status.kind === "fatal" ||
    status.kind === "stopped";
  const restarting = !failed && next.attempt !== null;
  const showContent = status.kind === "ready" || (restarting && next.wasReady);

  return (
    <div className="q-gate">
      {showContent && (
        <div
          className="q-gate-content"
          aria-busy={restarting || undefined}
          inert={restarting}
        >
          {children}
        </div>
      )}
      {restarting && next.attempt !== null && (
        <RestartBanner attempt={next.attempt} />
      )}
      {!showContent && !failed && <StartingPanel />}
      {failed && <FailurePanel status={status} />}
    </div>
  );
}

function StartingPanel() {
  return (
    <div className="q-gate-boot">
      <div className="q-gate-starting" role="status">
        <ActivityMark large />
        <span>Starting engine…</span>
      </div>
    </div>
  );
}

function RestartBanner({ attempt }: { attempt: number }) {
  // Restart n is try n + 1 of the shell's five.
  const tryNumber = Math.min(attempt + 1, MAX_TRIES);
  return (
    <div className="q-gate-banner" role="alert">
      <ActivityMark />
      <span>
        Engine stopped — restarting (attempt {String(tryNumber)} of{" "}
        {String(MAX_TRIES)})
      </span>
    </div>
  );
}

interface Failure {
  message: string;
  hint: string | null;
  code: string | null;
}

function describeFailure(status: EngineStatus): Failure {
  if (status.kind === "failed" && status.error !== null) {
    return {
      message: status.error.message,
      hint: status.error.hint,
      code: status.error.code,
    };
  }
  if (status.kind === "failed") {
    return {
      message: "The engine could not start.",
      hint: "Open the logs to see what happened, then restart the engine.",
      code: null,
    };
  }
  if (status.kind === "fatal") {
    return {
      message: status.message,
      hint: "Restart the engine. If this keeps happening, open the logs.",
      code: null,
    };
  }
  return {
    message: "The engine has stopped.",
    hint: "Restart the engine to continue.",
    code: null,
  };
}

/**
 * The backup file a migration failure names in its hint: an absolute (or `~`) path that
 * ends in `.bak`. Paths may contain spaces ("Application Support").
 */
function backupPathFromHint(hint: string | null): string | null {
  if (hint === null) return null;
  const match = /(?:^|\s)((?:~\/|\/)[^\n]*?\.bak)(?=$|[\s.,;:)])/.exec(hint);
  return match?.[1] ?? null;
}

function FailurePanel({ status }: { status: EngineStatus }) {
  const { message, hint, code } = describeFailure(status);
  const backup =
    code === "store.migration_failed" ? backupPathFromHint(hint) : null;
  const [restarting, setRestarting] = useState(false);
  const [actionError, setActionError] = useState<string | null>(null);

  const run = async (command: "engine_restart" | "open_logs") => {
    setActionError(null);
    try {
      await invoke(command);
    } catch (err) {
      setActionError(
        typeof err === "string" && err !== ""
          ? err
          : command === "open_logs"
            ? "The logs folder could not be opened."
            : "The engine could not be restarted.",
      );
    }
  };

  return (
    <div className="q-gate-panel">
      <div className="q-gate-failure" role="alert">
        <h2 className="q-gate-title">{message}</h2>
        {hint !== null && hint !== "" && <p className="q-gate-hint">{hint}</p>}
        {backup !== null && (
          <p className="q-gate-detail">
            <span className="q-gate-detail-label">Backup</span>
            <span className="q-gate-raw" data-testid="backup-path">
              {backup}
            </span>
          </p>
        )}
        {code !== null && (
          <p className="q-gate-detail">
            <span className="q-gate-detail-label">Error code</span>
            <span className="q-gate-raw">{code}</span>
          </p>
        )}
        <div className="q-gate-actions">
          <Button
            disabled={restarting}
            onClick={() => {
              setRestarting(true);
              void run("engine_restart").finally(() => {
                setRestarting(false);
              });
            }}
          >
            Restart engine
          </Button>
          <Button
            variant="quiet"
            onClick={() => {
              void run("open_logs");
            }}
          >
            Open logs
          </Button>
        </div>
        {actionError !== null && (
          <p className="q-gate-action-error">{actionError}</p>
        )}
      </div>
    </div>
  );
}
