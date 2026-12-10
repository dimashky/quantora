/**
 * Forecast Lab: one request per model, drawn as a band or as quantile levels,
 * and one walk against recorded closes.
 */

import "./lab.css";

import { useQueries, useQuery, useQueryClient } from "@tanstack/react-query";
import { useMemo, useState } from "react";

import { ActivityMark, LoadingStatus } from "../../shared/Activity";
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
import { useSystem } from "../../state/system";
import { useUi } from "../../state/ui";
import { COPY } from "../forecastCopy";
import { BASELINES, type CapModel } from "../labDefaults";
import { TERMINAL_STATES } from "../Data/data";
import { displayPoints, summaryLines } from "../summaryLines";
import { LabChart, type LabSeries } from "./LabChart";
import { LabForm } from "./LabForm";
import { RunProgress } from "./RunProgress";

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

function distributionLabel(value: string): string {
  if (value === "quantiles") return COPY.quantileLevels;
  if (value === "sample_paths") return COPY.samplePaths;
  return value;
}

function displayName(id: string, models: readonly CapModel[]): string {
  return (
    models.find((model) => model.id === id)?.name ??
    BASELINES.find((model) => model.id === id)?.name ??
    id
  );
}

function stillRunning(state: TaskRecord["state"] | undefined): boolean {
  return state === undefined || !TERMINAL_STATES.has(state);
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
  const [confirmClear, setConfirmClear] = useState(false);
  const [clearing, setClearing] = useState(false);
  const [busy, setBusy] = useState(false);
  const [kind, setKind] = useState<"run" | "compare" | null>(null);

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
    setKind("run");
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
    setKind("compare");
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
    if (!confirmClear) {
      setConfirmClear(true);
      return;
    }
    setClearing(true);
    setError(null);
    try {
      await api("post", "/forecasts/clear");
      setSlots([]);
      setConfirmClear(false);
      void qc.invalidateQueries({ queryKey: queryKeys.forecasts() });
    } catch (err) {
      setError(err instanceof Error ? err : new Error(COPY.clearing));
    } finally {
      setClearing(false);
    }
  };

  const messages = useSystem((s) => s.taskMessages);
  const forecastPending =
    slots.length > 0 &&
    slots.some((_, index) => stillRunning(taskQueries[index]?.data?.state));
  const walkPending = evalTask !== null && stillRunning(evalQuery.data?.state);
  const inFlight = busy || forecastPending || walkPending;
  const pending =
    walkPending || (busy && kind === "compare")
      ? "compare"
      : forecastPending || (busy && kind === "run")
        ? "run"
        : null;
  const screenLoading = models.isLoading || instruments.isLoading;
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
        ) : screenLoading ? (
          <LoadingStatus
            className="q-lab-pad q-lab-note"
            label={COPY.loading}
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
            busy={inFlight}
            pending={pending}
            coveragePending={coverageFor.isFetching}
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
        {slots.some((_, index) => {
          const task = taskQueries[index]?.data;
          const runId = taskResultId(task, "run_id");
          return (
            runId === null || !details.some((detail) => detail.id === runId)
          );
        }) ? (
          <ul className="q-lab-runs">
            {slots.map((slot, index) => {
              const task = taskQueries[index]?.data;
              const runId = taskResultId(task, "run_id");
              if (
                runId !== null &&
                details.some((detail) => detail.id === runId)
              )
                return null;
              return (
                <li key={slot.taskId}>
                  <RunProgress
                    name={displayName(slot.modelId, catalog)}
                    task={task}
                    message={messages[slot.taskId]}
                  />
                </li>
              );
            })}
          </ul>
        ) : null}
        {series.length === 0 ? (
          <div
            className="q-lab-chart q-lab-chart-wait"
            data-active={inFlight || screenLoading || undefined}
          >
            <div className="q-lab-chart-wait-copy">
              {inFlight || screenLoading ? (
                <>
                  <svg
                    viewBox="0 0 192 54"
                    className="q-lab-chart-preview"
                    aria-hidden="true"
                  >
                    <path d="M2 42 23 34 42 38 63 27 79 29 96 23" />
                    <path
                      className="q-lab-chart-preview-fan"
                      d="M96 23 Q140 16 190 3 V50 Q144 33 96 23 Z"
                    />
                    <path
                      className="q-lab-chart-preview-line"
                      d="M96 23 Q145 20 190 18"
                    />
                  </svg>
                  <p className="q-lab-note q-activity-line" role="status">
                    <ActivityMark />
                    {inFlight ? COPY.drawingWhenReady : COPY.loading}
                  </p>
                </>
              ) : (
                <p className="q-lab-note">{COPY.labEmpty}</p>
              )}
            </div>
          </div>
        ) : (
          <LabChart series={series} />
        )}
        {details.length > 1 ||
        quantile ||
        estimate ||
        details.some((detail) =>
          detail.outcomes.some((point) => point.pending),
        ) ||
        details.some(
          (detail) => stringList(detail.evidence, "caveats").length > 0,
        ) ? (
          <div className="q-lab-notes">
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
          </div>
        ) : null}
        {evalTask !== null && evaluation.data === undefined ? (
          <RunProgress
            name={COPY.compare}
            task={evalQuery.data}
            message={messages[evalTask]}
          />
        ) : null}
        {evaluation.data ? (
          <WalkReadout
            metrics={evaluation.data.metrics}
            smallSample={evaluation.data.small_sample}
            origins={evaluation.data.origin_index}
            status={evaluation.data.status}
          />
        ) : null}
        <div className="q-lab-history-head">
          <h2 className="q-lab-heading">{COPY.history}</h2>
          {(history.data ?? []).length > 0 ? (
            <Button
              type="button"
              variant={confirmClear ? "destructive" : "quiet"}
              aria-busy={clearing}
              disabled={clearing}
              onClick={() => {
                void clearHistory();
              }}
            >
              {clearing
                ? COPY.clearing
                : confirmClear
                  ? COPY.clearConfirm
                  : COPY.clearAsk}
            </Button>
          ) : null}
        </div>
        {confirmClear ? <p className="q-lab-note">{COPY.clearNote}</p> : null}
        {history.isLoading ? (
          <LoadingStatus className="q-lab-note" label={COPY.loading} />
        ) : (history.data ?? []).length === 0 ? (
          <p className="q-lab-note">{COPY.noForecasts}</p>
        ) : (
          <ul className="q-lab-history">
            {(history.data ?? []).map((row) => (
              <li key={row.id} className="q-lab-history-row">
                <span className="q-lab-history-name">{row.model_name}</span>
                <span className="q-lab-note">
                  {row.tf}. {distributionLabel(row.distribution)}
                </span>
              </li>
            ))}
          </ul>
        )}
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
      <dl className="q-lab-facts">
        <div className="q-lab-fact">
          <dt>mae</dt>
          <dd>{mae === null ? "—" : mae.toFixed(4)}</dd>
        </div>
        <div className="q-lab-fact">
          <dt>rmse</dt>
          <dd>{rmse === null ? "—" : rmse.toFixed(4)}</dd>
        </div>
        <div className="q-lab-fact">
          <dt>coverage</dt>
          <dd>{coverage === null ? "—" : coverage.toFixed(2)}</dd>
        </div>
      </dl>
      {low !== null && high !== null ? (
        <p className="q-lab-note">
          {COPY.outerLevels} {low} and {high}.
        </p>
      ) : null}
    </section>
  );
}
