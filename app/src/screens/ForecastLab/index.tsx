/**
 * Forecast Lab: one request per model, drawn as a band or as quantile levels,
 * and one walk against recorded closes.
 */

import "./lab.css";

import { useQueries, useQuery, useQueryClient } from "@tanstack/react-query";
import { useMemo, useState } from "react";

import { Button } from "../../design/primitives";
import { fetchBars, type Timeframe } from "../../engine/bars";
import { api } from "../../engine/client";
import { queryKeys } from "../../engine/queries";
import type { components } from "../../engine/schema";
import { useInstruments } from "../../shared/instruments";
import { useSettings } from "../../shared/settings";
import { ErrorState } from "../../shared/states";
import { zoneFor } from "../../shared/time";
import { ensureInstrument } from "../../shared/symbols";
import { useEngineStatus } from "../../state/engineStatus";
import { useUi } from "../../state/ui";
import { COPY } from "../forecastCopy";
import { type CapModel } from "../labDefaults";
import { displayPoints, summaryLines } from "../summaryLines";
import { LabChart, type LabSeries } from "./LabChart";
import { LabForm } from "./LabForm";

type ForecastRequest = components["schemas"]["ForecastRequest"];
type ForecastDetail = components["schemas"]["ForecastDetail"];
type TaskRecord = components["schemas"]["TaskRecord"];
type ModelStatus = components["schemas"]["ModelStatusBody"];

function taskResultId(
  task: TaskRecord | undefined,
  key: "run_id" | "evaluation_id",
): string | null {
  const value = task?.result?.[key];
  return typeof value === "string" ? value : null;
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

function stringList(evidence: Record<string, unknown>, key: string): string[] {
  const value = evidence[key];
  if (!Array.isArray(value)) return [];
  return value.filter((item): item is string => typeof item === "string");
}

function metricNumber(
  metrics: Record<string, unknown> | null | undefined,
  key: string,
): number | null {
  const value = metrics?.[key];
  return typeof value === "number" ? value : null;
}

const TIMEFRAMES = new Set<string>([
  "1m",
  "5m",
  "15m",
  "30m",
  "1h",
  "4h",
  "1D",
  "1W",
  "1M",
]);

function isTimeframe(value: string): value is Timeframe {
  return TIMEFRAMES.has(value);
}

function sessionMode(value: unknown): "all" | "regular" {
  return value === "all" ? "all" : "regular";
}

function asModel(model: ModelStatus): CapModel {
  return {
    id: model.id,
    name: model.name,
    max_context: model.max_context,
    max_horizon: model.max_horizon,
    uses_volume: model.uses_volume,
    outputs: model.outputs,
  };
}

export function ForecastLab() {
  const ready = useEngineStatus((s) => s.status.kind === "ready");
  const qc = useQueryClient();
  const instruments = useInstruments();
  const settings = useSettings();
  const assetInstrumentId = useUi((s) => s.assetInstrumentId);
  const assetTf = useUi((s) => s.assetTf);
  const assetSource = useUi((s) => s.assetSource);
  const models = useQuery({
    queryKey: queryKeys.models(),
    queryFn: ({ signal }) => api("get", "/models", { signal }),
    enabled: ready,
  });
  const status = useQuery({
    queryKey: queryKeys.systemStatus(),
    queryFn: ({ signal }) => api("get", "/system/status", { signal }),
    enabled: ready,
  });
  const [pickedId, setPickedId] = useState<number | null>(assetInstrumentId);
  const coverageFor = useQuery({
    queryKey: queryKeys.coverage(pickedId ?? -1),
    queryFn: ({ signal }) =>
      api("get", "/instruments/{instrument_id}/coverage", {
        path: { instrument_id: pickedId ?? 0 },
        signal,
      }),
    enabled: ready && pickedId !== null,
  });
  const history = useQuery({
    queryKey: queryKeys.forecasts(),
    queryFn: ({ signal }) => api("get", "/forecasts", { signal }),
    enabled: ready,
  });

  const [slots, setSlots] = useState<{ modelId: string; taskId: string }[]>([]);
  const [evalTask, setEvalTask] = useState<string | null>(null);
  const [error, setError] = useState<Error | null>(null);
  const [clearing, setClearing] = useState(false);
  const [busy, setBusy] = useState(false);

  const taskQueries = useQueries({
    queries: slots.map((slot) => ({
      queryKey: queryKeys.tasks.detail(slot.taskId),
      queryFn: ({ signal }: { signal: AbortSignal }) =>
        api("get", "/tasks/{task_id}", {
          path: { task_id: slot.taskId },
          signal,
        }),
      enabled: ready,
    })),
  });
  const forecastIds = taskQueries.map((query) =>
    taskResultId(query.data, "run_id"),
  );
  const detailQueries = useQueries({
    queries: forecastIds.map((id) => ({
      queryKey: queryKeys.forecast(id ?? ""),
      queryFn: ({ signal }: { signal: AbortSignal }) =>
        api("get", "/forecasts/{forecast_id}", {
          path: { forecast_id: id ?? "" },
          signal,
        }),
      enabled: ready && id !== null,
    })),
  });
  const details = detailQueries
    .map((query) => query.data)
    .filter((detail): detail is ForecastDetail => detail !== undefined);

  const evalQuery = useQuery({
    queryKey: queryKeys.tasks.detail(evalTask ?? ""),
    queryFn: ({ signal }) =>
      api("get", "/tasks/{task_id}", {
        path: { task_id: evalTask ?? "" },
        signal,
      }),
    enabled: ready && evalTask !== null,
  });
  const evaluationId = taskResultId(evalQuery.data, "evaluation_id");
  const evaluation = useQuery({
    queryKey: queryKeys.evaluation(evaluationId ?? ""),
    queryFn: ({ signal }) =>
      api("get", "/evaluations/{evaluation_id}", {
        path: { evaluation_id: evaluationId ?? "" },
        signal,
      }),
    enabled: ready && evaluationId !== null,
  });

  const first = details[0];
  const contextInstrument = instruments.data?.find(
    (item) => item.id === first?.instrument_id,
  );
  const contextStart = first?.evidence.first_bar_ts;
  const contextEnd = first?.evidence.last_bar_ts;
  const contextArgs =
    first !== undefined &&
    contextInstrument !== undefined &&
    first.source != null &&
    typeof contextStart === "number" &&
    typeof contextEnd === "number" &&
    isTimeframe(first.tf)
      ? {
          instrumentId: first.instrument_id,
          tf: first.tf,
          source: first.source,
          sessions: sessionMode(first.evidence.sessions),
          limit:
            typeof first.evidence.context_bars === "number"
              ? first.evidence.context_bars
              : 512,
          start: contextStart,
          end: contextEnd,
          display: {
            tz: settings.data?.display_tz ?? "exchange",
            assetClass: contextInstrument.asset_class,
            instrumentTz: contextInstrument.tz,
          },
        }
      : null;
  const contextPage = useQuery({
    queryKey: [
      "forecast-context",
      first?.id ?? "",
      settings.data?.display_tz ?? "exchange",
    ],
    queryFn: ({ signal }) => {
      if (contextArgs === null) return Promise.reject(new Error("context"));
      return fetchBars(
        {
          instrumentId: contextArgs.instrumentId,
          tf: contextArgs.tf,
          source: contextArgs.source,
          adjust: "split",
          sessions: contextArgs.sessions,
          limit: contextArgs.limit,
          start: contextArgs.start,
          end: contextArgs.end,
          signal,
        },
        contextArgs.display,
      );
    },
    enabled: ready && contextArgs !== null,
  });
  const contextLine = useMemo(() => {
    const page = contextPage.data;
    if (!page) return null;
    const points = [];
    for (let i = 0; i < page.ts.length; i++) {
      const value = page.close[i];
      if (value === undefined) continue;
      points.push({ time: (page.tsDisplay[i] ?? 0) / 1000, value });
    }
    return { label: COPY.contextClose, role: "context" as const, points };
  }, [contextPage.data]);

  const series = useMemo(() => {
    const out: LabSeries[] = [];
    if (contextLine) out.push(contextLine);
    const instrument = instruments.data?.find(
      (item) => item.id === first?.instrument_id,
    );
    const zone =
      first === undefined || instrument === undefined
        ? "UTC"
        : zoneFor(
            settings.data?.display_tz ?? "exchange",
            instrument.asset_class,
            instrument.tz,
            first.tf,
          );
    for (const detail of details) {
      const lines = summaryLines({
        distribution: detail.distribution,
        channels: detail.channels,
        values: detail.values,
        quantileLevels: numberList(detail.evidence, "quantile_levels"),
      });
      const seed = contextLine?.points.at(-1)?.time;
      for (const line of lines) {
        out.push({
          label: `${detail.model_name} ${line.label}`,
          role: line.role,
          points: displayPoints(
            detail.ts_future,
            line.values,
            zone,
            seed === undefined ? undefined : seed * 1000,
          ),
        });
      }
      const recorded = detail.outcomes.flatMap((point) =>
        point.pending || point.close === null
          ? []
          : [{ time: point.ts, value: point.close }],
      );
      if (recorded.length > 0) {
        out.push({
          label: `${detail.model_name} ${COPY.recordedClose}`,
          role: "recorded",
          points: displayPoints(
            recorded.map((point) => point.time),
            recorded.map((point) => point.value),
            zone,
            seed === undefined ? undefined : seed * 1000,
          ),
        });
      }
    }
    return out;
  }, [
    contextLine,
    details,
    first,
    instruments.data,
    settings.data?.display_tz,
  ]);

  const postAll = async (bodies: ForecastRequest[]) => {
    setBusy(true);
    setError(null);
    try {
      const next: { modelId: string; taskId: string }[] = [];
      for (const body of bodies) {
        const accepted = await api("post", "/forecasts", { body });
        next.push({ modelId: body.model_id, taskId: accepted.task_id });
      }
      setSlots(next);
      void qc.invalidateQueries({ queryKey: queryKeys.forecasts() });
    } catch (err) {
      setError(err instanceof Error ? err : new Error(COPY.loading));
    } finally {
      setBusy(false);
    }
  };

  const compare = async (body: ForecastRequest) => {
    setBusy(true);
    setError(null);
    try {
      const accepted = await api("post", "/evaluations", { body });
      setEvalTask(accepted.task_id);
    } catch (err) {
      setError(err instanceof Error ? err : new Error(COPY.loading));
    } finally {
      setBusy(false);
    }
  };

  const clearHistory = async () => {
    if (!clearing) {
      setClearing(true);
      return;
    }
    await api("post", "/forecasts/clear");
    setClearing(false);
    setSlots([]);
    void qc.invalidateQueries({ queryKey: queryKeys.forecasts() });
  };

  const catalog = (models.data?.models ?? []).map(asModel);
  const quantile = details.some(
    (detail) => detail.distribution === "quantiles",
  );
  const estimate = details.some(
    (detail) => detail.evidence.kind === "statistical_estimate",
  );
  const loadError = instruments.error ?? models.error ?? status.error;

  return (
    <section className="q-lab" aria-label="Forecast Lab">
      <aside className="q-lab-side">
        {loadError ? (
          <ErrorState
            error={loadError}
            retry={() => {
              void instruments.refetch();
              void models.refetch();
            }}
          />
        ) : (
          <LabForm
            instruments={instruments.data ?? []}
            coverage={coverageFor.data ?? []}
            models={catalog}
            profile={status.data?.profile.name}
            initialInstrumentId={assetInstrumentId}
            initialTf={assetTf}
            initialSource={assetSource}
            busy={busy}
            onInstrument={setPickedId}
            onPickSymbol={async (hit) => {
              const id = await ensureInstrument(hit);
              void qc.invalidateQueries({
                queryKey: queryKeys.instruments.all(),
              });
              return id;
            }}
            onRun={(bodies) => {
              const id = bodies[0]?.instrument_id;
              if (id !== undefined) setPickedId(id);
              void postAll(bodies);
            }}
            onCompare={(body) => {
              setPickedId(body.instrument_id);
              void compare(body);
            }}
          />
        )}
      </aside>
      <div className="q-lab-main">
        {error ? (
          <ErrorState
            error={error}
            retry={() => {
              setError(null);
            }}
          />
        ) : null}
        {slots.map((slot, index) => {
          const task = taskQueries[index]?.data;
          return (
            <p key={slot.taskId} className="q-lab-note">
              {slot.modelId}: {task?.state ?? COPY.loading}
              {task?.error ? ` — ${task.error.message}` : ""}
            </p>
          );
        })}
        {details.length > 1 ? (
          <p className="q-lab-note">{COPY.agreement}</p>
        ) : null}
        {quantile ? (
          <p className="q-lab-note">
            {COPY.quantileChart} {COPY.quantileNote} {COPY.noCandles}
          </p>
        ) : null}
        {estimate ? <p className="q-lab-note">{COPY.statistical}</p> : null}
        {details.flatMap((detail) =>
          stringList(detail.evidence, "caveats").map((line) => (
            <p key={`${detail.id}:${line}`} className="q-lab-note">
              {line}
            </p>
          )),
        )}
        {details.some((detail) =>
          detail.outcomes.some((point) => point.pending),
        ) ? (
          <p className="q-lab-note">{COPY.pendingBlank}</p>
        ) : null}
        <LabChart series={series} />
        {evaluation.data ? (
          <WalkReadout
            metrics={evaluation.data.metrics}
            smallSample={evaluation.data.small_sample}
            origins={evaluation.data.origin_index}
            status={evaluation.data.status}
          />
        ) : evalQuery.data ? (
          <p className="q-lab-note">
            {COPY.walks}: {evalQuery.data.state}
          </p>
        ) : null}
        <h2 className="q-lab-heading">{COPY.history}</h2>
        {(history.data ?? []).length === 0 ? (
          <p className="q-lab-note">{COPY.noForecasts}</p>
        ) : (
          <ul className="q-lab-history">
            {(history.data ?? []).map((row) => (
              <li key={row.id}>
                {row.model_name} · {row.tf} · {row.distribution}
              </li>
            ))}
          </ul>
        )}
        <p className="q-lab-note">{clearing ? COPY.clearNote : null}</p>
        <Button
          type="button"
          variant={clearing ? "destructive" : "quiet"}
          onClick={() => {
            void clearHistory();
          }}
        >
          {clearing ? COPY.clearConfirm : COPY.clearAsk}
        </Button>
      </div>
    </section>
  );
}

function WalkReadout({
  metrics,
  smallSample,
  origins,
  status,
}: {
  metrics: Record<string, unknown> | null;
  smallSample: boolean;
  origins: number;
  status: string;
}) {
  const mae = metricNumber(metrics, "mae");
  const rmse = metricNumber(metrics, "rmse");
  const coverage = metricNumber(metrics, "interval_coverage");
  const low = metricNumber(metrics, "interval_low");
  const high = metricNumber(metrics, "interval_high");
  return (
    <section className="q-lab-walk" aria-label={COPY.walks}>
      <h2 className="q-lab-heading">{COPY.walks}</h2>
      <p className="q-lab-note">
        {status}. Origins {origins}.
      </p>
      <p className="q-lab-note">{COPY.uncalibrated}</p>
      {smallSample ? <p className="q-lab-note">{COPY.smallSample}</p> : null}
      <p className="q-lab-note">
        mae {mae === null ? "—" : mae.toFixed(4)}. rmse{" "}
        {rmse === null ? "—" : rmse.toFixed(4)}. coverage{" "}
        {coverage === null ? "—" : coverage.toFixed(2)}.
      </p>
      {low !== null && high !== null ? (
        <p className="q-lab-note">
          {COPY.outerLevels} {low} and {high}.
        </p>
      ) : null}
    </section>
  );
}
