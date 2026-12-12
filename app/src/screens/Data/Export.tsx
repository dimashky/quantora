/**
 * Data -> Export: one stored dataset (instrument, timeframe, source), an optional date
 * range and a format, written by an `export_bars` task. The desktop app asks where to save
 * with the native save dialog; the browser harness takes a typed path instead (R16). The
 * task is followed live; when it is done the written path is shown. Prices are exported
 * raw, with a provenance file beside them (the engine's doing).
 */

import { ActivityMark, ProgressMeter } from "../../shared/Activity";
import { Download } from "lucide-react";
import { type SubmitEvent, useId, useState } from "react";

import { Button } from "../../design/primitives";
import type { TaskRecord } from "../../engine/queries";
import { chooseSavePath, hasNativeDialogs } from "../../shared/fileDialog";
import { EmptyState, ErrorState } from "../../shared/states";
import { useDataTab } from "../../state/dataTab";
import { useSystem } from "../../state/system";
import {
  type CoverageRow,
  type ExportSpec,
  TERMINAL_STATES,
  TF_ORDER,
  count,
  dayStartMs,
  formatDayMs,
  plural,
  useDatasets,
  useStartExport,
  useTask,
} from "./data";

type Format = ExportSpec["fmt"];

const DAY_MS = 86_400_000;

const FORMATS: readonly { value: Format; label: string }[] = [
  { value: "csv", label: "CSV" },
  { value: "parquet", label: "Parquet" },
];

/** A file-name-safe default: `BTCUSDT-1h-binance.csv`. */
function defaultName(symbol: string, tf: string, source: string, fmt: Format) {
  const safe = (s: string) => s.replace(/[^A-Za-z0-9._-]+/g, "-");
  return `${safe(symbol)}-${safe(tf)}-${safe(source)}.${fmt}`;
}

export function Export() {
  const id = useId();
  const datasets = useDatasets();
  const open = useDataTab((s) => s.open);
  const start = useStartExport();
  const native = hasNativeDialogs();
  const [taskId, setTaskId] = useState<string | undefined>(undefined);
  const task = useTask(taskId);

  const [instrument, setInstrument] = useState("");
  const [tfChoice, setTf] = useState("");
  const [sourceChoice, setSource] = useState("");
  const [from, setFrom] = useState("");
  const [to, setTo] = useState("");
  const [fmt, setFmt] = useState<Format>("csv");
  const [dest, setDest] = useState("");
  const [dialogError, setDialogError] = useState<string | null>(null);

  const rows = datasets.data ?? [];
  const instruments = [
    ...new Map(rows.map((r) => [r.instrument_id, r.symbol])).entries(),
  ].sort((a, b) => a[1].localeCompare(b[1]));
  const forInstrument = rows.filter(
    (r) => String(r.instrument_id) === instrument,
  );
  const tfs = TF_ORDER.filter((t) =>
    forInstrument.some((r) => r.timeframe === t),
  );
  const tf = tfs.includes(tfChoice as (typeof tfs)[number])
    ? tfChoice
    : tfs.length === 1
      ? (tfs[0] ?? "")
      : "";
  const sources = forInstrument
    .filter((r) => r.timeframe === tf)
    .sort((a, b) => Number(b.is_primary) - Number(a.is_primary));
  const dataset: CoverageRow | undefined =
    sources.find((r) => r.source === sourceChoice) ?? sources[0];
  const symbol = instruments.find(([i]) => String(i) === instrument)?.[1] ?? "";

  const running =
    task.data !== undefined && !TERMINAL_STATES.has(task.data.state);
  const ready =
    dataset !== undefined &&
    (native || dest.trim() !== "") &&
    !start.isPending &&
    !running;

  const spec = (where: string): ExportSpec | null => {
    if (dataset === undefined) return null;
    const startMs = dayStartMs(from);
    const endDay = dayStartMs(to);
    return {
      instrument_id: dataset.instrument_id,
      tf: dataset.timeframe,
      source: dataset.source,
      ...(startMs === null ? {} : { start: startMs }),
      ...(endDay === null ? {} : { end: endDay + DAY_MS - 1 }),
      fmt,
      dest: where,
    };
  };

  const submit = (where: string) => {
    const body = spec(where);
    if (body === null) return;
    start.mutate(body, {
      onSuccess: (record) => {
        setTaskId(record.id);
      },
    });
  };

  const onSubmit = async (e: SubmitEvent) => {
    e.preventDefault();
    if (!ready) return;
    if (!native) {
      submit(dest.trim());
      return;
    }
    setDialogError(null);
    try {
      const where = await chooseSavePath(
        "Export bars",
        defaultName(symbol, dataset.timeframe, dataset.source, fmt),
        [{ name: fmt === "csv" ? "CSV" : "Parquet", extensions: [fmt] }],
      );
      if (where !== null) submit(where);
    } catch {
      setDialogError("The save dialog could not be opened.");
    }
  };

  if (datasets.data === undefined) {
    return datasets.isError ? (
      <div className="q-data-pad">
        <ErrorState
          error={datasets.error}
          retry={() => {
            void datasets.refetch();
          }}
        />
      </div>
    ) : (
      <p className="q-data-pad q-data-quiet" aria-busy="true">
        Loading datasets
      </p>
    );
  }

  if (rows.length === 0) {
    return (
      <div className="q-data-pad">
        <EmptyState
          title="Nothing to export yet"
          action={{
            label: "Sync a dataset",
            onClick: () => {
              open("sync");
            },
          }}
          secondary={{
            label: "Import a file",
            onClick: () => {
              open("import");
            },
          }}
        >
          Sync or import bars first, then export them here.
        </EmptyState>
      </div>
    );
  }

  return (
    <form
      className="q-export"
      aria-labelledby={`${id}-title`}
      onSubmit={(e) => {
        void onSubmit(e);
      }}
    >
      <h2 id={`${id}-title`} className="q-data-heading q-workspace-heading">
        Export bars
      </h2>
      <p className="q-data-quiet q-import-lede">
        Raw prices as stored, never split-adjusted, with a provenance file
        beside them.
      </p>

      <div className="q-export-grid">
        <fieldset className="q-import-fieldset">
          <legend className="q-import-legend">Dataset</legend>
          <label className="q-import-row">
            <span>Instrument</span>
            <select
              className="q-input"
              value={instrument}
              onChange={(e) => {
                setInstrument(e.target.value);
              }}
            >
              <option value="">Choose an instrument</option>
              {instruments.map(([iid, sym]) => (
                <option key={iid} value={String(iid)}>
                  {sym}
                </option>
              ))}
            </select>
          </label>
          <label className="q-import-row">
            <span>Timeframe</span>
            <select
              className="q-input"
              value={tf}
              disabled={tfs.length === 0}
              onChange={(e) => {
                setTf(e.target.value);
              }}
            >
              <option value="">Choose a timeframe</option>
              {tfs.map((t) => (
                <option key={t} value={t}>
                  {t}
                </option>
              ))}
            </select>
          </label>
          <label className="q-import-row">
            <span>Source</span>
            <select
              className="q-input"
              value={dataset?.source ?? ""}
              disabled={sources.length === 0}
              onChange={(e) => {
                setSource(e.target.value);
              }}
            >
              {sources.length === 0 && (
                <option value="">Choose a timeframe first</option>
              )}
              {sources.map((r) => (
                <option key={r.source} value={r.source}>
                  {r.is_primary ? `${r.source} (primary)` : r.source}
                </option>
              ))}
            </select>
          </label>
          {dataset !== undefined && (
            <p className="q-data-quiet q-data-figures q-import-note">
              {dataset.start_ts !== null && dataset.end_ts !== null
                ? `${formatDayMs(dataset.start_ts)} – ${formatDayMs(dataset.end_ts)}, ${plural(dataset.bar_count, "bar")}`
                : plural(dataset.bar_count, "bar")}
            </p>
          )}
        </fieldset>

        <div className="q-import-side">
          <fieldset className="q-import-fieldset">
            <legend className="q-import-legend">Range (optional)</legend>
            <label className="q-import-row" htmlFor={`${id}-from`}>
              <span>From</span>
              <input
                id={`${id}-from`}
                className="q-input q-sync-date"
                type="date"
                value={from}
                onChange={(e) => {
                  setFrom(e.target.value);
                }}
              />
            </label>
            <label className="q-import-row" htmlFor={`${id}-to`}>
              <span>To</span>
              <input
                id={`${id}-to`}
                className="q-input q-sync-date"
                type="date"
                value={to}
                onChange={(e) => {
                  setTo(e.target.value);
                }}
              />
            </label>
            <p className="q-data-quiet q-import-note">
              Days in UTC. Left empty, the whole dataset.
            </p>
          </fieldset>

          <fieldset className="q-import-fieldset">
            <legend className="q-import-legend">Format</legend>
            <div className="q-export-formats">
              {FORMATS.map((f) => (
                <label key={f.value} className="q-import-check">
                  <input
                    type="radio"
                    name={`${id}-fmt`}
                    value={f.value}
                    checked={fmt === f.value}
                    onChange={() => {
                      setFmt(f.value);
                    }}
                  />
                  {f.label}
                </label>
              ))}
            </div>
          </fieldset>

          {!native && (
            <label className="q-import-row" htmlFor={`${id}-dest`}>
              <span>Save to (full path)</span>
              <input
                id={`${id}-dest`}
                className="q-input q-import-path"
                type="text"
                spellCheck={false}
                autoComplete="off"
                value={dest}
                onChange={(e) => {
                  setDest(e.target.value);
                }}
              />
            </label>
          )}
        </div>
      </div>

      {dialogError !== null && <ErrorState error={{ message: dialogError }} />}
      {start.error !== null && <ErrorState error={start.error} />}

      <div className="q-import-actions">
        <Button
          icon={Download}
          variant="primary"
          type="submit"
          disabled={!ready}
          aria-busy={start.isPending}
        >
          {native ? "Export…" : "Export"}
        </Button>
      </div>

      {taskId !== undefined && <ExportProgress task={task.data} />}
    </form>
  );
}

function ExportProgress({ task }: { task: TaskRecord | undefined }) {
  const message = useSystem((s) =>
    task === undefined ? undefined : s.taskMessages[task.id],
  );
  const result = (task?.result ?? {}) as { path?: unknown; rows?: unknown };
  const done =
    task?.state === "completed" && typeof result.path === "string"
      ? {
          path: result.path,
          rows: typeof result.rows === "number" ? result.rows : 0,
        }
      : null;
  const active = task !== undefined && !TERMINAL_STATES.has(task.state);
  return (
    <div className="q-export-outcome">
      {active && (
        <div className="q-import-progress">
          <span className="q-sync-state-line">
            <span className="q-activity-line">
              {task.state === "running" && <ActivityMark />}
              {message ?? "Exporting"}
            </span>
            {task.progress > 0 && (
              <span className="q-data-figures">{`${String(Math.round(task.progress * 100))}%`}</span>
            )}
          </span>
          <ProgressMeter
            label="Export progress"
            fraction={task.progress > 0 ? task.progress : undefined}
            paused={task.state === "paused"}
          />
        </div>
      )}
      {task?.state === "failed" && task.error !== null && (
        <ErrorState error={task.error} />
      )}
      <p role="status" className="q-export-status">
        {done !== null && (
          <>
            {`Saved ${count(done.rows)} rows to `}
            <span className="q-export-path">{done.path}</span>
          </>
        )}
        {task?.state === "interrupted" &&
          "The engine restarted during this export. Export again to write the file."}
        {task?.state === "cancelled" && "The export was cancelled."}
      </p>
    </div>
  );
}
