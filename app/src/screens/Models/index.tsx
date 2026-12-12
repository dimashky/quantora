/**
 * Models: what is installed, whether it is loaded, and the last stored walks.
 * A walk's numbers stay uncalibrated.
 */

import { Download, Layers, MemoryStick } from "lucide-react";
import "./models.css";

import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";

import {
  ActivityMark,
  LoadingStatus,
  ProgressMeter,
} from "../../shared/Activity";
import { Button } from "../../design/primitives";
import { api } from "../../engine/client";
import { queryKeys, type TaskRecord } from "../../engine/queries";
import type { components } from "../../engine/schema";
import { EmptyState, ErrorState } from "../../shared/states";
import { useEngineStatus } from "../../state/engineStatus";
import { useSystem } from "../../state/system";
import { useTask, TERMINAL_STATES } from "../Data/data";
import { COPY } from "../forecastCopy";

type ModelStatus = components["schemas"]["ModelStatusBody"];
type Evaluation = components["schemas"]["EvaluationBody"];

function stateLabel(state: string): string {
  if (state in COPY.states)
    return COPY.states[state as keyof typeof COPY.states];
  return state;
}

function backendLabel(backend: string | null | undefined): string {
  if (backend === "mps") return COPY.backendMps;
  if (backend === "cpu") return COPY.backendCpu;
  return COPY.notLoaded;
}

function metric(metrics: Evaluation["metrics"], key: string): string {
  const value = metrics?.[key];
  return typeof value === "number" ? value.toFixed(4) : "—";
}

export function Models() {
  const ready = useEngineStatus((s) => s.status.kind === "ready");
  const qc = useQueryClient();
  const models = useQuery({
    queryKey: queryKeys.models(),
    queryFn: ({ signal }) => api("get", "/models", { signal }),
    enabled: ready,
  });
  const walks = useQuery({
    queryKey: queryKeys.evaluations(),
    queryFn: ({ signal }) => api("get", "/evaluations", { signal }),
    enabled: ready,
  });
  const [error, setError] = useState<Error | null>(null);
  const refresh = () => {
    void qc.invalidateQueries({ queryKey: queryKeys.models() });
  };
  const act = async (run: () => Promise<unknown>) => {
    setError(null);
    try {
      const value = await run();
      refresh();
      return value;
    } catch (err) {
      setError(err instanceof Error ? err : new Error(COPY.loading));
      return undefined;
    }
  };

  if (models.error) {
    return (
      <ErrorState
        error={models.error}
        retry={() => {
          void models.refetch();
        }}
      />
    );
  }

  const pool = models.data?.pool;
  return (
    <section className="q-models" aria-label="Models">
      {pool ? (
        <dl className="q-models-pool q-workspace-panel">
          <div>
            <dt>
              <Layers size={15} aria-hidden="true" /> Loaded models
            </dt>
            <dd>
              {pool.resident} <span>of {pool.slots} slots</span>
            </dd>
          </div>
          <div>
            <dt>
              <MemoryStick size={15} aria-hidden="true" /> Model memory
            </dt>
            <dd>
              {pool.used_mb.toLocaleString()}{" "}
              <span>of {pool.budget_mb.toLocaleString()} MiB</span>
            </dd>
            <dd>
              <ProgressMeter
                label="Model memory used"
                fraction={
                  pool.budget_mb > 0 ? pool.used_mb / pool.budget_mb : 0
                }
              />
            </dd>
          </div>
        </dl>
      ) : (
        <LoadingStatus className="q-models-quiet" label={COPY.loading} />
      )}
      {error ? <ErrorState error={error} /> : null}
      <h2 className="q-models-heading q-workspace-heading">Forecast models</h2>
      {models.data?.models.length === 0 && (
        <EmptyState title="No forecast models available." />
      )}
      <ul className="q-models-list">
        {(models.data?.models ?? []).map((model) => (
          <li key={model.id} className="q-models-card q-workspace-panel">
            <ModelCard
              model={model}
              onInstall={() =>
                act(() =>
                  api("post", "/models/{model_id}/install", {
                    path: { model_id: model.id },
                  }),
                )
              }
              onLoad={(backend) =>
                act(() =>
                  api("post", "/models/{model_id}/load", {
                    path: { model_id: model.id },
                    body: { backend },
                  }),
                )
              }
              onUnload={() =>
                act(() =>
                  api("post", "/models/{model_id}/unload", {
                    path: { model_id: model.id },
                    body: { force: false },
                  }),
                )
              }
            />
          </li>
        ))}
      </ul>
      <section className="q-models-evaluations" aria-labelledby="q-model-walks">
        <h2 id="q-model-walks" className="q-models-heading q-workspace-heading">
          Stored evaluations
        </h2>
        <p className="q-models-quiet">{COPY.uncalibrated}</p>
        {walks.isError ? (
          <ErrorState error={walks.error} retry={() => void walks.refetch()} />
        ) : walks.isPending ? (
          <LoadingStatus
            className="q-models-quiet"
            label="Loading evaluations…"
          />
        ) : walks.data.length === 0 ? (
          <p className="q-models-quiet">{COPY.noWalks}</p>
        ) : (
          <ul className="q-models-walks">
            {walks.data.map((walk) => (
              <li key={walk.id}>
                <WalkLine walk={walk} />
              </li>
            ))}
          </ul>
        )}
      </section>
    </section>
  );
}

function ModelCard({
  model,
  onInstall,
  onLoad,
  onUnload,
}: {
  model: ModelStatus;
  onInstall: () => Promise<unknown>;
  onLoad: (backend: "auto" | "cpu") => Promise<unknown>;
  onUnload: () => Promise<unknown>;
}) {
  const [installTaskId, setInstallTaskId] = useState<string | null>(null);
  const [startingInstall, setStartingInstall] = useState(false);
  const [loadPending, setLoadPending] = useState(false);
  const [unloadPending, setUnloadPending] = useState(false);
  const taskId = model.install_task_id ?? installTaskId ?? undefined;
  const task = useTask(taskId);
  const message = useSystem((s) =>
    taskId === undefined ? undefined : s.taskMessages[taskId],
  );
  const failed =
    task.data !== undefined &&
    task.data.state !== "completed" &&
    TERMINAL_STATES.has(task.data.state);
  const installing =
    !model.installed && !failed && (startingInstall || taskId !== undefined);
  const loading =
    loadPending || model.state === "loading" || model.state === "queued";
  const unloading = unloadPending || model.state === "unloading";

  return (
    <article aria-labelledby={`model-${model.id}`}>
      <header className="q-models-card-head q-workspace-header">
        <h3
          id={`model-${model.id}`}
          className="q-models-name q-workspace-heading"
        >
          {model.name}
        </h3>
        <span
          className="q-models-state"
          data-ready={model.state === "ready" || model.state === "running"}
        >
          {stateLabel(model.state)}
        </span>
      </header>
      <p className="q-models-quiet">
        {backendLabel(model.backend)} · {model.licence}
      </p>
      <dl className="q-models-specs">
        <div>
          <dt>Context</dt>
          <dd>{model.max_context.toLocaleString()}</dd>
        </div>
        <div>
          <dt>Horizon</dt>
          <dd>{model.max_horizon.toLocaleString()}</dd>
        </div>
        <div>
          <dt>Pending runs</dt>
          <dd>{model.pending_runs}</dd>
        </div>
        <div>
          <dt>Peak memory</dt>
          <dd>
            {model.last_peak_mb == null
              ? "—"
              : `${String(model.last_peak_mb)} MiB`}
          </dd>
        </div>
      </dl>
      <details className="q-models-details">
        <summary>Technical details</summary>
        <dl className="q-models-specs">
          <div>
            <dt>Revision</dt>
            <dd>{model.revision.slice(0, 12)}</dd>
          </div>
          <div>
            <dt>Load time</dt>
            <dd>
              {model.last_load_ms == null
                ? "—"
                : `${String(model.last_load_ms)} ms`}
            </dd>
          </div>
          <div>
            <dt>Outputs</dt>
            <dd>{model.outputs}</dd>
          </div>
          <div>
            <dt>Channels</dt>
            <dd>{model.channels.join(", ")}</dd>
          </div>
        </dl>
        {!model.uses_volume && (
          <p className="q-models-quiet">{COPY.closeOnly}</p>
        )}
      </details>
      {!model.environment_ready && (
        <p className="q-models-quiet">{COPY.environment}</p>
      )}
      {model.error ? (
        <p className="q-models-quiet" role="alert">
          {model.error.message}
          {model.error.hint ? ` ${model.error.hint}` : ""}
        </p>
      ) : null}
      {failed && task.data.error ? (
        <p className="q-models-quiet" role="alert">
          {task.data.error.message}
          {task.data.error.hint ? ` ${task.data.error.hint}` : ""}
        </p>
      ) : null}
      {installing ? (
        <Activity
          label={installLabel(task.data, message)}
          progress={task.data?.progress}
          paused={task.data?.state === "paused"}
        />
      ) : null}
      {loading ? (
        <Activity
          label={
            model.state === "queued" && !loadPending
              ? COPY.states.queued
              : COPY.loading
          }
        />
      ) : null}
      {unloading ? <Activity label={COPY.states.unloading} /> : null}
      <div className="q-models-actions">
        {!model.installed ? (
          <Button
            type="button"
            variant="primary"
            icon={Download}
            aria-busy={installing}
            disabled={installing}
            onClick={() => {
              setStartingInstall(true);
              void onInstall()
                .then((accepted) => {
                  const id = taskIdOf(accepted);
                  if (id !== null) setInstallTaskId(id);
                })
                .finally(() => {
                  setStartingInstall(false);
                });
            }}
          >
            {installing ? COPY.installing : COPY.install}
          </Button>
        ) : null}
        {model.installed &&
        model.state !== "ready" &&
        model.state !== "running" ? (
          <>
            <Button
              type="button"
              aria-busy={loading}
              disabled={loading || unloading}
              onClick={() => {
                setLoadPending(true);
                void onLoad("auto").finally(() => {
                  setLoadPending(false);
                });
              }}
            >
              {model.state === "queued"
                ? COPY.states.queued
                : loading
                  ? COPY.loading
                  : COPY.load}
            </Button>
            <Button
              type="button"
              aria-busy={loading}
              disabled={loading || unloading}
              onClick={() => {
                setLoadPending(true);
                void onLoad("cpu").finally(() => {
                  setLoadPending(false);
                });
              }}
            >
              {model.state === "queued"
                ? COPY.states.queued
                : loading
                  ? COPY.loading
                  : COPY.loadCpu}
            </Button>
          </>
        ) : null}
        {model.state === "ready" || model.state === "running" ? (
          <Button
            type="button"
            aria-busy={unloading}
            disabled={unloading}
            onClick={() => {
              setUnloadPending(true);
              void onUnload().finally(() => {
                setUnloadPending(false);
              });
            }}
          >
            {unloading ? COPY.states.unloading : COPY.unload}
          </Button>
        ) : null}
      </div>
    </article>
  );
}

function taskIdOf(accepted: unknown): string | null {
  if (
    typeof accepted !== "object" ||
    accepted === null ||
    !("task_id" in accepted)
  )
    return null;
  const id = accepted.task_id;
  return typeof id === "string" && id.length > 0 ? id : null;
}

function installLabel(
  task: TaskRecord | undefined,
  message: string | undefined,
): string {
  if (task?.state === "queued") return COPY.states.queued;
  if (task?.state === "waiting_resources") return COPY.waitingMemory;
  if (task?.state === "paused") return COPY.paused;
  return message ?? COPY.downloading;
}

function Activity({
  label,
  progress,
  paused = false,
}: {
  label: string;
  progress?: number | undefined;
  paused?: boolean;
}) {
  const determinate = progress !== undefined && progress > 0;
  const pct = determinate ? Math.round(progress * 100) : 0;
  return (
    <div className="q-models-progress q-result-arrive">
      <p className="q-models-progress-line" role="status">
        <span className="q-activity-line">
          {!paused && <ActivityMark />}
          {label}
        </span>
        {determinate ? (
          <span className="q-models-progress-pct">{`${String(pct)}%`}</span>
        ) : null}
      </p>
      <ProgressMeter
        label={label}
        fraction={determinate ? progress : undefined}
        paused={paused}
      />
    </div>
  );
}

function WalkLine({ walk }: { walk: Evaluation }) {
  const model =
    typeof walk.config.model_id === "string" ? walk.config.model_id : walk.id;
  const low = walk.metrics?.interval_low;
  const high = walk.metrics?.interval_high;
  return (
    <p className="q-models-quiet">
      {model}. {walk.status}. Origins {walk.origin_index}. mae{" "}
      {metric(walk.metrics, "mae")}. rmse {metric(walk.metrics, "rmse")}.
      {walk.small_sample ? ` ${COPY.smallSample}` : ""}
      {typeof low === "number" && typeof high === "number"
        ? ` ${COPY.outerLevels} ${String(low)} and ${String(high)}.`
        : ""}
    </p>
  );
}
