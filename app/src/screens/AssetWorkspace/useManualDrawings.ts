import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useId, useRef, useState } from "react";

import type { Timeframe } from "../../engine/bars";
import { api } from "../../engine/client";
import type { components } from "../../engine/schema";

export type ManualDrawing = components["schemas"]["ManualDrawing"];
export type Anchor = components["schemas"]["Anchor"];
export type Tool = ManualDrawing["shape"] | "ruler";
export const TOOL_LABELS: Record<Tool, string> = {
  trend: "Trend line",
  level: "Horizontal level",
  rectangle: "Rectangle",
  fibonacci: "Fibonacci retracement",
  ruler: "Price/time ruler",
};

const NO_DRAWINGS: readonly ManualDrawing[] = [];
const HISTORY_LIMIT = 100;
const listPath = "/instruments/{instrument_id}/drawings";
const itemPath = "/instruments/{instrument_id}/drawings/{drawing_id}";
const queryKey = (id: number | undefined, tf: Timeframe) =>
  ["manual-drawings", id, tf] as const;

function readDrawings(asset: number, tf: Timeframe, signal: AbortSignal) {
  return api("get", listPath, {
    path: { instrument_id: asset },
    query: { tf },
    signal,
  });
}

interface Change {
  asset: number;
  tf: Timeframe;
  drawingId: string;
  before: ManualDrawing | null;
  after: ManualDrawing | null;
}

interface DrawingHistory {
  changes: readonly Change[];
  cursor: number;
}

interface DrawingOperation {
  change: Change;
  kind: "edit" | "undo" | "redo";
}

const EMPTY_HISTORY: DrawingHistory = { changes: [], cursor: 0 };

export function useManualDrawings(
  asset: number | undefined,
  tf: Timeframe,
  viewKey: string | null,
  ready: boolean,
) {
  const client = useQueryClient();
  const triggerId = useId();
  const key = queryKey(asset, tf);
  const scope = JSON.stringify(key);
  const store = useQuery({
    queryKey: key,
    enabled: ready && asset !== undefined,
    queryFn: ({ signal }) =>
      asset === undefined
        ? Promise.resolve([])
        : readDrawings(asset, tf, signal),
  });
  const chartKey = ready ? viewKey : null;
  const [active, setActive] = useState<{
    key: string | null;
    tool: Tool | null;
    selected: string | null;
    labelEditorId: string | null;
    activation: number;
  }>({
    key: chartKey,
    tool: null,
    selected: null,
    labelEditorId: null,
    activation: 0,
  });
  // A chart change ends the interaction even if the user comes back to the same chart.
  if (active.key !== chartKey)
    setActive({
      key: chartKey,
      tool: null,
      selected: null,
      labelEditorId: null,
      activation: 0,
    });
  const [hiddenScopes, setHiddenScopes] = useState(() => new Set<string>());
  const [failures, setFailures] = useState<
    Record<string, DrawingOperation | undefined>
  >({});
  const [history, setHistory] = useState<
    Record<string, DrawingHistory | undefined>
  >({});
  const inFlight = useRef(false);
  const [reconciling, setReconciling] = useState(false);
  const mutation = useMutation({
    mutationFn: async ({ change, kind }: DrawingOperation) => {
      const target = {
        path: { instrument_id: change.asset, drawing_id: change.drawingId },
        query: { tf: change.tf },
      };
      const snapshot = kind === "undo" ? change.before : change.after;
      if (!snapshot) {
        await api("delete", itemPath, target);
        return null;
      }
      const { shape, anchors, color, label } = snapshot;
      return api("put", itemPath, {
        ...target,
        body: { shape, anchors, color, label },
      });
    },
    onSuccess: async (saved, { change, kind }) => {
      const target = queryKey(change.asset, change.tf);
      await client.cancelQueries({ queryKey: target, exact: true });
      client.setQueryData<ManualDrawing[]>(target, (old) => {
        if (!old) return old;
        if (!saved) return old.filter((item) => item.id !== change.drawingId);
        if (old.some((item) => item.id === saved.id))
          return old.map((item) => (item.id === saved.id ? saved : item));
        return [...old, saved];
      });
      const changedScope = JSON.stringify(target);
      setFailures((old) => ({ ...old, [changedScope]: undefined }));
      setHistory((old) => {
        const current = old[changedScope] ?? EMPTY_HISTORY;
        if (kind !== "edit") {
          return {
            ...old,
            [changedScope]: {
              ...current,
              cursor: current.cursor + (kind === "undo" ? -1 : 1),
            },
          };
        }
        const changes = [
          ...current.changes.slice(0, current.cursor),
          { ...change, after: saved },
        ].slice(-HISTORY_LIMIT);
        return { ...old, [changedScope]: { changes, cursor: changes.length } };
      });
    },
    onError: (_error, operation) => {
      const { asset, tf } = operation.change;
      setFailures((old) => ({
        ...old,
        [JSON.stringify(queryKey(asset, tf))]: operation,
      }));
    },
    onSettled: () => {
      inFlight.current = false;
    },
  });

  const run = (operation: DrawingOperation) => {
    if (inFlight.current) return;
    inFlight.current = true;
    mutation.mutate(operation);
  };
  const items = store.data ?? NO_DRAWINGS;
  const failed = failures[scope];
  const canWrite =
    ready &&
    store.data !== undefined &&
    !mutation.isPending &&
    !reconciling &&
    !failed;
  const tool = active.key === chartKey ? active.tool : null;
  const selected = active.key === chartKey ? active.selected : null;
  const hidden = hiddenScopes.has(scope);
  const setHidden = (value: boolean) => {
    setHiddenScopes((old) => {
      if (old.has(scope) === value) return old;
      const next = new Set(old);
      if (value) next.add(scope);
      else next.delete(scope);
      return next;
    });
  };
  const choose = (value: Tool | null) => {
    if (value) setHidden(false);
    setActive((old) => ({
      key: chartKey,
      tool: value,
      selected: null,
      labelEditorId: null,
      activation: old.activation + 1,
    }));
  };
  const select = (id: string | null) => {
    setActive((old) => ({ ...old, selected: id }));
  };
  const save = (after: ManualDrawing | null, drawingId: string) => {
    if (!canWrite || inFlight.current || asset === undefined) return;
    run({
      kind: "edit",
      change: {
        asset,
        tf,
        drawingId,
        after,
        before: items.find((item) => item.id === drawingId) ?? null,
      },
    });
  };
  const selectedDrawing =
    selected === null ? undefined : items.find((item) => item.id === selected);
  const labelDrawing =
    active.labelEditorId === null
      ? undefined
      : items.find((item) => item.id === active.labelEditorId);
  const timeline = history[scope] ?? EMPTY_HISTORY;
  const previous = timeline.changes[timeline.cursor - 1];
  const next = timeline.changes[timeline.cursor];
  return {
    triggerId,
    items,
    tool,
    activation: active.activation,
    selected,
    hidden,
    choose,
    select,
    save,
    canWrite,
    selectedDrawing,
    labelDrawing,
    editLabel: (id: string | null) => {
      setActive((old) => ({ ...old, labelEditorId: id }));
    },
    deleteSelected:
      selectedDrawing && canWrite
        ? () => {
            save(null, selectedDrawing.id);
          }
        : undefined,
    ready,
    loading: ready && store.isPending,
    saving: mutation.isPending || reconciling,
    toggleHidden: () => {
      choose(null);
      setHidden(!hidden);
    },
    undo:
      previous && canWrite
        ? () => {
            run({ kind: "undo", change: previous });
          }
        : undefined,
    redo:
      next && canWrite
        ? () => {
            run({ kind: "redo", change: next });
          }
        : undefined,
    error: failed
      ? "Drawing change could not be saved."
      : ready && store.isError
        ? "Drawings could not be loaded."
        : null,
    dismissFailure: failed
      ? () => {
          if (inFlight.current) return;
          inFlight.current = true;
          setReconciling(true);
          void client
            .cancelQueries({ queryKey: key, exact: true })
            .then(() =>
              client.query({
                queryKey: key,
                queryFn: ({ signal }) =>
                  readDrawings(failed.change.asset, failed.change.tf, signal),
              }),
            )
            .then(
              () => {
                setFailures((old) => ({ ...old, [scope]: undefined }));
                setHistory((old) => ({ ...old, [scope]: undefined }));
              },
              () => {
                // Keep the failed change available until the saved state can be read.
              },
            )
            .finally(() => {
              inFlight.current = false;
              setReconciling(false);
            });
        }
      : undefined,
    retry: () => {
      if (failed) run(failed);
      else void store.refetch();
    },
  };
}

export type ManualDrawings = ReturnType<typeof useManualDrawings>;
