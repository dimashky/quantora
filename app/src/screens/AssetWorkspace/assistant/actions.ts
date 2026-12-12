/**
 * Applies the actions the assistant proposed to the chart, and remembers how to take each one
 * back. The engine already checked every action; the layout store checks again (clamps and
 * whitelists), so a wrong action can only ever be refused, never break the chart.
 */

import { DRAWER_TABS, type DrawerTab, useDrawerTab } from "../drawerTab";
import { LAYOUT_DEFAULTS, type Layout, useLayoutStore } from "../layout";
import { useUi } from "../../../state/ui";
import type { Timeframe } from "../../../engine/bars";

/** One action as the engine returns it. */
export type EngineAction = { type: string } & Record<string, unknown>;

export interface ActionEnv {
  instrumentId: number;
  /** `<tf>:<source>` of the open dataset: the key the layer toggles are stored under. */
  datasetKey: string;
  tf: Timeframe;
  onShowInsights?: (() => () => void) | undefined;
  /** Set visibility for the open chart and return its previous value. */
  setForecast?: ((on: boolean) => boolean) | undefined;
  /** Drawings are stored by the engine; these keep them in step with an Undo. */
  deleteDrawing: (id: string) => Promise<void>;
  restoreDrawing: (id: string) => Promise<void>;
}

export interface Applied {
  action: EngineAction;
  /** Plain words for the chat: "Added RSI". */
  label: string;
  undo: () => Promise<void>;
}

/** An action that waits for the owner (a forecast to run). */
export interface Pending {
  action: EngineAction;
  label: string;
}

const LAYER_FIELD = {
  structure: "structure",
  patterns: "patterns",
} as const;

const str = (v: unknown): string | null => (typeof v === "string" ? v : null);
const num = (v: unknown): number | null =>
  typeof v === "number" && Number.isFinite(v) ? v : null;

function layoutOf(id: number): Layout {
  return useLayoutStore.getState().byInstrument[id] ?? LAYOUT_DEFAULTS;
}

function params(v: unknown): Record<string, number> {
  const out: Record<string, number> = {};
  if (typeof v === "object" && v !== null)
    for (const [k, n] of Object.entries(v)) {
      const x = num(n);
      if (x !== null) out[k] = x;
    }
  return out;
}

/** Restore these fields of the layout as they were. */
function restoreLayout(id: number, prev: Partial<Layout>): () => Promise<void> {
  return () => {
    useLayoutStore.getState().update(id, prev);
    return Promise.resolve();
  };
}

function describeParams(p: Record<string, number>): string {
  const parts = Object.entries(p).map(([k, v]) => `${k}=${String(v)}`);
  return parts.length ? ` (${parts.join(", ")})` : "";
}

export function applyAction(
  a: EngineAction,
  env: ActionEnv,
): Applied | Pending | null {
  const id = env.instrumentId;
  const update = useLayoutStore.getState().update;
  const cur = layoutOf(id);
  switch (a.type) {
    case "indicator_add": {
      const ind = str(a.id);
      if (ind === null) return null;
      const spec = { id: ind, params: params(a.params) };
      update(id, { indicators: [...cur.indicators, spec] });
      // The store keeps only known indicators: if it did not take this one, nothing happened.
      if (layoutOf(id).indicators.length <= cur.indicators.length) return null;
      return {
        action: a,
        label: `Added ${ind}${describeParams(spec.params)}`,
        undo: restoreLayout(id, { indicators: cur.indicators }),
      };
    }
    case "indicator_remove": {
      const ind = str(a.id);
      const at = cur.indicators.findIndex((i) => i.id === ind);
      if (ind === null || at < 0) return null;
      update(id, { indicators: cur.indicators.filter((_, i) => i !== at) });
      return {
        action: a,
        label: `Removed ${ind}`,
        undo: restoreLayout(id, { indicators: cur.indicators }),
      };
    }
    case "layer_set": {
      const layer = str(a.layer);
      if (layer === null || typeof a.on !== "boolean") return null;
      const label = `${layer[0]?.toUpperCase() ?? ""}${layer.slice(1)} ${a.on ? "on" : "off"}`;
      if (layer === "forecast") {
        const { setForecast } = env;
        if (!setForecast) return null;
        const previous = setForecast(a.on);
        return {
          action: a,
          label,
          undo: () => {
            setForecast(previous);
            return Promise.resolve();
          },
        };
      }
      if (!Object.hasOwn(LAYER_FIELD, layer)) return null;
      const field = LAYER_FIELD[layer as keyof typeof LAYER_FIELD];
      const had = cur[field];
      const next = a.on
        ? [...new Set([...had, env.datasetKey])]
        : had.filter((k) => k !== env.datasetKey);
      update(id, { [field]: next });
      return {
        action: a,
        label,
        undo: restoreLayout(id, { [field]: had }),
      };
    }
    case "panel_show": {
      const panel = str(a.panel) as DrawerTab | null;
      if (panel === null || !DRAWER_TABS.includes(panel)) return null;
      const before = useDrawerTab.getState().tab;
      const restoreSurface = env.onShowInsights?.();
      useDrawerTab.getState().setTab(panel);
      update(id, { drawerOpen: true });
      return {
        action: a,
        label: `Opened ${panel}`,
        undo: () => {
          restoreSurface?.();
          useDrawerTab.getState().setTab(before);
          update(id, { drawerOpen: cur.drawerOpen });
          return Promise.resolve();
        },
      };
    }
    case "timeframe_set": {
      const tf = str(a.tf) as Timeframe | null;
      if (tf === null) return null;
      useUi.getState().setAssetTf(tf);
      return {
        action: a,
        label: `Switched to ${tf}`,
        undo: () => {
          useUi.getState().setAssetTf(env.tf);
          return Promise.resolve();
        },
      };
    }
    case "focus_time": {
      const ts = num(a.ts);
      if (ts === null) return null;
      useUi.getState().focusAsset(ts);
      return {
        action: a,
        label: "Moved the chart to that bar",
        undo: () => Promise.resolve(),
      };
    }
    case "draw": {
      const d = a.drawing as
        { id?: unknown; shape?: unknown; label?: unknown } | undefined;
      const did = str(d?.id);
      if (did === null) return null;
      return {
        action: a,
        label:
          `Drew ${str(d?.shape) ?? "a mark"}: ${str(d?.label) ?? ""}`.trim(),
        undo: () => env.deleteDrawing(did),
      };
    }
    case "drawings_clear": {
      const ids = Array.isArray(a.drawing_ids)
        ? a.drawing_ids.filter((x): x is string => typeof x === "string")
        : [];
      return {
        action: a,
        label: `Removed ${String(ids.length)} drawing${ids.length === 1 ? "" : "s"}`,
        undo: async () => {
          await Promise.all(ids.map(env.restoreDrawing));
        },
      };
    }
    case "request_forecast": {
      const model = str(a.model_id);
      if (model === null) return null;
      return { action: a, label: `Run the ${model} forecast` };
    }
    default:
      return null;
  }
}

export function isPending(x: Applied | Pending): x is Pending {
  return !("undo" in x);
}

export interface Batch {
  applied: Applied[];
  pending: Pending[];
  /** Take every applied action back, newest first. */
  revertAll: () => Promise<void>;
}

/** Apply a turn's actions in order. */
export function applyActions(
  actions: readonly EngineAction[],
  env: ActionEnv,
): Batch {
  const applied: Applied[] = [];
  const pending: Pending[] = [];
  for (const a of actions) {
    const out = applyAction(a, env);
    if (out === null) continue;
    if (isPending(out)) pending.push(out);
    else applied.push(out);
  }
  return {
    applied,
    pending,
    revertAll: async () => {
      for (const x of [...applied].reverse()) await x.undo();
    },
  };
}
