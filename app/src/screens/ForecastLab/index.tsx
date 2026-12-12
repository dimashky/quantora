/**
 * Forecast Lab: one request per model, drawn as a band or as quantile levels,
 * and one walk against recorded closes.
 */

import "./lab.css";

import {
  type UseQueryResult,
  useQueries,
  useQuery,
  useQueryClient,
} from "@tanstack/react-query";
import { ChevronRight, History, Trash2 } from "lucide-react";
import { useEffect, useMemo, useState } from "react";

import { ActivityMark, LoadingStatus } from "../../shared/Activity";
import { Button } from "../../design/primitives";
import { fetchBars, type Timeframe } from "../../engine/bars";
import { api } from "../../engine/client";
import { queryKeys } from "../../engine/queries";
import type { components } from "../../engine/schema";
import { useInstruments } from "../../shared/instruments";
import { useSettings } from "../../shared/settings";
import { EmptyState, ErrorState } from "../../shared/states";
import { zoneFor } from "../../shared/time";
import { ensureInstrument } from "../../shared/symbols";
import { useEngineStatus } from "../../state/engineStatus";
import { useSystem } from "../../state/system";
import { useUi } from "../../state/ui";
import { COPY } from "../forecastCopy";
import { BASELINES, LAB_TIMEFRAMES, type CapModel } from "../labDefaults";
import { formatDateTime } from "../AssetWorkspace/format";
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

function isTimeframe(value: string): value is Timeframe {
  return (LAB_TIMEFRAMES as readonly string[]).includes(value);
}

function combineDetails(results: UseQueryResult<ForecastDetail>[]) {
  return results.map(({ data, error, refetch }) => ({ data, error, refetch }));
}

function sessionMode(value: unknown): "all" | "regular" {
  return value === "regular" ? "regular" : "all";
}

function distributionLabel(value: string): string {
  if (value === "point") return COPY.pointEstimate;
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

// A task request can finish with an older snapshot than the last socket event.
function taskPollInterval(query: {
  state: { data: TaskRecord | undefined };
}): number | false {
  return stillRunning(query.state.data?.state) ? 1000 : false;
}

function asModel(model: ModelStatus): CapModel {
  return {
    id: model.id,
    name: model.name,
    max_context: model.max_context,
    max_horizon: model.max_horizon,
    uses_volume: model.uses_volume,
    outputs: model.outputs,
    unavailable: !model.environment_ready
      ? COPY.environment
      : !model.installed
        ? COPY.states.not_installed
        : undefined,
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
  const [storedId, setStoredId] = useState<string | null>(null);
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
      refetchInterval: taskPollInterval,
    })),
  });
  const forecastIds = taskQueries.map((query) =>
    taskResultId(query.data, "run_id"),
  );
  const completedForecasts = forecastIds.filter((id) => id !== null).length;
  useEffect(() => {
    if (completedForecasts > 0) {
      void qc.invalidateQueries({
        queryKey: queryKeys.forecasts(),
        exact: true,
      });
    }
  }, [completedForecasts, qc]);
  const visibleIds =
    storedId === null
      ? [...new Set(forecastIds.filter((id): id is string => id !== null))]
      : [storedId];
  const detailQueries = useQueries({
    combine: combineDetails,
    queries: visibleIds.map((id) => ({
      queryKey: queryKeys.forecast(id),
      queryFn: ({ signal }: { signal: AbortSignal }) =>
        api("get", "/forecasts/{forecast_id}", {
          path: { forecast_id: id },
          signal,
        }),
      enabled: ready,
    })),
  });
  const details = useMemo(
    () =>
      detailQueries.flatMap((query, colorIndex) =>
        query.data === undefined ? [] : [{ detail: query.data, colorIndex }],
      ),
    [detailQueries],
  );

  const evalQuery = useQuery({
    queryKey: queryKeys.tasks.detail(evalTask ?? ""),
    queryFn: ({ signal }) =>
      api("get", "/tasks/{task_id}", {
        path: { task_id: evalTask ?? "" },
        signal,
      }),
    enabled: ready && evalTask !== null,
    refetchInterval: taskPollInterval,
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

  const evaluationError = evalQuery.error ?? evaluation.error;

  const first = details[0]?.detail;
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
          sessions: sessionMode(
            first.evidence.sessions ?? first.request.sessions,
          ),
          adjust:
            first.evidence.adjust === "raw" ||
            (first.evidence.adjust === undefined &&
              first.request.adjust === "raw")
              ? ("raw" as const)
              : ("split" as const),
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
          adjust: contextArgs.adjust,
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
    for (const { detail, colorIndex } of details) {
      const lines = summaryLines({
        distribution: detail.distribution,
        channels: detail.channels,
        values: detail.values,
        quantileLevels: numberList(detail.evidence, "quantile_levels"),
      });
      const seed = contextLine?.points.at(-1)?.time;
      for (const line of lines) {
        if (detail.distribution === "point" && line.role !== "middle") continue;
        out.push({
          label: `${detail.model_name} ${detail.distribution === "point" ? COPY.pointEstimate : line.label}`,
          role: line.role,
          colorIndex,
          points: displayPoints(
            detail.ts_future,
            line.values,
            zone,
            seed === undefined ? undefined : seed * 1000,
          ),
        });
      }
      // Align every outcome with the same shifted timeline used for the projection.
      const closes = new Map(
        detail.outcomes.flatMap((point) =>
          point.pending || point.close === null
            ? []
            : [[point.ts, point.close] as const],
        ),
      );
      if (closes.size > 0 && !out.some((item) => item.role === "recorded")) {
        out.push({
          label: COPY.recordedClose,
          role: "recorded",
          points: displayPoints(
            detail.ts_future,
            detail.ts_future.map((ts) => closes.get(ts) ?? Number.NaN),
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
    const next: { modelId: string; taskId: string }[] = [];
    try {
      for (const body of bodies) {
        const accepted = await api("post", "/forecasts", { body });
        next.push({ modelId: body.model_id, taskId: accepted.task_id });
      }
    } catch (err) {
      setError(
        err instanceof Error ? err : new Error(COPY.startForecastFailed),
      );
    } finally {
      if (next.length > 0) {
        setSlots(next);
        setStoredId(null);
        void qc.invalidateQueries({
          queryKey: queryKeys.forecasts(),
          exact: true,
        });
      }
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
      setError(
        err instanceof Error ? err : new Error(COPY.startComparisonFailed),
      );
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
      setStoredId(null);
      setConfirmClear(false);
      qc.setQueryData(queryKeys.forecasts(), []);
      void qc.invalidateQueries({
        queryKey: queryKeys.forecasts(),
        exact: true,
      });
    } catch (err) {
      setError(err instanceof Error ? err : new Error(COPY.clearFailed));
    } finally {
      setClearing(false);
    }
  };

  const messages = useSystem((s) => s.taskMessages);
  const forecastPending = taskQueries.some(
    (query) =>
      stillRunning(query.data?.state) &&
      (query.data !== undefined || !query.isError),
  );
  const walkPending =
    evalTask !== null &&
    stillRunning(evalQuery.data?.state) &&
    (evalQuery.data !== undefined || !evalQuery.isError);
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
    ({ detail }) => detail.distribution === "quantiles",
  );
  const samplePaths = details.some(
    ({ detail }) => detail.distribution === "sample_paths",
  );
  const caveats = [
    ...new Set(
      details.flatMap(({ detail }) =>
        stringList(detail.evidence, "caveats").filter(
          (line) => line !== COPY.agreement,
        ),
      ),
    ),
  ];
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
              void status.refetch();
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
            disabled={clearing || confirmClear}
            pending={pending}
            coveragePending={
              coverageFor.isFetching && coverageFor.data === undefined
            }
            coverageError={coverageFor.error}
            onRetryCoverage={() => {
              void coverageFor.refetch();
            }}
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
        {error ? <ErrorState error={error} /> : null}
        {slots.some((_, index) => {
          const task = taskQueries[index]?.data;
          return taskResultId(task, "run_id") === null;
        }) ? (
          <ul className="q-lab-runs">
            {slots.map((slot, index) => {
              const query = taskQueries[index];
              if (!query || taskResultId(query.data, "run_id") !== null)
                return null;
              return (
                <li key={slot.taskId}>
                  {query.isError ? (
                    <ErrorState
                      error={query.error}
                      retry={() => {
                        void query.refetch();
                      }}
                    />
                  ) : (
                    <RunProgress
                      name={displayName(slot.modelId, catalog)}
                      task={query.data}
                      message={messages[slot.taskId]}
                    />
                  )}
                </li>
              );
            })}
          </ul>
        ) : null}

        {evalTask !== null && evaluation.data === undefined ? (
          evaluationError ? (
            <ErrorState
              error={evaluationError}
              retry={() => {
                void (evalQuery.error
                  ? evalQuery.refetch()
                  : evaluation.refetch());
              }}
            />
          ) : (
            <RunProgress
              name={COPY.compare}
              task={evalQuery.data}
              message={messages[evalTask]}
            />
          )
        ) : null}
        {evaluation.data ? (
          <WalkReadout
            metrics={evaluation.data.metrics}
            smallSample={evaluation.data.small_sample}
            origins={evaluation.data.origin_index}
            status={evaluation.data.status}
          />
        ) : null}

        <section
          className="q-lab-panel q-workspace-panel"
          aria-labelledby="lab-chart-heading"
        >
          <header className="q-lab-panel-head q-workspace-header">
            <div>
              <h2
                id="lab-chart-heading"
                tabIndex={-1}
                className="q-lab-heading q-workspace-heading"
              >
                {COPY.chart}
              </h2>
              {first ? (
                <p className="q-lab-note q-lab-chart-meta">
                  <strong>
                    {contextInstrument?.symbol ??
                      `#${String(first.instrument_id)}`}
                  </strong>
                  <span>{first.tf}</span>
                  {first.source ? <span>{first.source}</span> : null}
                  {storedId !== null ? <span>{COPY.savedRun}</span> : null}
                </p>
              ) : null}
            </div>
            {storedId !== null ? (
              <Button
                size="compact"
                onClick={() => {
                  setStoredId(null);
                }}
              >
                {COPY.latestRun}
              </Button>
            ) : null}
          </header>
          {detailQueries.map((query, index) =>
            query.error ? (
              <ErrorState
                key={visibleIds[index]}
                error={query.error}
                retry={() => {
                  void query.refetch();
                }}
              />
            ) : null,
          )}
          {contextPage.error ? (
            <ErrorState
              error={contextPage.error}
              retry={() => {
                void contextPage.refetch();
              }}
            />
          ) : null}
          {series.some((item) => item.points.length > 0) ? (
            <LabChart series={series} />
          ) : (
            <div className="q-lab-chart q-lab-chart-wait">
              <div className="q-lab-chart-wait-copy">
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
                {(storedId === null && pending === "run") ||
                screenLoading ||
                detailQueries.some(
                  (query) => query.data === undefined && !query.error,
                ) ? (
                  <p className="q-lab-note q-activity-line" role="status">
                    <ActivityMark />
                    {storedId === null && pending === "run"
                      ? COPY.drawingWhenReady
                      : COPY.resultLoading}
                  </p>
                ) : (
                  <>
                    <strong>{COPY.noChart}</strong>
                    <p className="q-lab-note">{COPY.labEmpty}</p>
                  </>
                )}
              </div>
            </div>
          )}
          {details.length > 0 ? (
            <div className="q-lab-notes">
              {quantile || samplePaths ? (
                <p className="q-lab-note">
                  {quantile ? COPY.intervalLines : COPY.sampleRange}
                </p>
              ) : null}
              {details.length > 1 ? (
                <p className="q-lab-note">{COPY.agreement}</p>
              ) : null}
              {quantile ? (
                <p className="q-lab-note">
                  {COPY.quantileChart} {COPY.quantileNote} {COPY.noCandles}
                </p>
              ) : null}
              {caveats.map((line) => (
                <p key={line} className="q-lab-note">
                  {line}
                </p>
              ))}
              {details.some(({ detail }) =>
                detail.outcomes.some((point) => point.pending),
              ) ? (
                <p className="q-lab-note">{COPY.pendingBlank}</p>
              ) : null}
            </div>
          ) : null}
        </section>

        <section
          className="q-lab-panel q-workspace-panel"
          aria-labelledby="lab-history-heading"
        >
          <header className="q-lab-panel-head q-workspace-header">
            <h2
              id="lab-history-heading"
              className="q-lab-heading q-lab-icon-heading q-workspace-heading"
            >
              <History size={17} aria-hidden="true" /> {COPY.history}
              {history.data?.length ? (
                <span className="q-lab-count">{history.data.length}</span>
              ) : null}
            </h2>
            {!confirmClear && history.data?.length ? (
              <Button
                variant="quiet"
                size="compact"
                icon={Trash2}
                disabled={inFlight}
                onClick={() => {
                  void clearHistory();
                }}
              >
                {COPY.clearAsk}
              </Button>
            ) : null}
          </header>
          {confirmClear ? (
            <div className="q-lab-clear">
              <p className="q-lab-note">{COPY.clearNote}</p>
              <Button
                size="compact"
                disabled={clearing}
                onClick={() => {
                  setConfirmClear(false);
                }}
              >
                {COPY.clearCancel}
              </Button>
              <Button
                size="compact"
                variant="destructive"
                aria-busy={clearing}
                disabled={clearing || inFlight}
                onClick={() => {
                  void clearHistory();
                }}
              >
                {clearing ? COPY.clearing : COPY.clearConfirm}
              </Button>
            </div>
          ) : null}
          {history.error ? (
            <ErrorState
              error={history.error}
              retry={() => {
                void history.refetch();
              }}
            />
          ) : history.isLoading ? (
            <LoadingStatus
              className="q-lab-panel-body q-lab-note"
              label={COPY.loading}
            />
          ) : !history.data?.length ? (
            <div className="q-lab-panel-body">
              <EmptyState title={COPY.noForecasts} />
            </div>
          ) : (
            <ul className="q-lab-history">
              {history.data.map((row) => (
                <li key={row.id}>
                  <button
                    type="button"
                    className="q-lab-history-row"
                    aria-pressed={storedId === row.id}
                    disabled={clearing}
                    onClick={() => {
                      setStoredId(row.id);
                      document.getElementById("lab-chart-heading")?.focus();
                    }}
                  >
                    <span className="q-lab-history-name">
                      <strong>
                        {instruments.data?.find(
                          (instrument) => instrument.id === row.instrument_id,
                        )?.symbol ?? `#${String(row.instrument_id)}`}
                      </strong>
                      <span>{row.model_name}</span>
                    </span>
                    <span className="q-lab-note">
                      {row.tf} / {distributionLabel(row.distribution)}
                    </span>
                    <time
                      className="q-lab-note"
                      dateTime={new Date(row.created_at).toISOString()}
                    >
                      {formatDateTime(row.created_at)} UTC
                    </time>
                    <ChevronRight
                      className="q-lab-history-chevron"
                      size={16}
                      aria-hidden="true"
                    />
                  </button>
                </li>
              ))}
            </ul>
          )}
        </section>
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
    <section
      className="q-lab-walk q-workspace-panel"
      aria-label={COPY.comparison}
    >
      <h2 className="q-lab-heading q-workspace-heading">{COPY.comparison}</h2>
      <p className="q-lab-note">
        {origins.toLocaleString()} {origins === 1 ? COPY.origin : COPY.origins}{" "}
        · {status.replaceAll("_", " ")}
      </p>
      <p className="q-lab-note">{COPY.uncalibrated}</p>
      {smallSample ? <p className="q-lab-note">{COPY.smallSample}</p> : null}
      <dl className="q-lab-facts">
        <div className="q-lab-fact">
          <dt>{COPY.mae}</dt>
          <dd>{mae === null ? "—" : mae.toFixed(4)}</dd>
        </div>
        <div className="q-lab-fact">
          <dt>{COPY.rmse}</dt>
          <dd>{rmse === null ? "—" : rmse.toFixed(4)}</dd>
        </div>
        <div className="q-lab-fact">
          <dt>{COPY.coverageMetric}</dt>
          <dd>
            {coverage === null
              ? "—"
              : new Intl.NumberFormat(undefined, {
                  style: "percent",
                  maximumFractionDigits: 1,
                }).format(coverage)}
          </dd>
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
