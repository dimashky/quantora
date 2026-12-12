/** UI state that is not engine data: which screen the rail has open. */

import { create } from "zustand";

import type { Timeframe } from "../engine/bars";

export const SCREENS = [
  "dashboard",
  "asset",
  "watchlists",
  "scanner",
  "research",
  "data",
  "lab",
  "models",
  "system",
  "logs",
  "settings",
] as const;
export type Screen = (typeof SCREENS)[number];

export const SETTINGS_TABS = [
  "settings",
  "models",
  "system",
  "data",
  "logs",
] as const;
export type SettingsTab = (typeof SETTINGS_TABS)[number];

export function isSettingsTab(screen: string): screen is SettingsTab {
  return SETTINGS_TABS.some((tab) => tab === screen);
}

export const SCREEN_LABELS: Readonly<Record<Screen, string>> = {
  dashboard: "Dashboard",
  asset: "Asset",
  watchlists: "Watchlists",
  scanner: "Scanner",
  research: "Research",
  data: "Data",
  lab: "Forecast Lab",
  models: "Models",
  system: "System",
  logs: "Logs",
  settings: "Settings",
};

/** A request to bring a bar into view on the Asset chart; `nonce` repeats one for the same ts. */
export interface AssetFocus {
  ts: number;
  nonce: number;
}

/** A dataset (and optionally a bar in it) to open the Asset workspace on. */
export interface AssetTarget {
  instrumentId: number;
  tf: Timeframe;
  /** The source to view; never made primary by opening it. Omitted: the primary. */
  source?: string;
  /** A bar's open time (UTC epoch ms) to centre the chart on. */
  ts?: number;
}

/** What the Asset workspace resolved to show (its defaults included), for the palette. */
export interface AssetShown {
  instrumentId: number;
  symbol: string;
  tf: Timeframe;
  timeframes: readonly Timeframe[];
}

interface UiState {
  screen: Screen;
  setScreen: (screen: Screen) => void;
  /** The Asset workspace's selection, kept while another screen is open. */
  assetInstrumentId: number | null;
  assetTf: Timeframe | null;
  /** Choose an instrument; its timeframe is chosen afresh. */
  setAssetInstrument: (id: number) => void;
  setAssetTf: (tf: Timeframe) => void;
  /**
   * The source the chart reads, for viewing only (null: the timeframe's primary). Changing
   * the primary is a separate, explicit write (`useSetPrimary`).
   */
  assetSource: string | null;
  setAssetSource: (source: string | null) => void;
  /** The chart request with its forecast overlay enabled. */
  assetForecastKey: string | null;
  setAssetForecastKey: (key: string | null) => void;
  /** A bar the chart should bring into view, until the workspace has done so. */
  assetFocus: AssetFocus | null;
  /** Ask the chart to centre on a bar of the dataset on screen. */
  focusAsset: (ts: number) => void;
  /** The workspace took the request with this nonce (a newer one is kept). */
  clearAssetFocus: (nonce: number) => void;
  /** Open the Asset screen on one dataset, optionally centred on a bar. */
  openAsset: (target: AssetTarget) => void;
  /** Set by the Asset workspace while it is mounted; null otherwise. */
  assetShown: AssetShown | null;
  setAssetShown: (shown: AssetShown | null) => void;
  /** A point the owner pinned on the chart ("ask about this"), for the assistant's next turn. */
  assetPin: { ts: number; price: number } | null;
  setAssetPin: (pin: { ts: number; price: number } | null) => void;
  /** The Watchlists screen's open list, kept while another screen is open. */
  watchlistId: number | null;
  setWatchlistId: (id: number | null) => void;
  reset: () => void;
}

let focusNonce = 0;

export const useUi = create<UiState>()((set) => ({
  screen: "dashboard",
  setScreen: (screen) => {
    set((state) =>
      screen === state.screen ? state : { screen, assetForecastKey: null },
    );
  },
  assetInstrumentId: null,
  assetTf: null,
  setAssetInstrument: (id) => {
    set({
      assetInstrumentId: id,
      assetTf: null,
      assetSource: null,
      assetForecastKey: null,
      assetFocus: null,
    });
  },
  setAssetTf: (tf) => {
    set({
      assetTf: tf,
      assetSource: null,
      assetForecastKey: null,
      assetFocus: null,
    });
  },
  assetSource: null,
  setAssetSource: (source) => {
    set({ assetSource: source, assetForecastKey: null });
  },
  assetForecastKey: null,
  setAssetForecastKey: (key) => {
    set({ assetForecastKey: key });
  },
  assetFocus: null,
  focusAsset: (ts) => {
    focusNonce += 1;
    set({ assetFocus: { ts, nonce: focusNonce } });
  },
  clearAssetFocus: (nonce) => {
    set((s) => (s.assetFocus?.nonce === nonce ? { assetFocus: null } : s));
  },
  openAsset: ({ instrumentId, tf, source, ts }) => {
    if (ts !== undefined) focusNonce += 1;
    set({
      screen: "asset",
      assetInstrumentId: instrumentId,
      assetTf: tf,
      assetSource: source ?? null,
      assetForecastKey: null,
      assetFocus: ts === undefined ? null : { ts, nonce: focusNonce },
    });
  },
  assetShown: null,
  setAssetShown: (shown) => {
    set({ assetShown: shown });
  },
  assetPin: null,
  setAssetPin: (pin) => {
    set({ assetPin: pin });
  },
  watchlistId: null,
  setWatchlistId: (id) => {
    set({ watchlistId: id });
  },
  reset: () => {
    set({
      screen: "dashboard",
      assetInstrumentId: null,
      assetTf: null,
      assetSource: null,
      assetForecastKey: null,
      assetFocus: null,
      assetShown: null,
      assetPin: null,
      watchlistId: null,
    });
  },
}));
