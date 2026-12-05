/**
 * What the UI knows about the engine: the shell's lifecycle state (`engine://state`),
 * whether the event stream is open, and `fatal` when the engine refused the app outright.
 * Nothing here holds the token.
 */

import { create } from "zustand";

export interface EngineErrorLine {
  code: string;
  message: string;
  hint: string | null;
}

export type EngineStatus =
  | { kind: "starting" }
  | { kind: "ready"; port: number }
  | { kind: "restarting"; attempt: number; inMs: number }
  | { kind: "failed"; error: EngineErrorLine | null }
  | { kind: "fatal"; message: string }
  | { kind: "stopped" };

/** The shell's states, as opposed to `fatal`, which the UI decides on its own. */
export type ShellStatus = Exclude<EngineStatus, { kind: "fatal" }>;

export type StreamState = "idle" | "connecting" | "open" | "closed";

interface EngineStatusState {
  status: EngineStatus;
  stream: StreamState;
  /** When the current socket opened (epoch ms), or null while none is open. */
  openedAt: number | null;
  applyShellState: (status: ShellStatus) => void;
  setFatal: (message: string) => void;
  setStream: (stream: StreamState) => void;
  reset: () => void;
}

export const useEngineStatus = create<EngineStatusState>()((set) => ({
  status: { kind: "starting" },
  stream: "idle",
  openedAt: null,
  applyShellState: (status) => {
    set((s) => {
      // A refusal stays on screen through a restart in progress; a new engine, a final
      // failure or the app stopping replaces it.
      const keepFatal =
        s.status.kind === "fatal" &&
        (status.kind === "starting" || status.kind === "restarting");
      return keepFatal ? {} : { status };
    });
  },
  setFatal: (message) => {
    set({ status: { kind: "fatal", message } });
  },
  setStream: (stream) => {
    set({ stream, openedAt: stream === "open" ? Date.now() : null });
  },
  reset: () => {
    set({ status: { kind: "starting" }, stream: "idle", openedAt: null });
  },
}));

/** Data on screen is live only while the engine is ready and its events are flowing. */
export function selectIsLive(s: {
  status: EngineStatus;
  stream: StreamState;
}): boolean {
  return s.status.kind === "ready" && s.stream === "open";
}

/**
 * Whether a query result fetched at `updatedAt` (its `dataUpdatedAt`) is live: only one
 * fetched since the current socket opened can be. Anything older may predate events that
 * were missed while no socket was open, or come from the previous engine.
 */
export function selectFetchedLive(updatedAt: number) {
  return (s: {
    status: EngineStatus;
    stream: StreamState;
    openedAt: number | null;
  }): boolean =>
    selectIsLive(s) && s.openedAt !== null && updatedAt >= s.openedAt;
}

/** Validate an `engine://state` payload (serde tag `state`, snake_case). */
export function parseShellState(raw: unknown): ShellStatus | null {
  if (typeof raw !== "object" || raw === null) return null;
  const v = raw as Record<string, unknown>;
  switch (v.state) {
    case "starting":
      return { kind: "starting" };
    case "stopped":
      return { kind: "stopped" };
    case "ready":
      return isCount(v.port) ? { kind: "ready", port: v.port } : null;
    case "restarting":
      return isCount(v.attempt) && isCount(v.in_ms)
        ? { kind: "restarting", attempt: v.attempt, inMs: v.in_ms }
        : null;
    case "failed": {
      if (v.error === null || v.error === undefined)
        return { kind: "failed", error: null };
      const error = parseErrorLine(v.error);
      return error ? { kind: "failed", error } : null;
    }
    default:
      return null;
  }
}

function isCount(value: unknown): value is number {
  return typeof value === "number" && Number.isInteger(value) && value >= 0;
}

function parseErrorLine(raw: unknown): EngineErrorLine | null {
  if (typeof raw !== "object" || raw === null) return null;
  const e = raw as Record<string, unknown>;
  if (typeof e.code !== "string") return null;
  return {
    code: e.code,
    message: typeof e.message === "string" ? e.message : "",
    hint: typeof e.hint === "string" ? e.hint : null,
  };
}
