/**
 * Which tab of the Evidence drawer is showing. A small store (not component state) so the
 * assistant can open the Statistics tab, or its own, for the owner. In memory only.
 */

import { create } from "zustand";

export type DrawerTab =
  | "evidence"
  | "statistics"
  | "structure"
  | "timeframes"
  | "relationships"
  | "regimes"
  | "assistant";

export const DRAWER_TABS: readonly DrawerTab[] = [
  "evidence",
  "statistics",
  "structure",
  "timeframes",
  "relationships",
  "regimes",
  "assistant",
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
