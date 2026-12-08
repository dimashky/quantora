/**
 * The Asset workspace's layout, remembered per instrument: whether the Evidence drawer is
 * open, how wide it is, how much of the chart the volume pane takes, and which indicators
 * are on the chart (each an id plus numeric params), the datasets whose Structure
 * and Patterns toggles are on, which kinds of chart pattern are switched on, whether the
 * forecast overlay is on for a dataset, which stored forecast is drawn, and the
 * instruments chosen to compare it with.
 *
 * Persisted to `localStorage` under `quantora.layout.v1`, keyed by instrument id. Only layout
 * numbers, booleans, indicator specs, the Structure and Patterns toggle keys (dataset keys such as
 * `1h:binance`: a timeframe and a source name, no prices or credentials), the pattern kind ids,
 * the forecast overlay keys (`<tf>:<source>` plus a stored forecast id), and the ids of the
 * comparison instruments are stored: nothing else goes into localStorage. Whatever is
 * read back is validated and clamped, so a hand-edited value cannot break the layout.
 */

import { useCallback, useMemo } from "react";
import { create } from "zustand";
import { persist } from "zustand/middleware";

import type { IndicatorSpec } from "../../engine/indicators";
import { PATTERN_KINDS } from "./patternLines";

export const LAYOUT_KEY = "quantora.layout.v1";

export const DRAWER_MIN = 280;
export const DRAWER_MAX = 520;
export const DRAWER_STEP = 16;
export const VOLUME_MIN = 0.12;
export const VOLUME_MAX = 0.4;
export const VOLUME_STEP = 0.02;

export const MAX_INDICATORS = 8;
/** Instruments that can be compared with the open one (the engine takes 12 in all). */
export const MAX_COMPARE = 5;
export const INDICATOR_IDS: readonly string[] = [
  "sma",
  "ema",
  "bbands",
  "rsi",
  "macd",
  "atr",
  "obv",
  "vwap",
  "relvol",
  "adx",
  "supertrend",
  "ichimoku",
  "stochrsi",
  "stoch",
  "roc",
  "cci",
  "willr",
  "keltner",
  "hv",
  "mfi",
  "ad",
  "cmf",
  "relvol_tod",
  "pv_flow",
  "breakout",
  "swing",
];

/** Canonical identity of a spec: id plus params sorted by name, e.g. `sma(n=50)`. */
export function specKey(spec: IndicatorSpec): string {
  const params = Object.keys(spec.params)
    .sort()
    .map((k) => `${k}=${String(spec.params[k])}`)
    .join(",");
  return `${spec.id}(${params})`;
}

function sanitizeIndicators(raw: unknown): IndicatorSpec[] {
  if (!Array.isArray(raw)) return [];
  const out: IndicatorSpec[] = [];
  const seen = new Set<string>();
  for (const item of raw as unknown[]) {
    if (out.length >= MAX_INDICATORS) break;
    if (typeof item !== "object" || item === null) continue;
    const { id, params } = item as { id?: unknown; params?: unknown };
    if (typeof id !== "string" || !INDICATOR_IDS.includes(id)) continue;
    if (typeof params !== "object" || params === null || Array.isArray(params))
      continue;
    const clean: Record<string, number> = {};
    let ok = true;
    for (const [k, val] of Object.entries(params)) {
      if (typeof val !== "number" || !Number.isFinite(val)) {
        ok = false;
        break;
      }
      clean[k] = val;
    }
    if (!ok) continue;
    const spec: IndicatorSpec = { id, params: clean };
    const key = specKey(spec);
    if (seen.has(key)) continue;
    seen.add(key);
    out.push(spec);
  }
  return out;
}

export interface Layout {
  drawerOpen: boolean;
  drawerWidth: number;
  volumeRatio: number;
  indicators: IndicatorSpec[];
  /**
   * The datasets (`<tf>:<source>`) whose toolbar "Structure" toggle is on, so support and
   * resistance lines show. Off for any dataset not listed.
   */
  structure: string[];
  /** The datasets whose toolbar "Patterns" toggle is on, so chart patterns show. Off by default. */
  patterns: string[];
  /**
   * The kinds of chart pattern switched on for this instrument (engine kind ids, in the
   * engine's order), or null for the default: all of them. An empty list is every kind off.
   * A layout saved before the switches existed has no such field and reads as null.
   */
  patternKinds: string[] | null;
  /** The ids of the instruments chosen to compare this one with (Relationships tab). */
  compare: number[];
  /** Datasets (`<tf>:<source>`) whose forecast overlay is on. Off unless listed. */
  forecastOn: string[];
  /** The stored forecast drawn for a dataset, as `{ key, id }`. */
  forecastPick: { key: string; id: string }[];
}

export const LAYOUT_DEFAULTS: Readonly<Layout> = {
  drawerOpen: true,
  drawerWidth: 360,
  volumeRatio: 0.22,
  indicators: [],
  structure: [],
  patterns: [],
  patternKinds: null,
  compare: [],
  forecastOn: [],
  forecastPick: [],
};

/**
 * The pattern kinds switched on, from anything: known ids only, once each, in the engine's
 * order. All kinds is stored as null (the default) so a kind added later starts switched
 * on. A non-empty list of unknown ids is read as the default, not as "none".
 */
function sanitizePatternKinds(raw: unknown): string[] | null {
  if (!Array.isArray(raw)) return null;
  const items = raw as unknown[];
  const kept = PATTERN_KINDS.filter((k) => items.includes(k));
  if (kept.length === PATTERN_KINDS.length) return null;
  if (kept.length === 0 && items.length > 0) return null;
  return kept;
}

function sanitizeForecastPick(raw: unknown): { key: string; id: string }[] {
  if (!Array.isArray(raw)) return [];
  const out: { key: string; id: string }[] = [];
  for (const item of raw) {
    if (typeof item !== "object" || item === null) continue;
    const key = (item as { key?: unknown }).key;
    const id = (item as { id?: unknown }).id;
    if (typeof key !== "string" || key === "") continue;
    if (typeof id !== "string" || id === "") continue;
    if (out.some((row) => row.key === key)) continue;
    out.push({ key, id });
  }
  return out;
}

function sanitizeCompare(raw: unknown): number[] {
  if (!Array.isArray(raw)) return [];
  const ids = (raw as unknown[]).filter(
    (v): v is number =>
      typeof v === "number" && Number.isSafeInteger(v) && v > 0,
  );
  return [...new Set(ids)].slice(0, MAX_COMPARE);
}

function sanitizeStructure(raw: unknown): string[] {
  if (!Array.isArray(raw)) return [];
  const keys = (raw as unknown[]).filter(
    (k): k is string => typeof k === "string" && k !== "",
  );
  return [...new Set(keys)];
}

function clamp(value: number, min: number, max: number): number {
  return Math.min(max, Math.max(min, value));
}

export function clampDrawerWidth(width: number): number {
  return clamp(Math.round(width), DRAWER_MIN, DRAWER_MAX);
}

/** Clamped, and rounded so repeated 0.02 steps do not drift. */
export function clampVolumeRatio(ratio: number): number {
  return clamp(Math.round(ratio * 1000) / 1000, VOLUME_MIN, VOLUME_MAX);
}

/** A layout from anything: valid fields are kept (clamped), the rest take the defaults. */
function sanitize(raw: unknown): Layout {
  const r = typeof raw === "object" && raw !== null ? raw : {};
  const v = r as Record<string, unknown>;
  return {
    drawerOpen:
      typeof v.drawerOpen === "boolean"
        ? v.drawerOpen
        : LAYOUT_DEFAULTS.drawerOpen,
    drawerWidth:
      typeof v.drawerWidth === "number" && Number.isFinite(v.drawerWidth)
        ? clampDrawerWidth(v.drawerWidth)
        : LAYOUT_DEFAULTS.drawerWidth,
    volumeRatio:
      typeof v.volumeRatio === "number" && Number.isFinite(v.volumeRatio)
        ? clampVolumeRatio(v.volumeRatio)
        : LAYOUT_DEFAULTS.volumeRatio,
    indicators: sanitizeIndicators(v.indicators),
    structure: sanitizeStructure(v.structure),
    patterns: sanitizeStructure(v.patterns),
    patternKinds: sanitizePatternKinds(v.patternKinds),
    compare: sanitizeCompare(v.compare),
    forecastOn: sanitizeStructure(v.forecastOn),
    forecastPick: sanitizeForecastPick(v.forecastPick),
  };
}

interface LayoutState {
  byInstrument: Record<number, Layout>;
  update: (instrumentId: number, patch: Partial<Layout>) => void;
}

export const useLayoutStore = create<LayoutState>()(
  persist(
    (set) => ({
      byInstrument: {},
      update: (instrumentId, patch) => {
        set((s) => ({
          byInstrument: {
            ...s.byInstrument,
            [instrumentId]: sanitize({
              ...(s.byInstrument[instrumentId] ?? LAYOUT_DEFAULTS),
              ...patch,
            }),
          },
        }));
      },
    }),
    {
      name: LAYOUT_KEY,
      version: 1,
      partialize: (s) => ({ byInstrument: s.byInstrument }),
      merge: (persisted, current) => {
        const stored =
          typeof persisted === "object" && persisted !== null
            ? (persisted as { byInstrument?: unknown }).byInstrument
            : undefined;
        const byInstrument: Record<number, Layout> = {};
        if (typeof stored === "object" && stored !== null) {
          for (const [id, layout] of Object.entries(stored)) {
            if (/^\d+$/.test(id) && typeof layout === "object" && layout)
              byInstrument[Number(id)] = sanitize(layout);
          }
        }
        return { ...current, byInstrument };
      },
    },
  ),
);

export interface AssetLayout extends Layout {
  /** Change some of this instrument's layout (clamped). A no-op without an instrument. */
  set: (patch: Partial<Layout>) => void;
}

export function useAssetLayout(instrumentId: number | undefined): AssetLayout {
  const stored = useLayoutStore((s) =>
    instrumentId === undefined ? undefined : s.byInstrument[instrumentId],
  );
  const update = useLayoutStore((s) => s.update);
  const set = useCallback(
    (patch: Partial<Layout>) => {
      if (instrumentId !== undefined) update(instrumentId, patch);
    },
    [instrumentId, update],
  );
  return useMemo(
    () => ({ ...(stored ?? LAYOUT_DEFAULTS), set }),
    [stored, set],
  );
}
