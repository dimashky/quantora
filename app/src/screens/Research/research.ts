/** Engine access for Research: runs, sessions, and the AI status. */

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { api } from "../../engine/client";
import type { EngineApiError } from "../../engine/errors";
import type { components } from "../../engine/schema";
import { useEngineStatus } from "../../state/engineStatus";

export type Started = components["schemas"]["ResearchStarted"];
export type LlmStatus = components["schemas"]["LlmStatus"];

export interface Claim {
  text: string;
  kind: "fact" | "interpretation";
  evidence_ids: string[];
}
export interface Section {
  key: string;
  title: string;
  claims: Claim[];
  note: string;
}
export interface Concern {
  code: string;
  severity: "info" | "warn" | "high";
  text: string;
  evidence_ids: string[];
}
export interface Report {
  version: string;
  mode: "ai" | "local";
  banner: string;
  as_of_ms: number;
  sections: Section[];
  skipped: string[];
  concerns: Concern[];
}
export interface Evidence {
  id: string;
  kind: string;
  tool: string;
  as_of_ms: number;
  dataset: {
    instrument_id?: number;
    tf?: string;
    source?: string;
    symbol?: string;
  };
  quality_flags: string[];
  summary: Record<string, unknown>;
}

const TERMINAL = new Set(["completed", "failed", "cancelled", "interrupted"]);

export const researchKeys = {
  sessions: (q: string) => ["research", "sessions", q] as const,
  session: (id: string) => ["research", "session", id] as const,
  run: (id: string) => ["research", "run", id] as const,
  llm: () => ["llm", "status"] as const,
  usage: (period: string) => ["llm", "usage", period] as const,
};

function useReady() {
  return useEngineStatus((s) => s.status.kind === "ready");
}

export function useLlmStatus() {
  const ready = useReady();
  return useQuery({
    queryKey: researchKeys.llm(),
    queryFn: ({ signal }) => api("get", "/llm/status", { signal }),
    enabled: ready,
  });
}

export function useSessions(q: string) {
  const ready = useReady();
  return useQuery({
    queryKey: researchKeys.sessions(q),
    queryFn: ({ signal }) =>
      api("get", "/research/sessions", {
        query: q === "" ? {} : { q },
        signal,
      }),
    enabled: ready,
  });
}

export function useSession(id: string | null) {
  const ready = useReady();
  return useQuery({
    queryKey: researchKeys.session(id ?? ""),
    queryFn: ({ signal }) =>
      api("get", "/research/sessions/{session_id}", {
        path: { session_id: id ?? "" },
        signal,
      }),
    enabled: ready && id !== null,
  });
}

/** A run, re-read every second until it ends. */
export function useRun(id: string | null) {
  const ready = useReady();
  return useQuery({
    queryKey: researchKeys.run(id ?? ""),
    queryFn: ({ signal }) =>
      api("get", "/research/runs/{run_id}", {
        path: { run_id: id ?? "" },
        signal,
      }),
    enabled: ready && id !== null,
    refetchInterval: (query) => {
      const data = query.state.data;
      const status = data?.run.status;
      if (typeof status === "string" && TERMINAL.has(status)) return false;
      if (status === "running" && data?.task_id === null) return false;
      return 1000;
    },
  });
}

export function useTaskResult(taskId: string | null | undefined) {
  const ready = useReady();
  return useQuery({
    queryKey: ["research", "task", taskId ?? ""],
    queryFn: ({ signal }) =>
      api("get", "/tasks/{task_id}", {
        path: { task_id: taskId ?? "" },
        signal,
      }),
    enabled: ready && Boolean(taskId),
    refetchInterval: (query) => {
      const state = query.state.data?.state;
      return typeof state === "string" && TERMINAL.has(state) ? false : 1000;
    },
  });
}

export function useCancelRun() {
  const qc = useQueryClient();
  return useMutation<unknown, EngineApiError, string>({
    mutationFn: (taskId) =>
      api("post", "/tasks/{task_id}/cancel", { path: { task_id: taskId } }),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["research"] }),
  });
}

export function useAsk() {
  const qc = useQueryClient();
  return useMutation<
    Started,
    EngineApiError,
    { question: string; session_id?: string | null }
  >({
    mutationFn: (body) => api("post", "/research", { body }),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["research"] }),
  });
}

export function useConfirm() {
  const qc = useQueryClient();
  return useMutation<unknown, EngineApiError, string>({
    mutationFn: (runId) =>
      api("post", "/research/runs/{run_id}/confirm", {
        path: { run_id: runId },
      }),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["research"] }),
  });
}

export function useClearHistory() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: () => api("post", "/research/clear"),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["research"] }),
  });
}
