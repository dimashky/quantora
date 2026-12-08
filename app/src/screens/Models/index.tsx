/**
 * Models: what is installed, whether it is loaded, and the last stored walks.
 * A walk's numbers stay uncalibrated.
 */

import "./models.css";

import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";

import { Button } from "../../design/primitives";
import { api } from "../../engine/client";
import { queryKeys } from "../../engine/queries";
import type { components } from "../../engine/schema";
import { ErrorState } from "../../shared/states";
import { useEngineStatus } from "../../state/engineStatus";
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
      await run();
      refresh();
    } catch (err) {
      setError(err instanceof Error ? err : new Error(COPY.loading));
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
        <p className="q-models-pool">
          {pool.resident} {COPY.poolLine} {pool.used_mb} {COPY.of}{" "}
          {pool.budget_mb} {COPY.mib} {pool.slots} slots.
        </p>
      ) : (
        <p className="q-models-quiet" aria-busy="true">
          {COPY.loading}
        </p>
      )}
      {error ? (
        <ErrorState
          error={error}
          retry={() => {
            setError(null);
          }}
        />
      ) : null}
      <ul className="q-models-list">
        {(models.data?.models ?? []).map((model) => (
          <li key={model.id} className="q-models-card">
            <ModelCard
              model={model}
              onInstall={() => {
                void act(() =>
                  api("post", "/models/{model_id}/install", {
                    path: { model_id: model.id },
                  }),
                );
              }}
              onLoad={(backend) => {
                void act(() =>
                  api("post", "/models/{model_id}/load", {
                    path: { model_id: model.id },
                    body: { backend },
                  }),
                );
              }}
              onUnload={() => {
                void act(() =>
                  api("post", "/models/{model_id}/unload", {
                    path: { model_id: model.id },
                    body: { force: false },
                  }),
                );
              }}
            />
          </li>
        ))}
      </ul>
      <h2 className="q-models-heading">{COPY.walks}</h2>
      <p className="q-models-quiet">{COPY.uncalibrated}</p>
      {(walks.data ?? []).length === 0 ? (
        <p className="q-models-quiet">{COPY.noWalks}</p>
      ) : (
        <ul className="q-models-walks">
          {(walks.data ?? []).map((walk) => (
            <li key={walk.id}>
              <WalkLine walk={walk} />
            </li>
          ))}
        </ul>
      )}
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
  onInstall: () => void;
  onLoad: (backend: "auto" | "cpu") => void;
  onUnload: () => void;
}) {
  const busy = model.state === "loading" || model.state === "unloading";
  return (
    <article aria-labelledby={`model-${model.id}`}>
      <h3 id={`model-${model.id}`} className="q-models-name">
        {model.name}
      </h3>
      <p className="q-models-quiet">
        {stateLabel(model.state)}. {backendLabel(model.backend)}.{" "}
        {model.licence}.
      </p>
      <p className="q-models-quiet">
        Revision {model.revision.slice(0, 12)}. {model.outputs}. Channels{" "}
        {model.channels.join(", ")}. Context {model.max_context}. Horizon{" "}
        {model.max_horizon}.{model.uses_volume ? "" : ` ${COPY.closeOnly}`}
      </p>
      <p className="q-models-quiet">
        Pending {model.pending_runs}. Peak{" "}
        {model.last_peak_mb === null || model.last_peak_mb === undefined
          ? "—"
          : `${String(model.last_peak_mb)} MiB`}
        . Load{" "}
        {model.last_load_ms === null || model.last_load_ms === undefined
          ? "—"
          : `${String(model.last_load_ms)} ms`}
        .{model.environment_ready ? "" : ` ${COPY.environment}`}
      </p>
      {model.error ? (
        <p className="q-models-quiet" role="alert">
          {model.error.message}
          {model.error.hint ? ` ${model.error.hint}` : ""}
        </p>
      ) : null}
      <div className="q-models-actions">
        {!model.installed ? (
          <Button type="button" onClick={onInstall} disabled={busy}>
            {COPY.install}
          </Button>
        ) : null}
        {model.installed &&
        model.state !== "ready" &&
        model.state !== "running" ? (
          <>
            <Button
              type="button"
              onClick={() => {
                onLoad("auto");
              }}
              disabled={busy}
            >
              {COPY.load}
            </Button>
            <Button
              type="button"
              variant="quiet"
              onClick={() => {
                onLoad("cpu");
              }}
              disabled={busy}
            >
              {COPY.loadCpu}
            </Button>
          </>
        ) : null}
        {model.state === "ready" || model.state === "running" ? (
          <Button type="button" variant="quiet" onClick={onUnload}>
            {COPY.unload}
          </Button>
        ) : null}
      </div>
    </article>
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
