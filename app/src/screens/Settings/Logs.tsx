import "./logs.css";

import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useVirtualizer } from "@tanstack/react-virtual";
import { Pause, Play } from "lucide-react";
import { useCallback, useMemo, useRef, useState } from "react";

import { Button, Dialog, DialogContent } from "../../design/primitives";
import { api, type ApiResponse } from "../../engine/client";
import type { EngineApiError } from "../../engine/errors";
import { queryKeys } from "../../engine/queries";
import type { components } from "../../engine/schema";
import { LoadingStatus } from "../../shared/Activity";
import { EmptyState, ErrorState } from "../../shared/states";
import { useEngineStatus } from "../../state/engineStatus";

type LogEntry = components["schemas"]["EngineLogEntry"];
type LogPage = ApiResponse<"/logs", "get">;

const ENTRY_LIMIT = 2_000;
const ROW_HEIGHT = 34;
const EMPTY: LogEntry[] = [];

export function Logs() {
  const ready = useEngineStatus((state) => state.status.kind === "ready");
  const queryClient = useQueryClient();
  const [paused, setPaused] = useState(false);
  const [level, setLevel] = useState("");
  const [logger, setLogger] = useState("");
  const [selected, setSelected] = useState<LogEntry | null>(null);
  const viewport = useRef<HTMLDivElement>(null);
  const opener = useRef<HTMLButtonElement>(null);
  const query = useQuery<LogPage, EngineApiError>({
    queryKey: queryKeys.logs(),
    queryFn: async ({ signal }) => {
      const previous = queryClient.getQueryData<LogPage>(queryKeys.logs());
      const page = await api("get", "/logs", {
        query: { cursor: previous?.cursor ?? null },
        signal,
      });
      if (previous === undefined || page.reset) return page;
      if (page.entries.length === 0) {
        return page.cursor === previous.cursor
          ? previous
          : { ...previous, cursor: page.cursor };
      }
      return {
        ...page,
        entries: [
          ...page.entries,
          ...previous.entries.slice(0, ENTRY_LIMIT - page.entries.length),
        ],
      };
    },
    enabled: ready && !paused,
    refetchInterval: 2_000,
    gcTime: 60_000,
    retry: false,
    // Append batches reuse the old entry objects and idle polls reuse the whole result.
    structuralSharing: false,
  });
  const recent = query.data?.entries ?? EMPTY;
  const { levels, loggers } = useMemo(() => {
    const levels = new Set<string>();
    const loggers = new Set<string>();
    for (const entry of recent) {
      if (entry.level !== "") levels.add(entry.level);
      if (entry.logger !== "") loggers.add(entry.logger);
    }
    return {
      levels: [...levels].sort(),
      loggers: [...loggers].sort(),
    };
  }, [recent]);
  const filtered = level !== "" || logger !== "";
  const entries = useMemo(
    () =>
      filtered
        ? recent.filter(
            (entry) =>
              (level === "" || entry.level === level) &&
              (logger === "" || entry.logger === logger),
          )
        : recent,
    [filtered, level, logger, recent],
  );
  const changeFilters = (nextLevel: string, nextLogger: string) => {
    if (viewport.current) viewport.current.scrollTop = 0;
    setLevel(nextLevel);
    setLogger(nextLogger);
  };
  const entryKey = useCallback(
    (index: number) => entries[index]?.id ?? index,
    [entries],
  );
  // eslint-disable-next-line react-hooks/incompatible-library
  const rows = useVirtualizer({
    count: entries.length,
    getScrollElement: () => viewport.current,
    getItemKey: entryKey,
    estimateSize: () => ROW_HEIGHT,
    overscan: 8,
  });

  return (
    <div className="q-settings-logs">
      <div className="q-logs-toolbar q-workspace-header">
        <div className="q-logs-filters">
          <select
            className="q-input q-input--compact"
            aria-label="Level"
            value={level}
            onChange={(event) => {
              changeFilters(event.currentTarget.value, logger);
            }}
          >
            <option value="">All levels</option>
            {level !== "" && !levels.includes(level) && (
              <option>{level}</option>
            )}
            {levels.map((option) => (
              <option key={option}>{option}</option>
            ))}
          </select>
          <select
            className="q-input q-input--compact"
            aria-label="Logger"
            title={logger || undefined}
            value={logger}
            onChange={(event) => {
              changeFilters(level, event.currentTarget.value);
            }}
          >
            <option value="">All loggers</option>
            {logger !== "" && !loggers.includes(logger) && (
              <option>{logger}</option>
            )}
            {loggers.map((option) => (
              <option key={option}>{option}</option>
            ))}
          </select>
        </div>
        <div className="q-logs-toolbar-meta">
          <div className="q-logs-summary">
            <span
              className="q-logs-status"
              data-live={ready && !paused && !query.error}
            >
              {paused
                ? "Paused"
                : !ready
                  ? "Engine unavailable"
                  : query.error
                    ? "Updates interrupted"
                    : "Live updates"}
            </span>
            {query.data && (
              <span>
                {filtered && `${entries.length.toLocaleString()} of `}
                {recent.length.toLocaleString()} recent entries
              </span>
            )}
          </div>
          <Button
            size="compact"
            icon={paused ? Play : Pause}
            disabled={!ready}
            onClick={() => {
              if (!paused)
                void queryClient.cancelQueries({ queryKey: queryKeys.logs() });
              setPaused(!paused);
            }}
          >
            {paused ? "Resume updates" : "Pause updates"}
          </Button>
        </div>
      </div>
      {query.error && (
        <ErrorState
          error={query.error}
          {...(ready && !paused ? { retry: () => void query.refetch() } : {})}
        />
      )}
      {entries.length === 0 && filtered && (
        <EmptyState
          title="No logs match these filters"
          action={{
            label: "Clear filters",
            onClick: () => {
              changeFilters("", "");
            },
          }}
        />
      )}
      {entries.length === 0 &&
        !filtered &&
        !query.error &&
        (!ready ? (
          <EmptyState title="Waiting for the engine" />
        ) : paused ? (
          <EmptyState title="Log updates are paused" />
        ) : query.isPending ? (
          <LoadingStatus label="Loading engine logs…" />
        ) : (
          <EmptyState title="No engine logs yet" />
        ))}
      {entries.length > 0 && (
        <div className="q-logs-table">
          <div
            className="q-logs-columns q-logs-header q-table-heading"
            aria-hidden="true"
          >
            <span>Time (UTC)</span>
            <span>Level</span>
            <span className="q-logs-source">Logger</span>
            <span>Message</span>
          </div>
          <div
            className="q-logs-viewport"
            ref={viewport}
            role="region"
            aria-label="Recent engine logs, newest first"
            tabIndex={0}
          >
            <div
              className="q-logs-list"
              role="list"
              style={{ height: rows.getTotalSize() }}
            >
              {rows.getVirtualItems().map(({ index, start, key }) => {
                const entry = entries[index];
                if (entry === undefined) return null;
                return (
                  <div
                    key={key}
                    role="listitem"
                    aria-posinset={index + 1}
                    aria-setsize={entries.length}
                    className="q-logs-item"
                    style={{
                      height: ROW_HEIGHT,
                      transform: `translateY(${String(start)}px)`,
                    }}
                  >
                    <button
                      type="button"
                      className="q-logs-columns q-logs-row"
                      aria-haspopup="dialog"
                      onClick={(event) => {
                        opener.current = event.currentTarget;
                        setSelected(entry);
                      }}
                    >
                      <time dateTime={entry.ts}>
                        {entry.ts.slice(0, 19).replace("T", " ")}
                      </time>
                      <span className="q-logs-level" data-level={entry.level}>
                        {entry.level}
                      </span>
                      <span className="q-logs-source">{entry.logger}</span>
                      <span className="q-logs-message">
                        {entry.msg === ""
                          ? (entry.exc ?? "No message")
                          : entry.msg}
                      </span>
                    </button>
                  </div>
                );
              })}
            </div>
          </div>
        </div>
      )}
      <Dialog
        open={selected !== null}
        onOpenChange={(open) => {
          if (!open) setSelected(null);
        }}
      >
        {selected && (
          <DialogContent
            className="q-logs-detail"
            title="Log entry"
            description={`${selected.level} · ${selected.logger} · ${selected.ts}`}
            onCloseAutoFocus={(event) => {
              event.preventDefault();
              const target = opener.current?.isConnected
                ? opener.current
                : viewport.current;
              target?.focus({ preventScroll: true });
            }}
          >
            <pre>{selected.msg || "No message"}</pre>
            {selected.exc && <pre>{selected.exc}</pre>}
          </DialogContent>
        )}
      </Dialog>
    </div>
  );
}
