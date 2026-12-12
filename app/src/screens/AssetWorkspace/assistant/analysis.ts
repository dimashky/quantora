import { useQuery, useQueryClient } from "@tanstack/react-query";

import type { Timeframe } from "../../../engine/bars";
import { api } from "../../../engine/client";
import type { components } from "../../../engine/schema";
import { useEngineStatus } from "../../../state/engineStatus";
import type { Sessions } from "../data";
import type { Drawing } from "../drawings";

export type RetestSetup = components["schemas"]["RetestSetup"];
export type AnalysisSnapshot = components["schemas"]["AnalysisSnapshot"];

export interface AnalysisScope {
  instrument_id: number;
  tf: Timeframe;
  source: string;
  sessions: Sessions;
}

export function analysisScope(
  instrumentId: number | undefined,
  tf: Timeframe,
  source: string | undefined,
  sessions: Sessions,
): AnalysisScope | null {
  return instrumentId === undefined || source === undefined
    ? null
    : { instrument_id: instrumentId, tf, source, sessions };
}

function queryKey(scope: AnalysisScope | null) {
  return ["assistant", "analysis", scope] as const;
}

export function useChartAnalysis(scope: AnalysisScope | null) {
  const ready = useEngineStatus((s) => s.status.kind === "ready");
  return useQuery({
    queryKey: queryKey(scope),
    enabled: ready && scope !== null,
    queryFn: ({ signal }) =>
      scope === null
        ? Promise.resolve(null)
        : api("get", "/assistant/analysis", { query: scope, signal }),
  });
}

export function useAnalysisActions() {
  const client = useQueryClient();
  return {
    async apply(scope: AnalysisScope, draftId: string) {
      const key = queryKey(scope);
      try {
        const result = await api("post", "/assistant/analysis/apply", {
          body: { draft_id: draftId },
        });
        await client.cancelQueries({ queryKey: key, exact: true });
        client.setQueryData(key, result);
      } catch (error) {
        await client.invalidateQueries({ queryKey: key, exact: true });
        throw error;
      }
    },
    async undo(scope: AnalysisScope, revision: number) {
      const result = await api("post", "/assistant/analysis/undo", {
        body: { ...scope, revision },
      });
      await client.cancelQueries({ queryKey: queryKey(scope), exact: true });
      client.setQueryData(queryKey(scope), result);
    },
  };
}

export function analysisDrawings(
  snapshot: AnalysisSnapshot | null | undefined,
  instrumentId: number | undefined,
  tf: Timeframe,
  visibleThrough: number | undefined,
  selectedSetup?: RetestSetup,
): Drawing[] {
  const drawings = snapshot?.drawings ?? [];
  if (
    !selectedSetup ||
    instrumentId === undefined ||
    visibleThrough === undefined
  )
    return drawings;
  const setup = selectedSetup;
  const line = (label: string, price: number, color: string): Drawing => ({
    id: `analysis-${label}`,
    instrument_id: instrumentId,
    tf,
    created_by: "ai",
    evidence_ids: setup.evidence_ids,
    label,
    color,
    shape: "hline",
    points: [{ ts: visibleThrough, price }],
  });
  return [
    ...drawings,
    line("Entry reference", setup.entry, "blue"),
    line("Take-profit reference", setup.take_profit, "green"),
    line("Invalidation", setup.invalidation, "red"),
  ];
}
