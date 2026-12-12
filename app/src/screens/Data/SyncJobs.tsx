/**
 * Data -> Sync jobs: a form to sync instruments (only those a provider serves) at the
 * timeframes their providers offer, from an optional first date; below it, every task of
 * every kind (sync, import, export, symbol list), newest first, 100 to a page in a virtual
 * list, each with its kind and subject. State and progress arrive live over the event
 * stream; Cancel asks first. A task named in the `useDataTab` preset (an interrupted
 * import, say) is scrolled into view and highlighted.
 */

import { ProgressMeter } from "../../shared/Activity";
import { FileCheck, RefreshCw } from "lucide-react";
import { useVirtualizer } from "@tanstack/react-virtual";
import { type SubmitEvent, useEffect, useId, useRef, useState } from "react";

import { Button, Toggle } from "../../design/primitives";
import type { TaskRecord } from "../../engine/queries";
import { ConfirmDialog } from "../../shared/ConfirmDialog";
import { useInstruments } from "../../shared/instruments";
import { isOfflineBlocked } from "../../shared/offline";
import { PROVIDER_LABELS, useProviders } from "../../shared/providers";
import { ErrorState, OfflineBlocked } from "../../shared/states";
import { useDataTab } from "../../state/dataTab";
import { useSystem } from "../../state/system";
import {
  type TaskAction,
  formatWhen,
  taskActions,
  useTaskAction,
} from "../SystemMonitor/data";
import {
  SYNC_PAGE_SIZE,
  type SyncRequest,
  count,
  dayStartMs,
  fileName,
  offeredTimeframes,
  plural,
  useStartSync,
  useSyncTasks,
} from "./data";

export function SyncJobs() {
  return (
    <div className="q-sync">
      <SyncForm />
      <SyncTasks />
    </div>
  );
}

// ---- The form ----

function SyncForm() {
  const id = useId();
  const instruments = useInstruments();
  const providers = useProviders();
  const start = useStartSync();
  const [chosen, setChosen] = useState<ReadonlySet<number>>(new Set());
  const [tfs, setTfs] = useState<ReadonlySet<string>>(new Set());
  const [from, setFrom] = useState("");

  const providerRows = providers.data ?? [];
  const served = new Set<string>(providerRows.map((p) => p.id));
  const syncable = (instruments.data ?? []).filter((i) =>
    served.has(i.provider),
  );
  const chosenProviders = new Set(
    syncable.filter((i) => chosen.has(i.id)).map((i) => i.provider),
  );
  const offered = offeredTimeframes(providerRows, chosenProviders);
  const ids = syncable.filter((i) => chosen.has(i.id)).map((i) => i.id);
  const timeframes = offered.filter((tf) => tfs.has(tf));
  const canSubmit = ids.length > 0 && timeframes.length > 0 && !start.isPending;

  const toggle = <T,>(set: ReadonlySet<T>, value: T, on: boolean) => {
    const next = new Set(set);
    if (on) next.add(value);
    else next.delete(value);
    return next;
  };

  const submit = (body: SyncRequest) => {
    start.mutate(body);
  };
  const onSubmit = (e: SubmitEvent) => {
    e.preventDefault();
    if (!canSubmit) return;
    const startMs = dayStartMs(from);
    submit({
      instrument_ids: ids,
      timeframes,
      ...(startMs === null ? {} : { start_ms: startMs }),
    });
  };

  const loading =
    instruments.data === undefined || providers.data === undefined;
  const loadError = instruments.error ?? providers.error;

  return (
    <form
      className="q-sync-form"
      aria-labelledby={`${id}-title`}
      onSubmit={onSubmit}
    >
      <h2 id={`${id}-title`} className="q-data-heading q-workspace-heading">
        Start a sync
      </h2>
      {loadError !== null && loading ? (
        <ErrorState
          error={loadError}
          retry={() => {
            void instruments.refetch();
            void providers.refetch();
          }}
        />
      ) : loading ? (
        <p className="q-data-quiet" aria-busy="true">
          Loading instruments
        </p>
      ) : syncable.length === 0 ? (
        <p className="q-data-quiet">
          No instruments a provider can sync yet. Add a symbol from Watchlists,
          then sync it here.
        </p>
      ) : (
        <div className="q-sync-fields">
          <fieldset className="q-sync-field">
            <legend className="q-data-label">Instruments</legend>
            <ul className="q-sync-instruments">
              {syncable.map((i) => (
                <li key={i.id}>
                  <label className="q-sync-check">
                    <input
                      type="checkbox"
                      checked={chosen.has(i.id)}
                      onChange={(e) => {
                        setChosen((s) => toggle(s, i.id, e.target.checked));
                      }}
                    />
                    <span className="q-sync-symbol">{i.symbol}</span>
                    <span className="q-data-quiet">
                      {
                        PROVIDER_LABELS[
                          i.provider as keyof typeof PROVIDER_LABELS
                        ]
                      }
                    </span>
                  </label>
                </li>
              ))}
            </ul>
          </fieldset>
          <div className="q-sync-side">
            <fieldset className="q-sync-field">
              <legend className="q-data-label">Timeframes</legend>
              <div className="q-sync-tfs">
                {offered.map((tf) => (
                  <Toggle
                    key={tf}
                    className="q-sync-tf"
                    pressed={tfs.has(tf)}
                    onPressedChange={(on) => {
                      setTfs((s) => toggle(s, tf, on));
                    }}
                  >
                    {tf}
                  </Toggle>
                ))}
              </div>
            </fieldset>
            <label className="q-sync-field" htmlFor={`${id}-from`}>
              <span className="q-data-label">
                Start from (first sync only, optional)
              </span>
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
            <div className="q-sync-submit">
              <Button
                type="submit"
                variant="primary"
                icon={RefreshCw}
                disabled={!canSubmit}
                aria-busy={start.isPending}
              >
                {ids.length === 0
                  ? "Sync"
                  : `Sync ${plural(ids.length, "instrument")}`}
              </Button>
              <span className="q-data-quiet" aria-live="polite">
                {start.data !== undefined &&
                  `${plural(start.data.task_ids.length, "sync task")} queued`}
              </span>
            </div>
          </div>
        </div>
      )}
      {start.error !== null &&
        (isOfflineBlocked(start.error) ? (
          <OfflineBlocked
            error={start.error}
            onSwitched={() => {
              submit(start.variables);
            }}
          />
        ) : (
          <ErrorState error={start.error} />
        ))}
    </form>
  );
}

// ---- The task list ----

const ROW_HEIGHT = 56;

const STATE_LABELS: Record<TaskRecord["state"], string> = {
  queued: "Queued",
  waiting_resources: "Waiting for memory",
  running: "Running",
  paused: "Paused",
  awaiting_confirmation: "Waiting for you",
  completed: "Completed",
  failed: "Failed",
  cancelled: "Cancelled",
  interrupted: "Interrupted",
};

const ACTION_LABELS: Record<TaskAction, string> = {
  pause: "Pause",
  resume: "Resume",
  cancel: "Cancel",
};

/** Each task kind's short label, and the noun its cancel confirmation uses. */
const KINDS: Record<string, { label: string; noun: string; body: string }> = {
  sync_bars: {
    label: "Sync",
    noun: "sync",
    body: "Bars fetched so far stay saved. You can start the sync again later.",
  },
  import_file: {
    label: "Import",
    noun: "import",
    body: "Rows not yet saved are left out. You can import the file again later.",
  },
  export_bars: {
    label: "Export",
    noun: "export",
    body: "No file is written. You can export again later.",
  },
  refresh_symbol_universe: {
    label: "Symbol list",
    noun: "refresh",
    body: "The symbol list keeps what it had. You can refresh it again later.",
  },
};

function kindOf(t: TaskRecord) {
  return KINDS[t.type] ?? { label: t.type, noun: "task", body: "" };
}

/** States that want the user's eye: something stopped short or is held. */
const ATTENTION = new Set<TaskRecord["state"]>([
  "failed",
  "interrupted",
  "waiting_resources",
]);

function SyncTasks() {
  const [page, setPage] = useState(0);
  const tasks = useSyncTasks(page);
  const action = useTaskAction();
  const instruments = useInstruments();
  const messages = useSystem((s) => s.taskMessages);
  const [cancelling, setCancelling] = useState<TaskRecord | null>(null);
  const focusId = useDataTab((s) => s.preset?.taskId);
  const symbols = new Map(
    (instruments.data ?? []).map((i) => [i.id, i.symbol]),
  );
  const items = tasks.data?.items ?? [];
  const total = tasks.data?.total ?? 0;
  const from = page * SYNC_PAGE_SIZE;

  /** What the task is about: an instrument and timeframe, a file, a provider. */
  const title = (t: TaskRecord) => {
    const p = t.params;
    const iid = typeof p.instrument_id === "number" ? p.instrument_id : null;
    const symbol =
      iid === null ? null : (symbols.get(iid) ?? `Instrument ${String(iid)}`);
    const tf = typeof p.tf === "string" ? p.tf : null;
    const dataset = [symbol, tf].filter(Boolean).join(" ");
    const file = (key: string) =>
      typeof p[key] === "string" ? fileName(p[key]) : null;
    switch (t.type) {
      case "import_file": {
        const name = file("path") ?? "A file";
        return dataset === "" ? name : `${name} into ${dataset}`;
      }
      case "export_bars": {
        const name = file("dest");
        return name === null ? dataset : `${dataset} to ${name}`;
      }
      case "refresh_symbol_universe": {
        const provider = typeof p.provider === "string" ? p.provider : "";
        const labels: Readonly<Record<string, string | undefined>> =
          PROVIDER_LABELS;
        return labels[provider] ?? (provider || "Symbols");
      }
      default:
        return dataset === "" ? kindOf(t).label : dataset;
    }
  };

  return (
    <section className="q-sync-tasks" aria-labelledby="sync-tasks-title">
      <header className="q-sync-tasks-head">
        <h2
          id="sync-tasks-title"
          className="q-data-heading q-workspace-heading"
        >
          Tasks
        </h2>
        {total > SYNC_PAGE_SIZE ? (
          <span className="q-sync-pager">
            <span className="q-data-quiet q-data-figures">
              {count(from + 1)}–{count(Math.min(from + SYNC_PAGE_SIZE, total))}{" "}
              of {count(total)}
            </span>
            <Button
              variant="quiet"
              aria-label="Newer tasks"
              disabled={page === 0}
              onClick={() => {
                setPage((n) => n - 1);
              }}
            >
              ‹
            </Button>
            <Button
              variant="quiet"
              aria-label="Older tasks"
              disabled={from + SYNC_PAGE_SIZE >= total}
              onClick={() => {
                setPage((n) => n + 1);
              }}
            >
              ›
            </Button>
          </span>
        ) : total > 0 ? (
          <span className="q-data-quiet q-data-figures">{count(total)}</span>
        ) : null}
      </header>
      {action.error !== null && <ErrorState error={action.error} />}
      {tasks.data === undefined ? (
        tasks.isError ? (
          <ErrorState
            error={tasks.error}
            retry={() => {
              void tasks.refetch();
            }}
          />
        ) : (
          <p className="q-data-quiet" aria-busy="true">
            Loading tasks
          </p>
        )
      ) : items.length === 0 ? (
        <p className="q-data-quiet">
          No tasks yet. Choose instruments and timeframes above, then Sync.
        </p>
      ) : (
        <TaskRows
          items={items}
          title={title}
          noteOf={(t) =>
            messages[t.id] ?? t.error?.message ?? t.notes.at(-1) ?? null
          }
          busyId={action.isPending ? action.variables.id : null}
          focusId={focusId}
          onAction={(t, a) => {
            if (a === "cancel") setCancelling(t);
            else action.mutate({ id: t.id, action: a });
          }}
          onReview={(t) => {
            // The wizard reads the waiting task and shows its report; only its
            // "Import N rows" click commits.
            const tab = useDataTab.getState();
            tab.setImportTask(t.id);
            tab.open("import");
          }}
        />
      )}
      <ConfirmDialog
        open={cancelling !== null}
        onOpenChange={(open) => {
          if (!open) setCancelling(null);
        }}
        title={
          cancelling
            ? `Cancel the ${kindOf(cancelling).noun} of ${title(cancelling)}?`
            : "Cancel?"
        }
        body={cancelling ? kindOf(cancelling).body : ""}
        confirmLabel={`Cancel the ${cancelling ? kindOf(cancelling).noun : "task"}`}
        cancelLabel={
          cancelling?.type === "sync_bars" ? "Keep syncing" : "Keep it running"
        }
        destructive
        onConfirm={async () => {
          if (cancelling === null) return;
          await action.mutateAsync({ id: cancelling.id, action: "cancel" });
        }}
      />
    </section>
  );
}

function TaskRows({
  items,
  title,
  noteOf,
  busyId,
  focusId,
  onAction,
  onReview,
}: {
  items: TaskRecord[];
  title: (t: TaskRecord) => string;
  noteOf: (t: TaskRecord) => string | null;
  busyId: string | null;
  focusId: string | undefined;
  onAction: (t: TaskRecord, a: TaskAction) => void;
  /** An import waiting for the user: open its confirm step in Data -> Import. */
  onReview: (t: TaskRecord) => void;
}) {
  const scrollRef = useRef<HTMLDivElement>(null);
  const focusIndex =
    focusId === undefined ? -1 : items.findIndex((t) => t.id === focusId);
  // TanStack Virtual returns fresh functions each render, so the compiler leaves this
  // component unmemoised, which is what the virtualiser needs.
  // eslint-disable-next-line react-hooks/incompatible-library
  const virtual = useVirtualizer({
    count: items.length,
    getScrollElement: () => scrollRef.current,
    estimateSize: () => ROW_HEIGHT,
    overscan: 8,
    initialRect: { width: 800, height: 600 },
    // Opened for one task: start with it in view.
    initialOffset: Math.max(0, focusIndex) * ROW_HEIGHT,
  });
  useEffect(() => {
    if (focusIndex >= 0) virtual.scrollToIndex(focusIndex, { align: "auto" });
  }, [focusIndex, virtual]);
  return (
    <div ref={scrollRef} className="q-sync-scroll">
      <ul
        className="q-sync-list"
        aria-label="Tasks"
        style={{ height: virtual.getTotalSize() }}
      >
        {virtual.getVirtualItems().map((row) => {
          const t = items[row.index];
          if (!t) return null;
          const note = noteOf(t);
          const running = t.state === "running";
          return (
            <li
              key={t.id}
              className="q-sync-row q-current-row"
              data-attention={ATTENTION.has(t.state) || undefined}
              aria-current={t.id === focusId ? "true" : undefined}
              aria-setsize={items.length}
              aria-posinset={row.index + 1}
              style={{
                transform: `translateY(${String(row.start)}px)`,
                height: ROW_HEIGHT,
              }}
            >
              <div className="q-sync-main">
                <span className="q-sync-title">
                  <span className="q-sync-kind">{kindOf(t).label}</span>
                  {title(t)}
                </span>
                {note !== null && (
                  <span className="q-sync-note" title={note}>
                    {note}
                  </span>
                )}
              </div>
              <div className="q-sync-state">
                <span className="q-sync-state-line">
                  <span className="q-sync-state-label">
                    {STATE_LABELS[t.state]}
                  </span>
                  {running && t.progress > 0 && (
                    <span className="q-data-figures">
                      {`${String(Math.round(t.progress * 100))}%`}
                    </span>
                  )}
                </span>
                {running && (
                  <ProgressMeter
                    label={`${title(t)} progress`}
                    fraction={t.progress > 0 ? t.progress : undefined}
                  />
                )}
              </div>
              <span className="q-sync-when q-data-figures">
                {formatWhen(t.created_at)}
              </span>
              <span className="q-sync-actions">
                {t.type === "import_file" &&
                  t.state === "awaiting_confirmation" && (
                    <Button
                      icon={FileCheck}
                      size="compact"

                      aria-label={`Review and import ${title(t)}`}
                      onClick={() => {
                        onReview(t);
                      }}
                    >
                      Review and import
                    </Button>
                  )}
                {taskActions(t.state).map((a) => (
                  <Button
                    key={a}
                    size="compact"
                    variant={a === "cancel" ? "destructive" : "default"}
                    disabled={busyId === t.id}
                    aria-label={
                      t.type === "sync_bars"
                        ? `${ACTION_LABELS[a]} ${title(t)}`
                        : `${ACTION_LABELS[a]} ${kindOf(t).noun} ${title(t)}`
                    }
                    onClick={() => {
                      onAction(t, a);
                    }}
                  >
                    {ACTION_LABELS[a]}
                  </Button>
                ))}
              </span>
            </li>
          );
        })}
      </ul>
    </div>
  );
}
