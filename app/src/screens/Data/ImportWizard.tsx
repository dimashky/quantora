/**
 * Data -> Import: a four-step wizard.
 *
 * 1. File: the native open dialog (a plain path field under the browser harness, R16).
 * 2. Preview: the first rows, the column mapping (prefilled from the engine's guess and
 *    editable), time zone, time format, instrument and timeframe.
 * 3. Check: `POST /import` starts a task that reads and checks the file. When it reaches
 *    `awaiting_confirmation` its report is shown with "Import N rows". Only that click
 *    calls `POST /tasks/{id}/commit` (`useCommitImport`); nothing else commits.
 * 4. Result: rows written, issues flagged (a link to Issues for this import's source) and
 *    the new `import:<file>` dataset.
 *
 * The task id lives in `useDataTab`, so steps 3 and 4 are read from the task itself and
 * survive leaving the tab. If the engine goes away while the import is unfinished, the
 * wizard says so ("The engine restarted during this import") and never trusts what the
 * task reports afterwards: no stale success, no commit button.
 */

import {
  ArrowLeft,
  ClipboardCheck,
  FileSearch,
  FolderOpen,
  RotateCcw,
  Upload,
  X,
} from "lucide-react";
import { useQueryClient } from "@tanstack/react-query";
import {
  type ReactNode,
  type SubmitEvent,
  useEffect,
  useId,
  useRef,
  useState,
} from "react";

import { Button } from "../../design/primitives";
import { queryKeys, type TaskRecord } from "../../engine/queries";
import {
  ActivityMark,
  LoadingStatus,
  ProgressMeter,
} from "../../shared/Activity";
import { chooseFile, hasNativeDialogs } from "../../shared/fileDialog";
import { useInstruments } from "../../shared/instruments";
import { ErrorState } from "../../shared/states";
import { useDataTab } from "../../state/dataTab";
import { useEngineStatus } from "../../state/engineStatus";
import { useSystem } from "../../state/system";
import { issueLabel } from "../AssetWorkspace/format";
import { useTaskAction } from "../SystemMonitor/data";
import {
  type ImportPreview,
  type ImportSpec,
  LARGE_FILE_BYTES,
  TERMINAL_STATES,
  TF_ORDER,
  count,
  fileName,
  formatBytes,
  formatDayMs,
  plural,
  useCommitImport,
  useImportPreview,
  useStartImport,
  useTask,
} from "./data";

type TsUnit = ImportSpec["ts_unit"];

const TARGETS = [
  { key: "ts", label: "Time", required: true },
  { key: "open", label: "Open", required: true },
  { key: "high", label: "High", required: true },
  { key: "low", label: "Low", required: true },
  { key: "close", label: "Close", required: true },
  { key: "volume", label: "Volume", required: false },
  { key: "turnover", label: "Turnover", required: false },
] as const;

const TS_UNITS: readonly { value: TsUnit; label: string }[] = [
  { value: "iso", label: "Dates or date-times as text" },
  { value: "s", label: "Seconds since 1970" },
  { value: "ms", label: "Milliseconds since 1970" },
  { value: "us", label: "Microseconds since 1970" },
];

const ZONES = [
  "UTC",
  "America/New_York",
  "America/Chicago",
  "Europe/London",
  "Europe/Berlin",
  "Asia/Tokyo",
  "Asia/Hong_Kong",
  "Australia/Sydney",
];

const FILE_FILTERS = [
  { name: "Bars", extensions: ["csv", "tsv", "txt", "gz", "parquet"] },
];

const PREVIEW_ROWS = 8;

/** The import report the engine shows while it waits (and keeps in the result). */
interface ImportReport {
  rows: number;
  rows_total: number;
  rows_rejected: number;
  start_ts: number | null;
  end_ts: number | null;
  issues_by_kind: Record<string, number>;
  warnings: string[];
  source: string;
  committed?: { inserted: number; updated: number; unchanged: number };
}

function asReport(result: TaskRecord["result"]): ImportReport | null {
  if (result === null || result === undefined) return null;
  const r = result as Partial<ImportReport>;
  if (typeof r.rows !== "number" || typeof r.source !== "string") return null;
  return {
    rows: r.rows,
    rows_total: typeof r.rows_total === "number" ? r.rows_total : r.rows,
    rows_rejected: typeof r.rows_rejected === "number" ? r.rows_rejected : 0,
    start_ts: typeof r.start_ts === "number" ? r.start_ts : null,
    end_ts: typeof r.end_ts === "number" ? r.end_ts : null,
    issues_by_kind: r.issues_by_kind ?? {},
    warnings: Array.isArray(r.warnings) ? r.warnings : [],
    source: r.source,
    ...(r.committed === undefined ? {} : { committed: r.committed }),
  };
}

type View =
  | "file"
  | "preview"
  | "checking"
  | "confirm"
  | "saving"
  | "result"
  | "failed"
  | "cancelled"
  | "restarted";

const STEP_OF: Record<View, 1 | 2 | 3 | 4> = {
  file: 1,
  preview: 2,
  checking: 3,
  confirm: 3,
  saving: 3,
  result: 4,
  failed: 4,
  cancelled: 4,
  restarted: 4,
};

const STEP_LABELS = ["File", "Preview", "Check", "Result"] as const;

/** Which view an import task calls for. */
function taskView(
  task: TaskRecord | undefined,
  restarted: boolean,
  committedHere: boolean,
): View {
  if (restarted) return "restarted";
  if (task === undefined) return "checking";
  switch (task.state) {
    case "interrupted":
      return "restarted";
    case "completed":
      return asReport(task.result) === null ? "failed" : "result";
    case "failed":
      return "failed";
    case "cancelled":
      return "cancelled";
    case "awaiting_confirmation":
      // A late event cannot bring the button back once this window has committed.
      return committedHere ? "saving" : "confirm";
    default:
      return asReport(task.result) === null ? "checking" : "saving";
  }
}

export function ImportWizard() {
  const qc = useQueryClient();
  const id = useId();
  const taskId = useDataTab((s) => s.importTaskId);
  const setImportTask = useDataTab((s) => s.setImportTask);
  const ready = useEngineStatus((s) => s.status.kind === "ready");
  const task = useTask(taskId);
  const commit = useCommitImport();
  const cancel = useTaskAction();

  // The draft: steps 1 and 2. The instrument preset (from the Asset screen) is read once,
  // when the wizard opens: a later manual tab click clears the preset, not this choice.
  const [preview, setPreview] = useState<{
    path: string;
    data: ImportPreview;
  } | null>(null);
  const [instrumentId, setInstrumentId] = useState<string>(() => {
    const preset = useDataTab.getState().preset?.instrumentId;
    return preset === undefined ? "" : String(preset);
  });
  const [restartedTask, setRestartedTask] = useState<string | null>(null);

  // The engine going away mid-import: whatever the task says afterwards is not trusted.
  useEffect(() => {
    if (taskId === undefined) return;
    return useEngineStatus.subscribe((s, prev) => {
      if (prev.status.kind !== "ready" || s.status.kind === "ready") return;
      const t = qc.getQueryData<TaskRecord>(queryKeys.tasks.detail(taskId));
      if (t === undefined || !TERMINAL_STATES.has(t.state))
        setRestartedTask(taskId);
    });
  }, [qc, taskId]);

  // Opened from another screen for an instrument ("Import a file" on Asset) over an earlier
  // import that has since finished: that result is not what the user came for, so the
  // wizard starts at step 1 with the instrument chosen. Only the import found at opening;
  // one started here keeps its result on screen.
  const [openedOver] = useState(() => {
    const s = useDataTab.getState();
    return s.preset?.instrumentId === undefined ? undefined : s.importTaskId;
  });
  const staleTask =
    taskId !== undefined &&
    taskId === openedOver &&
    task.data !== undefined &&
    TERMINAL_STATES.has(task.data.state);
  useEffect(() => {
    if (staleTask) setImportTask(undefined);
  }, [staleTask, setImportTask]);

  const committedHere = commit.isSuccess && commit.variables === taskId;
  const view: View =
    taskId === undefined || staleTask
      ? preview === null
        ? "file"
        : "preview"
      : taskView(task.data, restartedTask === taskId, committedHere);

  // Focus follows the step: each new view's heading takes it (not on first open).
  const headingRef = useRef<HTMLHeadingElement>(null);
  const shownView = useRef(view);
  useEffect(() => {
    if (shownView.current === view) return;
    shownView.current = view;
    headingRef.current?.focus();
  }, [view]);

  const startAgain = () => {
    setImportTask(undefined);
    setPreview(null);
    commit.reset();
    cancel.reset();
  };

  const headingId = `${id}-heading`;
  const heading = (text: string) => (
    <h2
      id={headingId}
      ref={headingRef}
      tabIndex={-1}
      className="q-import-heading"
    >
      {text}
    </h2>
  );

  let body: ReactNode;
  switch (view) {
    case "file":
      body = (
        <FileStep
          heading={heading("Choose a file")}
          onPreview={(path, data) => {
            setPreview({ path, data });
          }}
        />
      );
      break;
    case "preview":
      if (preview === null) return null;
      body = (
        <PreviewStep
          heading={heading(`Preview of ${fileName(preview.path)}`)}
          path={preview.path}
          preview={preview.data}
          instrumentId={instrumentId}
          onInstrument={setInstrumentId}
          onBack={() => {
            setPreview(null);
          }}
        />
      );
      break;
    default: {
      const t = task.data;
      const report = asReport(t?.result);
      const size =
        preview !== null && t?.params.path === preview.path
          ? preview.data.size_bytes
          : null;
      body = (
        <TaskStep
          view={view}
          heading={heading}
          task={t}
          loadError={task.data === undefined ? task.error : null}
          report={report}
          size={size}
          canCommit={ready && !commit.isPending}
          commitError={commit.error}
          cancelledHere={cancel.isSuccess}
          onCommit={() => {
            if (t === undefined) return;
            commit.mutate(t.id);
          }}
          onCancel={() => {
            if (t === undefined) return;
            cancel.mutate({ id: t.id, action: "cancel" });
          }}
          cancelPending={cancel.isPending}
          onStartAgain={startAgain}
        />
      );
    }
  }

  const step = STEP_OF[view];
  return (
    <div className="q-import">
      <ol className="q-import-steps" aria-label="Import steps">
        {STEP_LABELS.map((label, i) => (
          <li
            key={label}
            className="q-import-stepmark"
            aria-current={step === i + 1 ? "step" : undefined}
            data-done={step > i + 1 || undefined}
          >
            <span className="q-import-stepnum q-data-figures">{i + 1}</span>
            {label}
          </li>
        ))}
      </ol>
      <section className="q-import-step" aria-labelledby={headingId}>
        {body}
      </section>
    </div>
  );
}

// ---- 1. File ----

function FileStep({
  heading,
  onPreview,
}: {
  heading: ReactNode;
  onPreview: (path: string, data: ImportPreview) => void;
}) {
  const id = useId();
  const preview = useImportPreview();
  const native = hasNativeDialogs();
  const [path, setPath] = useState("");
  const [dialogError, setDialogError] = useState<string | null>(null);

  const load = (chosen: string) => {
    preview.mutate(chosen, {
      onSuccess: (data) => {
        onPreview(chosen, data);
      },
    });
  };

  const pick = async () => {
    setDialogError(null);
    try {
      const chosen = await chooseFile("Choose a file to import", FILE_FILTERS);
      if (chosen !== null) load(chosen);
    } catch {
      setDialogError("The file dialog could not be opened.");
    }
  };

  const onSubmit = (e: SubmitEvent) => {
    e.preventDefault();
    const chosen = path.trim();
    if (chosen !== "") load(chosen);
  };

  return (
    <>
      {heading}
      <p className="q-data-quiet q-import-lede">
        CSV, TSV or Parquet with a header row, one bar per row. Quantora reads
        the file where it is; nothing is stored until you import.
      </p>
      {native ? (
        <div className="q-import-actions">
          <Button
            variant="primary"
            icon={FolderOpen}
            disabled={preview.isPending}
            aria-busy={preview.isPending}
            onClick={() => {
              void pick();
            }}
          >
            Choose a file
          </Button>
        </div>
      ) : (
        <form className="q-import-pathform" onSubmit={onSubmit}>
          <label className="q-import-field" htmlFor={`${id}-path`}>
            <span className="q-data-label">File path</span>
            <input
              id={`${id}-path`}
              className="q-input q-import-path"
              type="text"
              spellCheck={false}
              autoComplete="off"
              value={path}
              onChange={(e) => {
                setPath(e.target.value);
              }}
            />
          </label>
          <Button
            icon={FileSearch}
            variant="primary"
            type="submit"
            disabled={path.trim() === "" || preview.isPending}
            aria-busy={preview.isPending}
          >
            Preview
          </Button>
        </form>
      )}
      {dialogError !== null && <ErrorState error={{ message: dialogError }} />}
      {preview.error !== null && <ErrorState error={preview.error} />}
    </>
  );
}

// ---- 2. Preview ----

function PreviewStep({
  heading,
  path,
  preview,
  instrumentId,
  onInstrument,
  onBack,
}: {
  heading: ReactNode;
  path: string;
  preview: ImportPreview;
  instrumentId: string;
  onInstrument: (id: string) => void;
  onBack: () => void;
}) {
  const id = useId();
  const instruments = useInstruments();
  const start = useStartImport();
  const [mapping, setMapping] = useState<Record<string, string>>(() => {
    const known = new Set(preview.columns);
    const guess: Record<string, string> = {};
    for (const { key } of TARGETS) {
      const col = preview.suggested_mapping[key];
      if (col !== undefined && known.has(col)) guess[key] = col;
    }
    return guess;
  });
  const [tz, setTz] = useState("UTC");
  const [tsUnit, setTsUnit] = useState<TsUnit>("iso");
  const [tf, setTf] = useState("");
  const [largeOk, setLargeOk] = useState(false);

  const large = preview.size_bytes > LARGE_FILE_BYTES;
  const source = `import:${fileName(path)}`;
  const mapped = TARGETS.every((t) => !t.required || Boolean(mapping[t.key]));
  const canCheck =
    mapped &&
    instrumentId !== "" &&
    tf !== "" &&
    tz.trim() !== "" &&
    (!large || largeOk) &&
    !start.isPending;

  const onSubmit = (e: SubmitEvent) => {
    e.preventDefault();
    if (!canCheck) return;
    const chosen = Object.fromEntries(
      Object.entries(mapping).filter(([, col]) => col !== ""),
    );
    start.mutate({
      path,
      instrument_id: Number(instrumentId),
      tf,
      mapping: chosen,
      tz: tz.trim(),
      ts_unit: tsUnit,
      confirm_large: large && largeOk,
    });
  };

  const rows = preview.rows.slice(0, PREVIEW_ROWS);
  return (
    <form className="q-import-form" onSubmit={onSubmit}>
      {heading}
      <p className="q-data-quiet q-data-figures q-import-lede">
        {formatBytes(preview.size_bytes)} ·{" "}
        {plural(preview.columns.length, "column")}
      </p>
      <div className="q-import-tablewrap">
        <table
          className="q-import-table q-workspace-table"
          aria-label="First rows"
        >
          <thead>
            <tr>
              {preview.columns.map((c, i) => (
                <th key={c} scope="col">
                  <span className="q-import-col">{c}</span>
                  <span className="q-import-dtype">{preview.dtypes[i]}</span>
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {rows.map((row, r) => (
              <tr key={r}>
                {preview.columns.map((c) => (
                  <td key={c}>{cell(row[c])}</td>
                ))}
              </tr>
            ))}
          </tbody>
        </table>
      </div>

      <div className="q-import-grid">
        <fieldset
          className="q-import-fieldset"
          aria-describedby={`${id}-mapping-help`}
        >
          <legend className="q-import-legend">Columns</legend>
          <p id={`${id}-mapping-help`} className="q-field-hint q-import-note">
            Match the file headers to Quantora’s bar fields.
          </p>
          {TARGETS.map((t) => (
            <label key={t.key} className="q-import-row">
              <span>{t.label}</span>
              <select
                className="q-input"
                value={mapping[t.key] ?? ""}
                onChange={(e) => {
                  setMapping((m) => ({ ...m, [t.key]: e.target.value }));
                }}
              >
                <option value="">
                  {t.required ? "Choose a column" : "Not in the file"}
                </option>
                {preview.columns.map((c) => (
                  <option key={c} value={c}>
                    {c}
                  </option>
                ))}
              </select>
            </label>
          ))}
        </fieldset>

        <div className="q-import-side">
          <fieldset className="q-import-fieldset">
            <legend className="q-import-legend">Times</legend>
            <label className="q-import-row" htmlFor={`${id}-tz`}>
              <span>Time zone of the file</span>
              <input
                id={`${id}-tz`}
                aria-describedby={`${id}-time-help`}
                className="q-input"
                type="text"
                list={`${id}-zones`}
                spellCheck={false}
                autoComplete="off"
                value={tz}
                onChange={(e) => {
                  setTz(e.target.value);
                }}
              />
              <datalist id={`${id}-zones`}>
                {ZONES.map((z) => (
                  <option key={z} value={z} />
                ))}
              </datalist>
            </label>
            <label className="q-import-row">
              <span>Time format</span>
              <select
                className="q-input"
                value={tsUnit}
                onChange={(e) => {
                  setTsUnit(e.target.value as TsUnit);
                }}
              >
                {TS_UNITS.map((u) => (
                  <option key={u.value} value={u.value}>
                    {u.label}
                  </option>
                ))}
              </select>
            </label>
            <p id={`${id}-time-help`} className="q-data-quiet q-import-note">
              Times with their own offset keep it; the zone applies to the rest.
            </p>
          </fieldset>

          <fieldset className="q-import-fieldset">
            <legend className="q-import-legend">Dataset</legend>
            <label className="q-import-row">
              <span>Instrument</span>
              <select
                className="q-input"
                value={instrumentId}
                onChange={(e) => {
                  onInstrument(e.target.value);
                }}
              >
                <option value="">Choose an instrument</option>
                {(instruments.data ?? []).map((i) => (
                  <option key={i.id} value={String(i.id)}>
                    {i.symbol}
                  </option>
                ))}
              </select>
            </label>
            <label className="q-import-row">
              <span>Timeframe</span>
              <select
                className="q-input"
                value={tf}
                onChange={(e) => {
                  setTf(e.target.value);
                }}
              >
                <option value="">Choose a timeframe</option>
                {TF_ORDER.map((t) => (
                  <option key={t} value={t}>
                    {t}
                  </option>
                ))}
              </select>
            </label>
            <p className="q-data-quiet q-import-note">
              The bars become their own dataset,{" "}
              <span className="q-data-figures">{source}</span>. Provider data is
              never changed.
            </p>
          </fieldset>
        </div>
      </div>

      {large && (
        <div className="q-import-attention">
          <p className="q-import-attention-text">
            This file is {formatBytes(preview.size_bytes)}. Checking it takes a
            while and needs about as much free disk space again.
          </p>
          <label className="q-import-check">
            <input
              type="checkbox"
              checked={largeOk}
              onChange={(e) => {
                setLargeOk(e.target.checked);
              }}
            />
            Import a file this large
          </label>
        </div>
      )}

      {instruments.error !== null && instruments.data === undefined && (
        <ErrorState
          error={instruments.error}
          retry={() => {
            void instruments.refetch();
          }}
        />
      )}
      {start.error !== null && <ErrorState error={start.error} />}

      <div className="q-import-actions">
        <Button icon={ArrowLeft} onClick={onBack}>
          Back
        </Button>
        <Button
          icon={ClipboardCheck}
          variant="primary"
          type="submit"
          disabled={!canCheck}
          aria-busy={start.isPending}
        >
          Check the file
        </Button>
        <span className="q-data-quiet">Nothing is stored yet.</span>
      </div>
    </form>
  );
}

function cell(value: unknown): string {
  if (value === null || value === undefined) return "";
  if (typeof value === "number") return String(value);
  return typeof value === "string" ? value : JSON.stringify(value);
}

// ---- 3 and 4. The task ----

function TaskStep({
  view,
  heading,
  task,
  loadError,
  report,
  size,
  canCommit,
  commitError,
  cancelledHere,
  cancelPending,
  onCommit,
  onCancel,
  onStartAgain,
}: {
  view: View;
  heading: (text: string) => ReactNode;
  task: TaskRecord | undefined;
  loadError: Parameters<typeof ErrorState>[0]["error"] | null;
  report: ImportReport | null;
  size: number | null;
  canCommit: boolean;
  commitError: Parameters<typeof ErrorState>[0]["error"] | null;
  cancelledHere: boolean;
  cancelPending: boolean;
  onCommit: () => void;
  onCancel: () => void;
  onStartAgain: () => void;
}) {
  const open = useDataTab((s) => s.open);
  const instruments = useInstruments();
  const message = useSystem((s) =>
    task === undefined ? undefined : s.taskMessages[task.id],
  );
  const instrumentId =
    typeof task?.params.instrument_id === "number"
      ? task.params.instrument_id
      : undefined;
  const tf = typeof task?.params.tf === "string" ? task.params.tf : "";
  const symbol =
    (instruments.data ?? []).find((i) => i.id === instrumentId)?.symbol ??
    (instrumentId === undefined ? "" : `Instrument ${String(instrumentId)}`);

  const startAgain = (
    <Button icon={RotateCcw} size="compact" onClick={onStartAgain}>
      Start again
    </Button>
  );

  switch (view) {
    case "restarted":
      return (
        <>
          {heading("The engine restarted during this import")}
          <p className="q-import-lede">
            The import stopped before it finished, so what it reported earlier
            no longer holds. Check the file again to import it.
          </p>
          <div className="q-import-actions">
            <Button
              onClick={() => {
                open(
                  "sync",
                  task === undefined ? undefined : { taskId: task.id },
                );
              }}
            >
              Open sync jobs
            </Button>
            {startAgain}
          </div>
        </>
      );
    case "failed":
      return (
        <>
          {heading("The import stopped")}
          <ErrorState
            error={
              task?.error ?? {
                message: "The import finished without a report.",
              }
            }
          />
          <div className="q-import-actions">{startAgain}</div>
        </>
      );
    case "cancelled":
      return (
        <>
          {heading("Import cancelled")}
          <p className="q-import-lede">
            {cancelledHere
              ? "Nothing was saved."
              : "The import was cancelled before it finished."}
          </p>
          <div className="q-import-actions">{startAgain}</div>
        </>
      );
    case "checking":
    case "saving":
      return (
        <>
          {heading(
            view === "saving" && report !== null
              ? `Saving ${plural(report.rows, "row")}`
              : "Check the file",
          )}
          {loadError !== null && task === undefined ? (
            <>
              <ErrorState error={loadError} />
              <div className="q-import-actions">{startAgain}</div>
            </>
          ) : (
            <Progress task={task} message={message ?? null} />
          )}
        </>
      );
    case "confirm":
      if (report === null) return null;
      return (
        <>
          {heading("Check the file")}
          <Report report={report} size={size} symbol={symbol} tf={tf} />
          {commitError !== null && <ErrorState error={commitError} />}
          <div className="q-import-actions">
            <Button
              variant="primary"
              icon={Upload}
              disabled={!canCommit}
              onClick={onCommit}
            >
              {`Import ${plural(report.rows, "row")}`}
            </Button>
            <Button
              icon={X}
              variant="default"
              disabled={cancelPending}
              onClick={onCancel}
            >
              Cancel import
            </Button>
            <span className="q-data-quiet">
              Nothing is stored until you import.
            </span>
          </div>
        </>
      );
    case "result": {
      if (report === null) return null;
      const issues = Object.values(report.issues_by_kind).reduce(
        (a, b) => a + b,
        0,
      );
      const c = report.committed;
      return (
        <>
          {heading("Imported")}
          <dl className="q-data-facts q-import-facts">
            <div className="q-data-fact">
              <dt>Rows written</dt>
              <dd>
                <span className="q-data-figures">{count(report.rows)}</span>
                {c !== undefined && (
                  <span className="q-data-quiet q-data-figures q-import-aside">
                    {`${count(c.inserted)} new, ${count(c.updated)} changed, ${count(c.unchanged)} already stored`}
                  </span>
                )}
              </dd>
            </div>
            {report.rows_rejected > 0 && (
              <div className="q-data-fact">
                <dt>Left out</dt>
                <dd className="q-data-figures">
                  {`${plural(report.rows_rejected, "row")} with no readable time or price`}
                </dd>
              </div>
            )}
            <div className="q-data-fact">
              <dt>Issues flagged</dt>
              <dd>
                {issues === 0 ? (
                  "None"
                ) : (
                  <Button
                    variant="quiet"
                    className="q-import-link"
                    onClick={() => {
                      open("issues", {
                        ...(instrumentId === undefined ? {} : { instrumentId }),
                        source: report.source,
                      });
                    }}
                  >
                    {`Show the ${plural(issues, "issue")}`}
                  </Button>
                )}
              </dd>
            </div>
            <div className="q-data-fact">
              <dt>New dataset</dt>
              <dd>
                <span className="q-data-figures">{report.source}</span>
                <span className="q-data-quiet q-import-aside">{`${symbol} ${tf}`}</span>
              </dd>
            </div>
            {report.start_ts !== null && report.end_ts !== null && (
              <div className="q-data-fact">
                <dt>Range</dt>
                <dd className="q-data-figures">
                  {`${formatDayMs(report.start_ts)} – ${formatDayMs(report.end_ts)}`}
                </dd>
              </div>
            )}
          </dl>
          <div className="q-import-actions">
            <Button icon={Upload} variant="primary" onClick={onStartAgain}>
              Import another file
            </Button>
          </div>
        </>
      );
    }
    default:
      return null;
  }
}

const WAITING_LABELS: Partial<Record<TaskRecord["state"], string>> = {
  queued: "Queued",
  waiting_resources: "Waiting for memory",
  paused: "Paused",
};

function Progress({
  task,
  message,
}: {
  task: TaskRecord | undefined;
  message: string | null;
}) {
  if (task === undefined)
    return (
      <LoadingStatus className="q-data-quiet" label="Loading the import" />
    );
  const waiting = WAITING_LABELS[task.state];
  const pct = Math.round(task.progress * 100);
  return (
    <div className="q-import-progress">
      <span className="q-sync-state-line">
        <span className="q-activity-line">
          {task.state === "running" && <ActivityMark />}
          {waiting ?? message ?? "Working"}
        </span>
        {waiting === undefined && task.progress > 0 && (
          <span className="q-data-figures">{`${String(pct)}%`}</span>
        )}
      </span>
      <ProgressMeter
        label="Import progress"
        fraction={task.progress > 0 ? task.progress : undefined}
        paused={
          task.state === "paused" || task.state === "awaiting_confirmation"
        }
      />
    </div>
  );
}

function Report({
  report,
  size,
  symbol,
  tf,
}: {
  report: ImportReport;
  size: number | null;
  symbol: string;
  tf: string;
}) {
  const kinds = Object.entries(report.issues_by_kind).filter(([, n]) => n > 0);
  return (
    <div className="q-import-report">
      <dl className="q-data-facts q-import-facts">
        <div className="q-data-fact">
          <dt>Ready to import</dt>
          <dd>
            <span className="q-data-figures">{plural(report.rows, "row")}</span>
            <span className="q-data-quiet q-data-figures q-import-aside">
              {`of ${plural(report.rows_total, "row")} in the file`}
            </span>
          </dd>
        </div>
        {report.rows_rejected > 0 && (
          <div className="q-data-fact">
            <dt>Left out</dt>
            <dd className="q-data-figures">
              {`${plural(report.rows_rejected, "row")} with no readable time or price`}
            </dd>
          </div>
        )}
        {size !== null && (
          <div className="q-data-fact">
            <dt>File size</dt>
            <dd className="q-data-figures">{formatBytes(size)}</dd>
          </div>
        )}
        {report.start_ts !== null && report.end_ts !== null && (
          <div className="q-data-fact">
            <dt>Range</dt>
            <dd className="q-data-figures">
              {`${formatDayMs(report.start_ts)} – ${formatDayMs(report.end_ts)}`}
            </dd>
          </div>
        )}
        <div className="q-data-fact">
          <dt>Into</dt>
          <dd>
            <span className="q-data-figures">{report.source}</span>
            <span className="q-data-quiet q-import-aside">{`${symbol} ${tf}`}</span>
          </dd>
        </div>
        <div className="q-data-fact">
          <dt>Issues found</dt>
          <dd>
            {kinds.length === 0 ? (
              "None"
            ) : (
              <ul className="q-import-issues" aria-label="Issues found">
                {kinds.map(([kind, n]) => (
                  <li key={kind}>
                    <span className="q-import-issue-mark" aria-hidden="true" />
                    <span>{issueLabel(kind)}</span>
                    <span className="q-data-figures">{count(n)}</span>
                  </li>
                ))}
              </ul>
            )}
          </dd>
        </div>
      </dl>
      {report.warnings.includes("volume_not_mapped") && (
        <p className="q-data-quiet q-import-note">
          The file has no volume column: every bar&apos;s volume is stored as 0
          and flagged as missing.
        </p>
      )}
      {kinds.length > 0 && (
        <p className="q-data-quiet q-import-note">
          Issues are flagged, never fixed: the bars are imported as they are.
        </p>
      )}
    </div>
  );
}
