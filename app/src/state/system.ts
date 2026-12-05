/** Live engine telemetry from the event stream: metrics, memory pressure, notices. */

import { create } from "zustand";

import { metricsHistory } from "./metricsHistory";

export type Payload = Record<string, unknown>;

export interface EngineNotice {
  code: string;
  level: string;
  message: string;
  receivedAt: number;
}

const MAX_NOTICES = 20;

interface SystemState {
  metrics: Payload | null;
  pressure: Payload | null;
  notices: EngineNotice[];
  /** The latest progress message per running task (TaskRecord carries none). */
  taskMessages: Record<string, string>;
  setMetrics: (metrics: Payload) => void;
  setPressure: (pressure: Payload) => void;
  addNotice: (notice: EngineNotice) => void;
  setTaskMessage: (id: string, message: string | null) => void;
  /**
   * Forget the live values when their socket closes: pressure is published only on change,
   * so one missed while no socket is open would otherwise leave the old value showing as
   * live. Consumers fall back to `/system/status`. History and notices are kept.
   */
  clearLive: () => void;
  reset: () => void;
}

const initial = {
  metrics: null,
  pressure: null,
  notices: [],
  taskMessages: {},
};

export const useSystem = create<SystemState>()((set) => ({
  ...initial,
  setMetrics: (metrics) => {
    metricsHistory.record(metrics);
    set({ metrics });
  },
  setPressure: (pressure) => {
    set({ pressure });
  },
  addNotice: (notice) => {
    set((s) => ({ notices: [...s.notices, notice].slice(-MAX_NOTICES) }));
  },
  setTaskMessage: (id, message) => {
    set((s) => {
      const taskMessages = Object.fromEntries(
        Object.entries(s.taskMessages).filter(([key]) => key !== id),
      );
      if (message !== null) taskMessages[id] = message;
      return { taskMessages };
    });
  },
  clearLive: () => {
    set({ metrics: null, pressure: null });
  },
  reset: () => {
    metricsHistory.clear();
    set(initial);
  },
}));
