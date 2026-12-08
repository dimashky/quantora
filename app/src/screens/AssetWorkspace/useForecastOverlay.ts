/** One stored forecast for the open dataset, drawn only while the overlay is on. */

import { useQuery } from "@tanstack/react-query";

import { api } from "../../engine/client";
import { queryKeys } from "../../engine/queries";
import type { components } from "../../engine/schema";
import { useEngineStatus } from "../../state/engineStatus";
import { COPY } from "../forecastCopy";
import { displayPoints, summaryLines } from "../summaryLines";

type ForecastDetail = components["schemas"]["ForecastDetail"];

export interface OverlayLine {
  label: string;
  role: "middle" | "low" | "high" | "recorded";
  points: { time: number; value: number }[];
}

function numberList(
  evidence: Record<string, unknown>,
  key: string,
): number[] | null {
  const value = evidence[key];
  if (!Array.isArray(value) || !value.every((item) => typeof item === "number"))
    return null;
  return value;
}

export function useForecastOverlay(args: {
  enabled: boolean;
  instrumentId: number | undefined;
  tf: string | undefined;
  source: string | undefined;
  zone: string;
  lastTs: number | undefined;
  lastDisplay: number | undefined;
  pickedId: string | null;
}): {
  matches: components["schemas"]["ForecastSummary"][];
  id: string | null;
  lines: OverlayLine[];
} {
  const ready = useEngineStatus((s) => s.status.kind === "ready");
  const list = useQuery({
    queryKey: queryKeys.forecasts(),
    queryFn: ({ signal }) => api("get", "/forecasts", { signal }),
    enabled: ready && args.enabled && args.instrumentId !== undefined,
  });
  const matches = (list.data ?? []).filter(
    (row) =>
      row.instrument_id === args.instrumentId &&
      row.tf === args.tf &&
      (row.source ?? "") === (args.source ?? ""),
  );
  const id =
    args.pickedId !== null && matches.some((row) => row.id === args.pickedId)
      ? args.pickedId
      : (matches[0]?.id ?? null);
  const detail = useQuery({
    queryKey: queryKeys.forecast(id ?? ""),
    queryFn: ({ signal }) =>
      api("get", "/forecasts/{forecast_id}", {
        path: { forecast_id: id ?? "" },
        signal,
      }),
    enabled: ready && args.enabled && id !== null,
  });
  return {
    matches,
    id,
    lines: linesFor(detail.data, args.zone, args.lastTs, args.lastDisplay),
  };
}

function linesFor(
  detail: ForecastDetail | undefined,
  zone: string,
  lastTs: number | undefined,
  lastDisplay: number | undefined,
): OverlayLine[] {
  if (!detail) return [];
  const summary = summaryLines({
    distribution: detail.distribution,
    channels: detail.channels,
    values: detail.values,
    quantileLevels: numberList(detail.evidence, "quantile_levels"),
  });
  const seed =
    lastTs !== undefined &&
    lastDisplay !== undefined &&
    detail.ts_future[0] !== undefined &&
    detail.ts_future[0] > lastTs
      ? lastDisplay
      : undefined;
  const out: OverlayLine[] = summary.map((line) => ({
    label: `${detail.model_name} ${line.label}`,
    role: line.role,
    points: displayPoints(detail.ts_future, line.values, zone, seed),
  }));
  const recordedTs: number[] = [];
  const recordedValues: number[] = [];
  for (const point of detail.outcomes) {
    if (point.pending || point.close === null) continue;
    recordedTs.push(point.ts);
    recordedValues.push(point.close);
  }
  if (recordedTs.length > 0) {
    out.push({
      label: `${detail.model_name} ${COPY.recordedClose}`,
      role: "recorded",
      points: displayPoints(recordedTs, recordedValues, zone, seed),
    });
  }
  return out;
}
