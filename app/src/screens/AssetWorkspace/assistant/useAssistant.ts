/** Engine access for the chart assistant: sessions, turns and saved drawings. */

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { api } from "../../../engine/client";
import type { EngineApiError } from "../../../engine/errors";
import type { components } from "../../../engine/schema";
import { useEngineStatus } from "../../../state/engineStatus";
import type { Drawing } from "../drawings";

export type AssistantMode = NonNullable<
  components["schemas"]["ChatIn"]["mode"]
>;
export type ViewState = components["schemas"]["ViewState"];
export type ChatOut = components["schemas"]["ChatOut"];
export type AssistantSession = components["schemas"]["AssistantSessionOut"];

const drawingsKey = (
  instrumentId: number | undefined,
  tf: string | undefined,
) => ["assistant", "drawings", instrumentId ?? 0, tf ?? ""] as const;

export function useDrawings(
  instrumentId: number | undefined,
  tf: string | undefined,
) {
  const ready = useEngineStatus((s) => s.status.kind === "ready");
  return useQuery({
    queryKey: drawingsKey(instrumentId, tf),
    queryFn: async ({ signal }) =>
      (await api("get", "/drawings", {
        query: { instrument_id: instrumentId ?? 0, ...(tf ? { tf } : {}) },
        signal,
      })) as unknown as Drawing[],
    enabled: ready && instrumentId !== undefined,
  });
}

export function useAssistantApi() {
  const qc = useQueryClient();
  const refresh = () =>
    qc.invalidateQueries({ queryKey: ["assistant", "drawings"] });
  const createSession = useMutation<
    AssistantSession,
    EngineApiError,
    ViewState
  >({
    mutationFn: (view) =>
      api("post", "/assistant/sessions", { body: { view } }),
  });
  const confirmSession = useMutation<unknown, EngineApiError, string>({
    mutationFn: (id) =>
      api("post", "/assistant/sessions/{session_id}/confirm", {
        path: { session_id: id },
      }),
  });
  const chat = useMutation<
    ChatOut,
    EngineApiError,
    {
      sessionId: string;
      question: string;
      view: ViewState;
      analyze: boolean;
      mode?: AssistantMode | undefined;
      resultId?: number | undefined;
      signal: AbortSignal;
    }
  >({
    mutationFn: ({
      sessionId,
      question,
      view,
      analyze,
      mode,
      resultId,
      signal,
    }) =>
      api("post", "/assistant/sessions/{session_id}/chat", {
        path: { session_id: sessionId },
        body: {
          question,
          view,
          analyze,
          ...(mode ? { mode } : {}),
          ...(resultId !== undefined ? { result_id: resultId } : {}),
        },
        signal,
      }),
    onSuccess: refresh,
  });
  const deleteDrawing = async (id: string) => {
    await api("delete", "/drawings/{drawing_id}", { path: { drawing_id: id } });
    await refresh();
  };
  const restoreDrawing = async (id: string) => {
    await api("post", "/drawings/{drawing_id}/restore", {
      path: { drawing_id: id },
    });
    await refresh();
  };
  return {
    createSession,
    confirmSession,
    chat,
    deleteDrawing,
    restoreDrawing,
    refresh,
  };
}
