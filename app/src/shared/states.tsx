/**
 * The shared empty, error and offline-blocked states every screen uses.
 *
 * - An empty state names the next action.
 * - An error shows the engine's `message` and `hint` verbatim (never the code).
 * - An action refused by Offline mode (`network.blocked`, see `isOfflineBlocked` in
 *   `./offline`) says what blocked it and offers to switch to Sync mode.
 */

import { RefreshCw, Wifi } from "lucide-react";
import "./states.css";

import type { ReactNode } from "react";

import { Button } from "../design/primitives";
import type { EngineApiError, EngineUnavailable } from "../engine/errors";
import { useSwitchNetworkMode } from "./networkMode";

export interface StateAction {
  /** Sentence case, naming what happens ("Import a file"). */
  label: string;
  onClick: () => void;
  disabled?: boolean;
}

export interface EmptyStateProps {
  title: string;
  /** The next action: the primary button. */
  action?: StateAction;
  secondary?: StateAction;
  /** Supporting text under the title. */
  children?: ReactNode;
  /** An optional quiet illustration above the title. */
  art?: ReactNode;
}

export function EmptyState({
  title,
  action,
  secondary,
  children,
  art,
}: EmptyStateProps) {
  return (
    <div className="q-state q-state--empty">
      {art}
      <p className="q-state-title">{title}</p>
      {children !== undefined && <div className="q-state-body">{children}</div>}
      {(action !== undefined || secondary !== undefined) && (
        <div className="q-state-actions">
          {action !== undefined && (
            <ActionButton action={action} variant="primary" />
          )}
          {secondary !== undefined && (
            <ActionButton action={secondary} variant="default" />
          )}
        </div>
      )}
    </div>
  );
}

function ActionButton({
  action,
  variant = "default",
}: {
  action: StateAction;
  variant?: "default" | "primary";
}) {
  return (
    <Button
      variant={variant}
      disabled={action.disabled}
      onClick={action.onClick}
    >
      {action.label}
    </Button>
  );
}

/**
 * Anything with a plain-language `message` and optional `hint`: an `EngineApiError` (the
 * engine's own words) or `EngineUnavailable`.
 */
export type StateError =
  | EngineApiError
  | EngineUnavailable
  | { message: string; hint?: string | null };

export interface ErrorStateProps {
  error: StateError;
  /** When given, a "Try again" button calls it. */
  retry?: () => void;
}

export function ErrorState({ error, retry }: ErrorStateProps) {
  return (
    <div className="q-state q-state--failure">
      <ErrorLines error={error} />
      {retry !== undefined && (
        <div className="q-state-actions">
          <Button icon={RefreshCw} onClick={retry}>
            Try again
          </Button>
        </div>
      )}
    </div>
  );
}

function ErrorLines({ error }: { error: StateError }) {
  return (
    <div role="alert">
      <p className="q-state-message">{error.message}</p>
      {error.hint && <p className="q-state-hint">{error.hint}</p>}
    </div>
  );
}

export interface OfflineBlockedProps {
  error: EngineApiError;
  /** Called once the engine is in Sync mode, typically to retry the blocked action. */
  onSwitched?: () => void;
}

/**
 * The engine's own explanation of what Offline mode blocked, with "Switch to Sync mode".
 * Going to Sync starts no task by itself, so it asks for no confirmation.
 */
export function OfflineBlocked({ error, onSwitched }: OfflineBlockedProps) {
  const toSync = useSwitchNetworkMode();
  return (
    <div className="q-state q-state--failure">
      <ErrorLines error={error} />
      <div className="q-state-actions">
        <Button
          variant="primary"
          icon={Wifi}
          disabled={toSync.isPending}
          aria-busy={toSync.isPending}
          onClick={() => {
            toSync.mutate("sync", {
              onSuccess: () => {
                onSwitched?.();
              },
            });
          }}
        >
          Switch to Sync mode
        </Button>
      </div>
      {toSync.error !== null && (
        <div className="q-state-followup">
          <ErrorLines error={toSync.error} />
        </div>
      )}
    </div>
  );
}
