/** Which tab of the Data screen is open, and what it was opened for. */

import { create } from "zustand";

export const DATA_TABS = [
  "providers",
  "sync",
  "import",
  "export",
  "coverage",
  "issues",
] as const;
export type DataTab = (typeof DATA_TABS)[number];

export interface DataPreset {
  instrumentId?: number;
  /** A dataset source to filter by, such as `import:bars.csv` (the Issues tab). */
  source?: string;
  /** A task to bring into view and highlight (the Sync jobs task list). */
  taskId?: string;
}

interface DataTabState {
  tab: DataTab;
  preset?: DataPreset | undefined;
  importTaskId?: string | undefined;
  /** Open a tab, optionally pre-filled (for example with an instrument). */
  open: (tab: DataTab, preset?: DataPreset) => void;
  setImportTask: (id?: string) => void;
}

export const useDataTab = create<DataTabState>()((set) => ({
  tab: "providers",
  open: (tab, preset) => {
    set(preset ? { tab, preset } : { tab, preset: undefined });
  },
  setImportTask: (id) => {
    set({ importTaskId: id });
  },
}));
