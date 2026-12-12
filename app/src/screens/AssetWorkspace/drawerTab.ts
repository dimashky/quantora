/**
 * Which tab of the Evidence drawer is showing. A small store (not component state) so the
 * assistant can open an Insights tab for the owner. In memory only.
 */

import { create } from "zustand";

export type DrawerTab =
  | "evidence"
  | "statistics"
  | "structure"
  | "timeframes"
  | "relationships"
  | "regimes";

export const DRAWER_TABS: readonly DrawerTab[] = [
  "evidence",
  "statistics",
  "structure",
  "timeframes",
  "relationships",
  "regimes",
];

interface DrawerTabState {
  tab: DrawerTab;
  setTab: (tab: DrawerTab) => void;
}

export const useDrawerTab = create<DrawerTabState>((set) => ({
  tab: "evidence",
  setTab: (tab) => {
    set({ tab });
  },
}));
